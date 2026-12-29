"""Immutable review packages with atomic, replay-safe decisions."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .store import Session

ALLOWED_ACTIONS: tuple[str, ...] = (
    "approve",
    "reject",
    "request_further_investigation",
)

_ACTION_TO_REVIEW_STATE: dict[str, str] = {
    "approve": "approved",
    "reject": "rejected",
    "request_further_investigation": "revision_requested",
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS plan_jobs (
 job_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, request_key TEXT NOT NULL,
 parent_id TEXT, report_digest TEXT NOT NULL, state TEXT NOT NULL,
 created_at TEXT NOT NULL, UNIQUE(incident_id, request_key)
);
CREATE TABLE IF NOT EXISTS plan_events (
 plan_id TEXT NOT NULL, seq INTEGER NOT NULL, event_type TEXT NOT NULL,
 created_at TEXT NOT NULL, detail TEXT NOT NULL, PRIMARY KEY(plan_id,seq)
);
CREATE TABLE IF NOT EXISTS plan_receipts (
 request_key TEXT PRIMARY KEY, plan_id TEXT UNIQUE NOT NULL,
 request_digest TEXT NOT NULL, actor TEXT NOT NULL, revision_id TEXT, constraints_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plan_packages (
    plan_id        TEXT PRIMARY KEY,
    incident_id    TEXT NOT NULL,
    version        INTEGER NOT NULL,
    parent_plan_id TEXT,
    status         TEXT NOT NULL,
    report_sha256  TEXT NOT NULL,
    package_sha256 TEXT NOT NULL,
    package_json   TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    UNIQUE (incident_id, version)
);

CREATE TABLE IF NOT EXISTS plan_decisions (
    decision_id    TEXT PRIMARY KEY,
    plan_id        TEXT NOT NULL,
    version        INTEGER NOT NULL,
    package_sha256 TEXT NOT NULL,
    action         TEXT NOT NULL CHECK (action IN ('approve', 'reject', 'request_further_investigation')),
    comment        TEXT,
    created_at     TEXT NOT NULL,
    FOREIGN KEY (plan_id) REFERENCES plan_packages(plan_id)
);
"""

_PKG_COLS = (
    "plan_id",
    "incident_id",
    "version",
    "parent_plan_id",
    "status",
    "report_sha256",
    "package_sha256",
    "package_json",
    "created_at",
)

_DEC_COLS = (
    "decision_id",
    "plan_id",
    "version",
    "package_sha256",
    "action",
    "comment",
    "created_at",
)


class RepositoryError(Exception):
    """Base error for remediation repository failures."""


class ConflictError(RepositoryError):
    """Raised when an operation conflicts with stored package state (HTTP 409-style)."""


