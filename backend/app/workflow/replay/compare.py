"""Fixed local transforms only. No caller SQL, subprocess, credentials or remote reads."""

import asyncio
import hashlib
import json
import math
import sqlite3
import time
from collections import deque
from contextlib import closing
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .queue import simulate_queue


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


Rate = Annotated[float, Field(ge=0, le=1e7)]
Series = Rate | Annotated[list[Rate], Field(min_length=1, max_length=3600)]


class Load(Strict):
    arrivals: Series
    quota: Series
    worker_capacity: Series
    duration_s: int = Field(300, ge=1, le=3600)
    initial_backlog: Rate = 0
    retries_per_item: float = Field(0, ge=0, le=100)
    admission_limit: Rate | None = None


class ReplayRequest(Strict):
    fixture: str = Field(pattern="^[a-z0-9-]{1,40}$")
    candidate_id: str = Field(pattern="^[A-Za-z0-9_-]{1,64}$")
    load: Load | None = None
    quota: Rate | None = None
    admission_limit: Rate | None = None
    retries_per_item: float | None = Field(None, ge=0, le=100)
    transform: Literal["restore_contract", "leave_broken", "drop_rows"] | None = None
    timeout_ms: int = Field(1000, ge=1, le=2000)


class ReplayResult(Strict):
    candidate_id: str
    fixture: str
    seed: int = 0
    input_hash: str
    fixture_hash: str
    baseline: dict | None = None
    candidate: dict | None = None
    window: str
    invariants: dict[str, bool] = Field(default_factory=dict)
    limitations: list[str]
    result: Literal["passed", "failed", "timeout", "unsupported", "skipped"] = (
        "unsupported"
    )
    reason: str = "Unsupported fixture or parameters"


def queue_metrics(load, deadline):
    result = simulate_queue(**load)
    pending = (
        deque([(0, result.initial_backlog)]) if result.initial_backlog else deque()
    )
    oldest = 0
    for second, step in enumerate(result.steps):
        if time.monotonic() >= deadline:
            raise TimeoutError
        if step.arrivals:
            pending.append((second, step.arrivals))
        done = step.completed
        while pending and done > 0:
            born, count = pending.popleft()
            if count > done:
                pending.appendleft((born, count - done))
            done -= count
        oldest = max(oldest, second + 1 - pending[0][0] if pending else 0)
    return dict(
        # Keep real observations, including the exact clearance point, bounded for long replays.
        series=[[0, result.initial_backlog]]
        + [
            [t, step.backlog_end]
            for t, step in enumerate(result.steps, 1)
            if t % max(1, math.ceil(len(result.steps) / 300)) == 0
            or t in (1, len(result.steps), result.first_drained_second)
        ],
        backlog=result.final_backlog,
        peak_pending_age_s=oldest,
        completed=result.total_completed,
        attempts=result.total_request_attempts,
        failed_attempts=result.total_retry_attempts,
        duplicates=0,
        drain_s=result.first_drained_second,
        peak_overload_per_s=result.peak_overload,
        min_headroom_per_s=result.min_worker_headroom,
        conserved=math.isclose(
            result.initial_backlog + result.total_arrivals,
            result.total_completed + result.final_backlog,
        ),
    )


