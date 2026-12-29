"""Bounded queue stress search and minimax regret from measured replay runs."""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Literal

from pydantic import BaseModel, Field

from ..replay import ReplayRequest, ReplayResult, compare

POLICY = "queue-resilience-v1"
SEARCH_STEPS = 5


class StressCase(BaseModel):
    id: str
    label: str
    duration_s: int
    added_arrivals_per_s: float = 0
    lost_capacity_per_s: float = 0


class Trial(BaseModel):
    status: Literal["passed", "failed", "unavailable"]
    drain_s: int | None = None
    backlog: float | None = None
    overload_per_s: float | None = None
    failed_checks: list[str] = Field(default_factory=list)
    fixture_hash: str | None = None
    input_hash: str | None = None


class BoundaryProbe(BaseModel):
    lost_capacity_per_s: float
    outcome: Trial


class StressOption(BaseModel):
    candidate_id: str
    trials: dict[str, Trial]
    probes: list[BoundaryProbe] = Field(default_factory=list)
    worst_regret_s: int | None = None
    blocked_by: str | None = None


class StressStudy(BaseModel):
    policy: str = POLICY
    window_s: int
    cases: list[StressCase]
    options: list[StressOption]
    regret_baseline_s: dict[str, int]
    eligible_count: int
    complete: bool


@dataclass(frozen=True)
class QueueOption:
    request: ReplayRequest
    nominal: ReplayResult | None
    eligible: bool


def _outcome(replay: ReplayResult | None) -> Trial:
    if replay is None or replay.result not in ("passed", "failed"):
        return Trial(status="unavailable")
    metrics = replay.candidate or {}
    drain = metrics.get("drain_s")
    return Trial(
        status=replay.result,
        drain_s=drain,
        backlog=metrics.get("backlog"),
        overload_per_s=metrics.get("peak_overload_per_s"),
        failed_checks=[key for key, passed in replay.invariants.items() if not passed],
        fixture_hash=replay.fixture_hash,
        input_hash=replay.input_hash,
    )


def _run(request: ReplayRequest, case: StressCase, deadline: float) -> Trial:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return Trial(status="unavailable")
    data = request.model_dump()
    load = data["load"]
    tail = load["duration_s"] - case.duration_s
    arrival, capacity = load["arrivals"], load["worker_capacity"]
    if case.added_arrivals_per_s:
        load["arrivals"] = [arrival + case.added_arrivals_per_s] * case.duration_s + [
            arrival
        ] * tail
    if case.lost_capacity_per_s:
        load["worker_capacity"] = [
            max(0, capacity - case.lost_capacity_per_s)
        ] * case.duration_s + [capacity] * tail
    data["timeout_ms"] = (
        min(1000, max(1, int(remaining * 1000))) if math.isfinite(remaining) else 1000
    )
    return _outcome(compare(data))


def _boundary(
    option: QueueOption, duration: int, deadline: float
) -> list[BoundaryProbe]:
    """Test the search bound, then adapt each capacity loss to the last result."""
    capacity = option.request.load.worker_capacity
    low, high = 0.0, 0.30 * capacity
    probes = []
    for step in range(SEARCH_STEPS):
        loss = high if step == 0 else (low + high) / 2
        case = StressCase(
            id="boundary",
            label="Capacity loss search",
            duration_s=duration,
            lost_capacity_per_s=loss,
        )
        trial = _run(option.request, case, deadline)
        probes.append(BoundaryProbe(lost_capacity_per_s=loss, outcome=trial))
        if trial.status == "unavailable" or (step == 0 and trial.status == "passed"):
            break
        if trial.status == "passed":
            low = loss
        else:
            high = loss
    return probes


def study_queue(options: list[QueueOption], deadline: float) -> StressStudy | None:
    if not options:
        return None
    load = options[0].request.load
    if (
        load is None
        or len(options) > 3
        or any(
            o.request.fixture != "queue-v1" or o.request.load != load for o in options
        )
        or not isinstance(load.arrivals, (int, float))
        or not isinstance(load.worker_capacity, (int, float))
        or load.worker_capacity <= load.arrivals
    ):
        return None

    duration = min(60, load.duration_s)
    spare = load.worker_capacity - load.arrivals
    burst = 0.25 * spare
    dip = max(1.0, 0.18 * spare)
    cases = [
        StressCase(id="normal", label="Observed load", duration_s=load.duration_s),
        StressCase(
            id="burst",
            label="More arrivals",
            duration_s=duration,
            added_arrivals_per_s=burst,
        ),
        StressCase(
            id="dip",
            label="Less worker capacity",
            duration_s=duration,
            lost_capacity_per_s=dip,
        ),
        StressCase(
            id="both",
            label="Both at once",
            duration_s=duration,
            added_arrivals_per_s=burst,
            lost_capacity_per_s=dip,
        ),
    ]
    rows = []
    for option in options:
        normal = _outcome(option.nominal)
        trials = {"normal": normal}
        for case in cases[1:]:
            trials[case.id] = _run(option.request, case, deadline)
        blocked_by = next(
            (case.id for case in cases if trials[case.id].status != "passed"), None
        )
        rows.append(
            StressOption(
                candidate_id=option.request.candidate_id,
                trials=trials,
                blocked_by=blocked_by,
            )
        )
    # Compare only policies that already passed independent proof and safety checks at normal load.
    normal_pool = [row for option, row in zip(options, rows) if option.eligible]
    eligible = [row for row in normal_pool if row.blocked_by is None]
    complete = all(
        trial.status != "unavailable"
        for row in normal_pool
        for trial in row.trials.values()
    )
    best = {}
    if eligible and complete:
        for case in cases:
            times = [
                row.trials[case.id].drain_s
                for row in normal_pool
                if row.trials[case.id].status == "passed"
                and row.trials[case.id].drain_s is not None
            ]
            if times:
                best[case.id] = min(times)
        for row in eligible:
            gaps = [
                row.trials[case_id].drain_s - best_time
                for case_id, best_time in best.items()
                if row.trials[case_id].drain_s is not None
            ]
            if len(gaps) == len(cases):
                row.worst_regret_s = max(gaps)
    # Search is exploratory and can never override a mandatory result.
    for option, row in zip(options, rows):
        if option.eligible:
            row.probes = _boundary(option, duration, deadline)
    return StressStudy(
        window_s=load.duration_s,
        cases=cases,
        options=rows,
        regret_baseline_s=best,
        eligible_count=len(eligible),
        complete=complete,
    )