class NotFoundError(RepositoryError):
    """Raised when a referenced package does not exist (HTTP 404-style)."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(package: dict[str, Any] | list[Any]) -> tuple[str, str]:
    text = json.dumps(
        package,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        ensure_ascii=False,
    )
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return text, digest


@contextmanager
def _open(db: sqlite3.Connection | str | Path) -> Iterator[sqlite3.Connection]:
    if isinstance(db, Session):
        yield db
        return
    if isinstance(db, sqlite3.Connection):
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(_SCHEMA_SQL)
        yield db
        return
    path = Path(db)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=4, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(_SCHEMA_SQL)
        yield conn
    finally:
        conn.close()


def init_schema(db: sqlite3.Connection | str | Path) -> None:
    """Create local planning, package, receipt and audit tables."""
    with _open(db):
        pass


def _row_dict(
    cols: tuple[str, ...], row: sqlite3.Row | tuple[Any, ...]
) -> dict[str, Any]:
    return dict(zip(cols, row))


def _decisions_for(conn: sqlite3.Connection, plan_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {', '.join(_DEC_COLS)} FROM plan_decisions WHERE plan_id = ? ORDER BY created_at, decision_id",
        (plan_id,),
    ).fetchall()
    decisions = [_row_dict(_DEC_COLS, r) for r in rows]
    receipt = conn.execute(
        "SELECT actor,revision_id,constraints_json FROM plan_receipts WHERE plan_id=?",
        (plan_id,),
    ).fetchone()
    if receipt and decisions:
        decisions[0].update(
            actor=receipt[0],
            revision_job_id=receipt[1],
            constraints=json.loads(receipt[2]),
        )
    return decisions


def event(conn, pid, kind, detail):
    seq = conn.execute(
        "SELECT COALESCE(MAX(seq),0)+1 FROM plan_events WHERE plan_id=?", (pid,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO plan_events(plan_id,seq,event_type,created_at,detail) VALUES(?,?,?,?,?)",
        (pid, seq, kind, _utc_now(), json.dumps(detail, allow_nan=False)),
    )


def events(conn, pid, after):
    rows = conn.execute(
        "SELECT seq,event_type,created_at,detail FROM plan_events WHERE plan_id=? AND seq>? ORDER BY seq LIMIT 100",
        (pid, after),
    ).fetchall()
    return [
        dict(seq=i, event_type=k, created_at=t, detail=json.loads(d))
        for i, k, t, d in rows
    ]


def _derive_review_state(decisions: list[dict[str, Any]]) -> str:
    if not decisions:
        return "pending_review"
    return _ACTION_TO_REVIEW_STATE[decisions[-1]["action"]]


def _hydrate_package(conn: sqlite3.Connection, row: tuple[Any, ...]) -> dict[str, Any]:
    pkg = _row_dict(_PKG_COLS, row)
    decisions = _decisions_for(conn, pkg["plan_id"])
    pkg["package"] = json.loads(pkg["package_json"])
    pkg["decisions"] = decisions
    pkg["review_state"] = _derive_review_state(decisions)
    return pkg


def save_package(
    db: sqlite3.Connection | str | Path,
    *,
    incident_id: str,
    version: int,
    status: str,
    report_sha256: str,
    package: dict[str, Any],
    parent_plan_id: str | None = None,
    plan_id: str | None = None,
) -> dict[str, Any]:
    """Insert an immutable package version storing opaque canonical JSON and its SHA-256."""
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ValueError("version must be a positive integer.")
    if not incident_id or not isinstance(incident_id, str):
        raise ValueError("incident_id must be a non-empty string.")
    if not status or not isinstance(status, str):
        raise ValueError("status must be a non-empty string.")
    if not report_sha256 or not isinstance(report_sha256, str):
        raise ValueError("report_sha256 must be a non-empty string.")
    if not isinstance(package, dict):
        raise ValueError("package must be a JSON object dict.")

    canonical, digest = _canonical_json(package)
    pid = plan_id or f"PLAN-{uuid4().hex[:12].upper()}"
    created_at = _utc_now()

    with _open(db) as conn:
        try:
            if not isinstance(conn, Session):
                conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                f"INSERT INTO plan_packages ({', '.join(_PKG_COLS)}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pid,
                    incident_id,
                    version,
                    parent_plan_id,
                    status,
                    report_sha256,
                    digest,
                    canonical,
                    created_at,
                ),
            )
            event(
                conn,
                pid,
                "package_created",
                dict(version=version, status=status, sha256=digest),
            )
            if not isinstance(conn, Session):
                conn.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            if not isinstance(conn, Session):
                conn.execute("ROLLBACK")
            raise ConflictError(
                f"Package already exists for incident_id={incident_id!r}, version={version}."
            ) from exc

        row = conn.execute(
            f"SELECT {', '.join(_PKG_COLS)} FROM plan_packages WHERE plan_id = ?",
            (pid,),
        ).fetchone()
        return _hydrate_package(conn, row)


def get_package(
    db: sqlite3.Connection | str | Path,
    plan_id: str,
) -> dict[str, Any] | None:
    """Return a stored package version with derived `review_state` and decisions."""
    with _open(db) as conn:
        row = conn.execute(
            f"SELECT {', '.join(_PKG_COLS)} FROM plan_packages WHERE plan_id = ?",
            (plan_id,),
        ).fetchone()
        if row is None:
            return None
        return _hydrate_package(conn, row)


def list_versions(
    db: sqlite3.Connection | str | Path,
    incident_id: str,
) -> list[dict[str, Any]]:
    """List all versions for `incident_id` ordered by version ascending."""
    with _open(db) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(_PKG_COLS)} FROM plan_packages WHERE incident_id = ? ORDER BY version ASC",
            (incident_id,),
        ).fetchall()
        return [_hydrate_package(conn, r) for r in rows]


def record_decision(
    db: sqlite3.Connection | str | Path,
    *,
    plan_id: str,
    expected_sha256: str,
    action: str,
    comment: str | None = None,
    request_key: str | None = None,
    constraints: list[str] | None = None,
    expected_version: int | None = None,
    current_digest: str | None = None,
    approval_guard=None,
) -> dict[str, Any]:
    """Record a human decision against a frozen package version.

    Enforces:
    - `action` is strictly one of `approve`, `reject`, `request_further_investigation`.
    - `expected_sha256` matches stored `package_sha256`.
    - `approve` is allowed only when `status == 'ready'` AND this is the latest version.
    - A second decision on the same package version raises `ConflictError`.
    """
    if action not in ALLOWED_ACTIONS:
        raise ValueError(
            f"Invalid decision action {action!r}; allowed: {', '.join(ALLOWED_ACTIONS)}."
        )

    decision_id = f"DEC-{uuid4().hex[:12].upper()}"
    created_at = _utc_now()

    with _open(db) as conn:
        try:
            if not isinstance(conn, Session):
                conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"SELECT {', '.join(_PKG_COLS)} FROM plan_packages WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Package {plan_id!r} not found.")

            pkg = _row_dict(_PKG_COLS, row)

            actor = conn.actor if isinstance(conn, Session) else "local-reviewer"
            content = _canonical_json(
                [
                    plan_id,
                    action,
                    expected_sha256,
                    expected_version,
                    comment,
                    constraints,
                    actor,
                ]
            )[1]
            if request_key:
                prior = conn.execute(
                    "SELECT request_digest FROM plan_receipts WHERE request_key=?",
                    (request_key,),
                ).fetchone()
                if prior:
                    if prior[0] != content:
                        raise ConflictError(
                            "Idempotency key reused with a different decision."
                        )
                    decision = _decisions_for(conn, plan_id)[0]
                    if not isinstance(conn, Session):
                        conn.execute("COMMIT")
                    return dict(
                        **decision, review_state=_ACTION_TO_REVIEW_STATE[action]
                    )
            if current_digest is not None and current_digest != pkg["report_sha256"]:
                raise ConflictError("Report changed. Generate a new proposal.")
            if expected_version is not None and expected_version != pkg["version"]:
                raise ConflictError("Version changed.")
            if (
                _canonical_json(json.loads(pkg["package_json"]))[1]
                != pkg["package_sha256"]
            ):
                raise ConflictError("Stored package changed.")
            if expected_sha256 != pkg["package_sha256"]:
                raise ConflictError("Package digest does not match the stored version.")

            if action == "approve" and approval_guard and (hold := approval_guard()):
                raise ConflictError(hold)
            if action == "approve" and current_digest is not None:
                from .safety import approval_current

                body = json.loads(pkg["package_json"])
                if not approval_current(body, pkg["created_at"]):
                    raise ConflictError(
                        "Safety assessment expired or changed. Generate a revised package."
                    )

            if action == "approve" or isinstance(conn, Session):
                if action == "approve" and pkg["status"] != "ready":
                    raise ConflictError(
                        f"Cannot approve package with status {pkg['status']!r}; status must be 'ready'."
                    )
                latest_version = conn.execute(
                    "SELECT MAX(version) FROM plan_packages WHERE incident_id = ?",
                    (pkg["incident_id"],),
                ).fetchone()[0]
                if pkg["version"] != latest_version:
                    raise ConflictError(
                        f"Cannot approve stale version {pkg['version']}; latest version is {latest_version}."
                    )

            existing = conn.execute(
                "SELECT action FROM plan_decisions WHERE plan_id = ?",
                (plan_id,),
            ).fetchall()
            if existing:
                raise ConflictError(
                    f"A decision ({existing[0][0]!r}) has already been recorded for package {plan_id!r}."
                )

            if (
                action == "reject"
                and current_digest is not None
                and not (comment or "").strip()
            ):
                raise ValueError("Explain why this proposal was rejected.")
            conn.execute(
                f"INSERT INTO plan_decisions ({', '.join(_DEC_COLS)}) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    decision_id,
                    pkg["plan_id"],
                    pkg["version"],
                    pkg["package_sha256"],
                    action,
                    comment,
                    created_at,
                ),
            )
            revision = None
            if action == "request_further_investigation":
                revision = "PLAN-" + uuid4().hex[:12].upper()
                conn.execute(
                    "INSERT INTO plan_jobs(job_id,incident_id,request_key,parent_id,report_digest,state,created_at) VALUES(?,?,?,?,?,?,?)",
                    (
                        revision,
                        pkg["incident_id"],
                        "revision-" + plan_id,
                        plan_id,
                        pkg["report_sha256"],
                        "queued",
                        created_at,
                    ),
                )
                event(conn, revision, "revision_queued", dict(parent=plan_id))
            conn.execute(
                "INSERT INTO plan_receipts(request_key,plan_id,request_digest,actor,revision_id,constraints_json) VALUES(?,?,?,?,?,?)",
                (
                    request_key or decision_id,
                    plan_id,
                    content,
                    actor,
                    revision,
                    json.dumps(constraints or []),
                ),
            )
            event(
                conn,
                plan_id,
                "decision_recorded",
                dict(actor=actor, action=action, revision_job_id=revision),
            )
            if not isinstance(conn, Session):
                conn.execute("COMMIT")
        except Exception:
            if not isinstance(conn, Session) and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

        dec_row = conn.execute(
            f"SELECT {', '.join(_DEC_COLS)} FROM plan_decisions WHERE decision_id = ?",
            (decision_id,),
        ).fetchone()
        decision = _row_dict(_DEC_COLS, dec_row)
        decision.update(
            actor=actor, revision_job_id=revision, constraints=constraints or []
        )
        decision["review_state"] = _ACTION_TO_REVIEW_STATE[action]
        return decision


def prune_local_history(db):
    """Mirror the local 100-report retention window in the same write transaction."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='plan_jobs'"
    ).fetchone():
        return
    expired = """SELECT plan_id FROM plan_packages WHERE incident_id NOT IN (SELECT id FROM history)
                 UNION SELECT job_id FROM plan_jobs WHERE incident_id NOT IN (SELECT id FROM history)"""
    for table in ("plan_receipts", "plan_events", "plan_decisions"):
        db.execute(f"DELETE FROM {table} WHERE plan_id IN ({expired})")
    for table in ("plan_packages", "plan_jobs"):
        db.execute(
            f"DELETE FROM {table} WHERE incident_id NOT IN (SELECT id FROM history)"
        )