def schema_metrics(transform, deadline, rows=500):
    # Identical seeded rows for both runs. Restore the original contract, never equate net and gross.
    with closing(sqlite3.connect(":memory:")) as db:
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 100)
        db.execute(
            "CREATE TABLE orders(order_id INTEGER PRIMARY KEY,gross_cents INTEGER)"
        )
        db.executemany(
            "INSERT INTO orders VALUES(?,?)", ((i, i * 125) for i in range(rows))
        )
        db.execute("ALTER TABLE orders RENAME COLUMN gross_cents TO net_cents")
        if transform != "leave_broken":
            db.execute("ALTER TABLE orders RENAME COLUMN net_cents TO gross_cents")
        if transform == "drop_rows":
            db.execute("DELETE FROM orders WHERE order_id=?", (rows - 1,))
        columns = dict((r[1], r[2]) for r in db.execute("PRAGMA table_info(orders)"))
        count, duplicates = db.execute(
            "SELECT count(*),count(*)-count(distinct order_id) FROM orders"
        ).fetchone()
        try:
            db.execute(
                "CREATE TABLE output AS SELECT SUM(gross_cents) total, CURRENT_TIMESTAMP stamp FROM orders"
            )
            total, stamp = db.execute("SELECT total,stamp FROM output").fetchone()
        except sqlite3.OperationalError as exc:
            if "no such column" not in str(exc):
                raise
            total = stamp = None
        return dict(
            rows=count,
            duplicates=duplicates,
            columns=columns,
            total_cents=total,
            output_at_utc=stamp,
            error="missing gross_cents" if stamp is None else None,
        )


def compare(request):
    request = ReplayRequest.model_validate(request)
    result = ReplayResult(
        candidate_id=request.candidate_id,
        fixture=request.fixture,
        fixture_hash=hashlib.sha256(
            json.dumps(
                request.model_dump(include={"fixture", "load"}), sort_keys=True
            ).encode()
        ).hexdigest(),
        input_hash=hashlib.sha256(
            json.dumps(
                request.model_dump(exclude={"timeout_ms"}), sort_keys=True
            ).encode()
        ).hexdigest(),
        window="one batch",
        limitations=["Synthetic fixture only. No live infrastructure changes."],
    )
    deadline = time.monotonic() + request.timeout_ms / 1000
    changes = request.model_dump(
        include={"quota", "admission_limit", "retries_per_item"}, exclude_none=True
    )
    try:
        if (
            request.fixture == "queue-v1"
            and request.load
            and not request.transform
            and changes
        ):
            load = request.load.model_dump()
            result.window = f"{request.load.duration_s} seconds"
            result.limitations += [
                "FIFO fluid model. Initial age unknown, measured from replay start.",
                "Retries consume provider quota. Workers deduplicate. No competing clients.",
            ]
            result.baseline = queue_metrics(load, deadline)
            c = result.candidate = queue_metrics(load | changes, deadline)
            result.invariants = dict(
                conservation=c["conserved"] and result.baseline["conserved"],
                drained=c["backlog"] == 0,
                headroom=c["min_headroom_per_s"] > 0,
                retries_not_increased=c["failed_attempts"]
                <= result.baseline["failed_attempts"],
            )
        elif (
            request.fixture in ("sales-v1", "sales-high-load-v1")
            and request.transform
            and not changes
            and request.load is None
        ):
            rows = 500 if request.fixture == "sales-v1" else 625
            result.limitations.append(
                f"{rows} known orders. Restoring a renamed column assumes unchanged values."
            )
            sample = () if rows == 500 else (rows,)
            result.baseline = schema_metrics("leave_broken", deadline, *sample)
            c = result.candidate = schema_metrics(request.transform, deadline, *sample)
            result.invariants = dict(
                reproduced=result.baseline["error"] == "missing gross_cents",
                contract=c["columns"]
                == {"order_id": "INTEGER", "gross_cents": "INTEGER"},
                totals=c["total_cents"] == sum(i * 125 for i in range(rows)),
                integrity=c["rows"] == rows and not c["duplicates"],
                published=bool(c["output_at_utc"]),
            )
        else:
            return result
        if time.monotonic() >= deadline:
            raise TimeoutError
        failed = [k for k, v in result.invariants.items() if not v]
        result.result = "failed" if failed else "passed"
        result.reason = (
            "Failed checks: " + ", ".join(failed)
            if failed
            else "All fixture checks passed"
        )
    except (TimeoutError, sqlite3.OperationalError) as exc:
        if isinstance(exc, sqlite3.OperationalError) and "interrupted" not in str(exc):
            raise
        result.result = "timeout"
        result.reason = "Replay budget exhausted. Completed measurements only."
    return result


async def replay(request: ReplayRequest) -> ReplayResult:
    return await asyncio.to_thread(compare, request)
