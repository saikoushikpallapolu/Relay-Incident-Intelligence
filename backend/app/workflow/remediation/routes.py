"""Server-owned plans. Approval only records a decision."""

from __future__ import annotations

import asyncio
import hashlib
import html
import inspect
from concurrent.futures import ThreadPoolExecutor
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from .planning import plan_remediation
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from ..replay import ReplayRequest, compare
from .repository import (
    ConflictError,
    NotFoundError,
    _utc_now,
    event,
    events,
    get_package,
    list_versions,
    record_decision,
    save_package,
)
from .store import get_db_path as get_db_path
from .store import run_record, session

router = APIRouter(tags=["remediation"])

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PROVIDERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="relay-planning")


def _safe_filename(plan_id: str, ext: str) -> str:
    if not _SAFE_ID.fullmatch(plan_id):
        raise HTTPException(422, "Invalid plan identifier.")
    return f"{plan_id}.{ext}"


def _report_sha256(run: dict[str, Any]) -> str:
    canonical = json.dumps(
        {k: v for k, v in run.items() if k not in ("review", "reviews", "reviewed")},
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _export_envelope(pkg: dict[str, Any]) -> dict[str, Any]:
    return {
        "plan_id": pkg["plan_id"],
        "incident_id": pkg["incident_id"],
        "version": pkg["version"],
        "parent_plan_id": pkg["parent_plan_id"],
        "status": pkg["status"],
        "review_state": pkg["review_state"],
        "report_sha256": pkg["report_sha256"],
        "package_sha256": pkg["package_sha256"],
        "created_at": pkg["created_at"],
        "package": pkg["package"],
        "decisions": pkg["decisions"],
        "remediation_writes": 0,
    }


def _esc(value: Any) -> str:
    return (
        html.escape(str(value), quote=True)
        .replace(chr(96), "&#96;")
        .replace("[", "&#91;")
        .replace("]", "&#93;")
    )


def _render_markdown(pkg: dict[str, Any]) -> str:
    env = _export_envelope(pkg)
    body = env["package"]
    lines = [
        f"# Relay Approval Package · {_esc(env['plan_id'])}",
        "",
        f"- **Incident:** `{_esc(env['incident_id'])}`",
        f"- **Version:** `{env['version']}`",
        f"- **Parent plan:** `{_esc(env['parent_plan_id'] or 'none')}`",
        f"- **Package status:** `{_esc(env['status'])}`",
        f"- **Review state:** `{_esc(env['review_state'])}`",
        f"- **Report SHA-256:** `{_esc(env['report_sha256'])}`",
        f"- **Package SHA-256:** `{_esc(env['package_sha256'])}`",
        f"- **Created (UTC):** `{_esc(env['created_at'])}`",
        "- **External remediation writes:** `0`",
        "",
        "## Summary",
        "",
        _esc(body.get("summary", "No summary provided.")),
        "",
        *[
            f"## {key.replace('_', ' ').title()}\n\n{_esc(', '.join(body[key]) if isinstance(body[key], list) else body[key])}\n"
            for key in (
                "change",
                "impact",
                "risk",
                "validation",
                "rollback",
                "evidence_ids",
            )
            if body.get(key)
        ],
        "## Diagnostic basis",
        *[
            f"- {_esc(d['cause'])} · {_esc(d['confidence'])} · {_esc(' → '.join(d['path']))} · {_esc(', '.join(d['evidence_ids']))}"
            for d in body.get("diagnoses", [])
        ],
        "",
        "## Candidate comparison",
        *[
            f"- **{_esc(c['candidate_id'])}** · {_esc(c['component'])} · {_esc(c['change'])} "
            f"Evidence {_esc(', '.join(c['evidence_ids']))}. Replay {_esc((c.get('replay') or {}).get('result', 'unavailable'))}. "
            f"{_esc(c['blockers'][0] if c['blockers'] else '')}"
            for c in body.get("candidates", [])
        ],
        "",
        "## Planning trace",
        *[
            f"- **{_esc(v['node'])}** · {_esc(v.get('candidate_id') or 'incident')} · {_esc(v['result'])} · {_esc(v['reason'])}"
            for v in body.get("trace", [])
        ],
        "",
        "## Outstanding checks",
        *[
            "- " + _esc(item)
            for item in body.get("evidence_requests", []) + body.get("sequence", [])
        ],
        "",
        "## Decisions",
        "",
    ]
    if env["decisions"]:
        for d in env["decisions"]:
            if d.get("constraints"):
                lines.append(
                    "- Reviewer constraints · " + _esc(", ".join(d["constraints"]))
                )
            comment = f" — {_esc(d['comment'])}" if d.get("comment") else ""
            lines.append(
                f"- **`{_esc(d['action'])}`** at `{_esc(d['created_at'])}` "
                f"(version `{d['version']}`, digest `{_esc(d['package_sha256'][:12])}…`){comment}"
            )
    else:
        lines.append(
            "- No decision recorded. "
            + (
                "Awaiting human review."
                if env["status"] == "ready"
                else "Approval unavailable."
            )
        )
    if study := body.get("stress_study"):
        lines.extend(["", "## Tested operating conditions", ""])
        for option in study["options"]:
            for case in study["cases"]:
                trial = option["trials"][case["id"]]
                timing = (
                    f" · {trial['drain_s']}s to clear"
                    if trial["drain_s"] is not None
                    else ""
                )
                lines.append(
                    f"- {_esc(option['candidate_id'])} · {_esc(case['label'])} · {_esc(trial['status'])}{timing}"
                )
            regret = option["worst_regret_s"]
            if regret is not None:
                lines.append(
                    f"- {_esc(option['candidate_id'])} · maximum clearance regret {regret}s"
                )
        lines.append(
            "Scenario measurements and capacity boundary probes are recorded in the JSON package."
        )
    lines.extend(["", "## Independent checks", ""])
    for option in body.get("candidates", []):
        assessment = option.get("safety") or {}
        trial = option.get("replay") or {}
        numbers = trial.get("candidate") or {}
        lines.extend(
            [
                "",
                "### " + _esc(option["candidate_id"]),
                "",
                "- Review eligibility · "
                + _esc(assessment.get("verdict", "unverified")),
                "- Replay window · " + _esc(trial.get("window", "unavailable")),
                "- Additional test · "
                + _esc((assessment.get("challenge") or {}).get("result", "not run")),
                "- Risk · " + _esc(option["risk"]),
                "- Rollback · " + _esc(option["rollback"]),
            ]
        )
        for key, unit in (
            ("drain_s", "Seconds to clear"),
            ("backlog", "Remaining scans"),
            ("peak_overload_per_s", "Peak excess scans/s"),
            ("unresolved", "Unresolved in sample"),
            ("rows", "Rows"),
            ("total_cents", "Total cents"),
        ):
            if type(numbers.get(key)) in (int, float):
                lines.append(f"- {unit} · {numbers[key]:,.2f}")
        for gate, item in assessment.get("checks", {}).items():
            lines.append(
                "- "
                + _esc(gate.replace("_", " "))
                + " · "
                + _esc(item["verdict"])
                + " · "
                + _esc(item["explanation"])
            )
        for note in trial.get("limitations", []):
            lines.append("- " + _esc(note))
    lines.extend(
        [
            "",
            "The matching JSON download contains all inputs, measurements and replay series. Compare the package SHA-256 above to verify the version.",
            "",
            "_Recording an approval stops the workflow. Relay never executes changes._",
            "",
        ]
    )
    return "\n".join(line.rstrip() for line in lines) + "\n"


def safe_text(value):
    if re.search(
        r"(?i)(://|bearer\s|password|secret|api[-_ ]?key|token\s*[:=]|[a-z0-9_-]{36,})",
        value,
    ):
        return "[redacted]"
    return " ".join(value.split())


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class CreatePlanRequest(Strict):
    parent_plan_id: str | None = Field(None, pattern=r"^PLAN-[A-F0-9]{12}$")
    idempotency_key: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{8,80}$")


class DecisionRequest(Strict):
    action: Literal["approve", "reject", "request_further_investigation"]
    version: int = Field(ge=1)
    expected_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{8,80}$")
    comment: str | None = Field(None, max_length=1000)
    constraints: list[
        Annotated[
            str,
            Field(
                pattern=r"^(fixed_quota|no_schema_change|no_downtime|protect=[a-z][a-z0-9-]{0,39}|(max_cost|max_quota_per_s)=[0-9]{1,8})$"
            ),
        ]
    ] = Field(default_factory=list, max_length=12)


class Proposal(Strict):
    status: Literal["ready", "blocked", "needs_evidence"]
    summary: str = Field(min_length=1, max_length=500)
    action: Literal["pace_queue", "restore_contract", "investigate"] = "investigate"
    change: str = Field("", max_length=1000)
    impact: str = Field("", max_length=1000)
    risk: str = Field("", max_length=1000)
    validation: str = Field("", max_length=1000)
    rollback: str = Field("", max_length=1000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=32)
    replay: ReplayRequest | None = None


def get_planner():
    """The built-in LangGraph planner can also run without the web service."""
    return plan_remediation


def get_verifier():
    from .verification import verify_candidate

    return verify_candidate


async def invoke(fn, *args):
    import copy

    args = copy.deepcopy(args)
    if inspect.iscoroutinefunction(fn):
        return await fn(*args)
    result = await asyncio.get_running_loop().run_in_executor(_PROVIDERS, fn, *args)
    return await result if inspect.isawaitable(result) else result


async def generate(run, planner, verifier, context, model=None):
    if planner is plan_remediation:
        return await plan_remediation(run, context, verifier, model)
    if planner:
        draft = Proposal.model_validate(await invoke(planner, run, context))
    else:
        draft = Proposal(
            status="needs_evidence",
            summary="No verified recommendation. Connect a planner and check the evidence.",
        )
    body = draft.model_dump(exclude={"replay"})
    for name, value in body.items():
        if isinstance(value, str):
            body[name] = safe_text(value)
    supported = [
        p for p in run.get("proofs", []) if p.get("report", {}).get("root_cause")
    ]
    refs = {ref for proof in supported for ref in proof.get("ordered_ids", [])}
    ids = {item.get("id") for item in run.get("evidence", [])}
    if not set(draft.evidence_ids) <= ids:
        raise ValueError("invalid evidence")
    body.update(
        schema_version=2,
        **context,
        verified_by_server=False,
        causes=[p["key"] for p in supported],
        gates={},
        usage={"planner_calls": int(planner is not None)},
    )
    if draft.replay:
        result = await asyncio.to_thread(compare, draft.replay)
        body["replay"] = result.model_dump()
        body["parameters"] = draft.replay.model_dump(
            exclude={"load", "timeout_ms"}, exclude_none=True
        )
    if draft.status == "ready":
        expected = "quota" if draft.action == "pace_queue" else "schema"
        relevant = {
            ref
            for proof in supported
            if proof.get("key") == expected
            for ref in proof.get("ordered_ids", [])
        }
        checks = ("summary", "change", "impact", "risk", "validation", "rollback")
        if (
            not relevant.intersection(draft.evidence_ids)
            or not set(draft.evidence_ids) <= refs
            or not all(body[k] and body[k] != "[redacted]" for k in checks)
            or draft.action == "investigate"
            or not draft.replay
            or body["replay"]["result"] != "passed"
            or (draft.action == "pace_queue") != (draft.replay.fixture == "queue-v1")
            or (
                "fixed_quota" in context["constraints"]
                and draft.replay.quota is not None
            )
            or (
                "no_schema_change" in context["constraints"]
                and draft.action == "restore_contract"
            )
        ):
            body["status"] = "blocked"
        elif verifier:
            gates = await invoke(verifier, run, body)
            if (
                isinstance(gates, dict)
                and set(gates) == {"evidence", "impact", "risk", "rollback", "replay"}
                and all(g in ("pass", "fail", "unknown") for g in gates.values())
            ):
                body["gates"] = gates
                body["verified_by_server"] = all(g == "pass" for g in gates.values())
        if not body["verified_by_server"]:
            body["status"] = "blocked"
    return body


def accepted(pkg):
    keys = (
        "plan_id",
        "incident_id",
        "version",
        "status",
        "review_state",
        "package_sha256",
    )
    return {k: pkg[k] for k in keys} | dict(
        job_id=pkg["plan_id"], status_url=f"/api/plans/{pkg['plan_id']}"
    )


def job_status(db, pid):
    row = db.execute(
        "SELECT incident_id,state,parent_id FROM plan_jobs WHERE job_id=?", (pid,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Plan not found")
    state = row[1]
    if state.startswith("running:"):
        until = datetime.fromisoformat(state.split(":", 1)[1])
        state = "pending" if until > datetime.now(UTC) else "interrupted"
    return dict(
        job_id=pid,
        plan_id=pid,
        status=state,
        incident_id=row[0],
        parent_plan_id=row[2],
        status_url=f"/api/plans/{pid}",
    )


@router.post("/api/runs/{incident_id}/plans", status_code=202)
def create_plan(
    incident_id: str,
    body: CreatePlanRequest,
    db=Depends(session),
    planner=Depends(get_planner),
    verifier=Depends(get_verifier),
):
    return start_plan(incident_id, body, db, planner, verifier)


def start_plan(incident_id, body, db, planner, verifier, model=None):
    if not _SAFE_ID.fullmatch(incident_id):
        raise HTTPException(422, "Invalid incident")
    run = run_record(db, incident_id)
    if not run or run.get("id") != incident_id:
        raise HTTPException(404, "Incident not found")
    digest = _report_sha256(run)
    parent = body.parent_plan_id
    key = "revision-" + parent if parent else "new-" + (body.idempotency_key or digest)
    prior = db.execute(
        "SELECT job_id,report_digest,state FROM plan_jobs WHERE incident_id=? AND request_key=?",
        (incident_id, key),
    ).fetchone()
    if prior:
        if digest != prior[1]:
            raise HTTPException(409, "Report changed. Start a new plan.")
        if prior[2] == "complete":
            return accepted(get_package(db, prior[0]))
    running = db.execute(
        "SELECT job_id FROM plan_jobs WHERE incident_id=? AND state LIKE ?",
        (incident_id, "running:%"),
    ).fetchall()
    for (job_id,) in running:
        info = job_status(db, job_id)
        if info["status"] == "pending":
            return info
        db.execute("UPDATE plan_jobs SET state='interrupted' WHERE job_id=?", (job_id,))
        event(db, job_id, "interrupted", {})
    versions = list_versions(db, incident_id)
    job_count = db.execute(
        "SELECT count(*) FROM plan_jobs WHERE incident_id=?", (incident_id,)
    ).fetchone()[0]
    if len(versions) >= 20 or (not prior and job_count >= 24):
        raise HTTPException(429, "Version budget exhausted")
    constraints = []
    if parent:
        if (
            not prior
            or not versions
            or versions[-1]["plan_id"] != parent
            or versions[-1]["review_state"] != "revision_requested"
        ):
            raise HTTPException(409, "Revision requires the latest review request")
        constraints = list(
            dict.fromkeys(
                versions[-1]["package"].get("constraints", [])
                + versions[-1]["decisions"][0]["constraints"]
            )
        )
    elif (
        versions
        and versions[-1]["report_sha256"] == digest
        and db.execute(
            "SELECT 1 FROM plan_jobs WHERE job_id=?", (versions[-1]["plan_id"],)
        ).fetchone()
    ):
        return accepted(versions[-1])
    version = len(versions) + 1
    pid = prior[0] if prior else "PLAN-" + uuid4().hex[:12].upper()
    if not prior:
        db.execute(
            "INSERT INTO plan_jobs(job_id,incident_id,request_key,parent_id,report_digest,state,created_at) VALUES(?,?,?,?,?,?,?)",
            (pid, incident_id, key, parent, digest, "queued", _utc_now()),
        )
    if db.postgres and not db.source:
        db.execute(
            "INSERT INTO plan_reports(incident_id,payload) VALUES(?,?) ON CONFLICT(owner_key,incident_id) DO UPDATE SET payload=excluded.payload",
            (incident_id, json.dumps(run, allow_nan=False)),
        )
    ctx = dict(
        incident_id=incident_id,
        report_sha256=digest,
        version=version,
        parent_plan_id=parent,
        constraints=constraints,
    )
    if planner is plan_remediation:
        if parent:
            previous = versions[-1]["package"]
            ctx["prior_objections"] = [
                {
                    "version": versions[-1]["version"],
                    "candidate_id": candidate["candidate_id"],
                    "gate": gate,
                    "code": item["code"],
                }
                for candidate in previous.get("candidates", [])
                for gate, item in (candidate.get("safety") or {})
                .get("checks", {})
                .items()
                if item["verdict"] != "pass"
            ]
        ctx["prior_calls"] = sum(
            v["package"].get("usage", {}).get("planner_calls", 0) for v in versions
        )
    attempts = db.execute(
        "SELECT count(*) FROM plan_events WHERE plan_id=? AND event_type='planning_started'",
        (pid,),
    ).fetchone()[0]
    if attempts >= 4:
        raise HTTPException(429, "Retry budget exhausted")
    lease = "running:" + (datetime.now(UTC) + timedelta(seconds=15)).isoformat()
    db.execute("UPDATE plan_jobs SET state=? WHERE job_id=?", (lease, pid))
    event(db, pid, "planning_started", dict(version=version))
    db.conn.commit()  # Make progress visible. Never hold a lock during planning.
    failure = None
    try:

        async def build():
            async with asyncio.timeout(6):
                return await generate(run, planner, verifier, ctx, model)

        package = asyncio.run(build())
    except Exception as exc:
        failure = "timeout" if isinstance(exc, TimeoutError) else "invalid_proposal"
    db.resume()
    current = db.execute(
        "SELECT state FROM plan_jobs WHERE job_id=?", (pid,)
    ).fetchone()
    if not current or current[0] != lease:
        raise HTTPException(409, "Job superseded")
    if _report_sha256(run_record(db, incident_id) or {}) != digest:
        db.execute("UPDATE plan_jobs SET state='stale' WHERE job_id=?", (pid,))
        event(db, pid, "stale", {})
        return JSONResponse({"detail": "Report changed during planning"}, 409)
    if failure:
        kind = failure
        db.execute("UPDATE plan_jobs SET state=? WHERE job_id=?", (kind, pid))
        event(db, pid, kind, {})
        return JSONResponse(
            {"job_id": pid, "detail": kind, "retry": "Repeat the same request"}, 503
        )
    for visit in package.get("trace", []):
        event(db, pid, "planning_visit", visit)
    if package.get("safety_audit"):
        for category, codes in package["safety_audit"].items():
            if codes:
                event(db, pid, category, {"reason_codes": codes})
    if package.get("replay"):
        event(db, pid, "replay_completed", dict(result=package["replay"]["result"]))
    try:
        pkg = save_package(
            db,
            incident_id=incident_id,
            plan_id=pid,
            version=version,
            parent_plan_id=parent,
            status=package["status"],
            report_sha256=digest,
            package=package,
        )
    except ConflictError as exc:
        raise HTTPException(409, "Version conflict") from exc
    db.execute("UPDATE plan_jobs SET state='complete' WHERE job_id=?", (pid,))
    return accepted(pkg)


@router.get("/api/runs/{incident_id}/plans")
def get_incident_plans(
    incident_id: str,
    response: Response,
    db_path=Depends(session),
):
    if not _SAFE_ID.fullmatch(incident_id):
        raise HTTPException(422, "Invalid incident identifier.")
    versions = list_versions(db_path, incident_id)
    if not versions and run_record(db_path, incident_id) is None:
        raise HTTPException(404, "Incident not found.")
    response.headers["Cache-Control"] = "no-store"
    return {
        "incident_id": incident_id,
        "versions": [
            {
                "plan_id": v["plan_id"],
                "version": v["version"],
                "parent_plan_id": v["parent_plan_id"],
                "status": v["status"],
                "review_state": v["review_state"],
                "package_sha256": v["package_sha256"],
                "created_at": v["created_at"],
            }
            for v in versions
        ],
    }


def review_hold(run, package):
    if not run:
        return "Incident unavailable. Run a fresh investigation."
    if any(item["decision"] in ("reject", "reopen") for item in run.get("reviews", [])):
        return (
            "Diagnosis disputed. Run a fresh investigation before approving a proposal."
        )
    if run.get("recovered") or run.get("review") == "Rejected":
        return "Monitor recovered or diagnosis rejected. Review a fresh observation."
    if run.get("source") == "Live simulation":
        from .. import server

        sid = server.visitor.get()
        line = server.lines.get(sid) if sid else server.line
        if (
            not line
            or not line.fault
            or line.phase != "Diagnosed"
            or (line.result or {}).get("id") != run["id"]
        ):
            return "This live incident has ended or changed. Its plan is historical."
        selected = next(
            (
                c
                for c in package.get("candidates", [])
                if c["candidate_id"] == package.get("selected_candidate_id")
            ),
            None,
        )
        if selected and selected["cause"] == "quota":
            params = selected["parameters"]
            if (
                line.rate != params["current_per_s"]
                or line.load != params["arrivals_per_s"]
                or line.worker_capacity != params["worker_capacity_per_s"]
            ):
                return "Throughput changed since replay. Investigate again."
            throughput = min(
                params["quota_per_s"] / (1 + params["retries_per_item"]),
                params.get("admission_per_s", float("inf")),
            )
            if line.pending > 300 * (throughput - params["arrivals_per_s"]):
                return "The current backlog exceeds the verified recovery window. Investigate again."
    return None


@router.get("/api/plans/{plan_id}")
def read_plan(
    plan_id: str,
    response: Response,
    db_path=Depends(session),
):
    if not _SAFE_ID.fullmatch(plan_id):
        raise HTTPException(422, "Invalid plan identifier.")
    pkg = get_package(db_path, plan_id)
    if pkg is None:
        return job_status(db_path, plan_id)
    response.headers["Cache-Control"] = "no-store"
    return _export_envelope(pkg) | {
        "approval_hold": review_hold(
            run_record(db_path, pkg["incident_id"]), pkg["package"]
        )
    }


@router.get("/api/plans/{plan_id}/events/{after}")
@router.get("/api/plans/{plan_id}/events")
def read_plan_events(
    plan_id: str,
    response: Response,
    after: int = 0,
    db_path=Depends(session),
):
    if not _SAFE_ID.fullmatch(plan_id):
        raise HTTPException(422, "Invalid plan identifier.")
    if not 0 <= after <= 2147483647:
        raise HTTPException(422, "Cursor 'after' must be non-negative.")
    pkg = get_package(db_path, plan_id)
    if pkg is None:
        job_status(db_path, plan_id)
    entries = events(db_path, plan_id, after)
    response.headers["Cache-Control"] = "no-store"
    return {
        "plan_id": plan_id,
        "events": entries,
        "next_cursor": entries[-1]["seq"] if entries else after,
    }


@router.post("/api/plans/{plan_id}/decisions", status_code=201)
def create_decision(
    plan_id: str,
    body: DecisionRequest,
    response: Response,
    db_path=Depends(session),
):
    if not _SAFE_ID.fullmatch(plan_id):
        raise HTTPException(422, "Invalid plan identifier.")
    pkg = get_package(db_path, plan_id)
    if not pkg:
        raise HTTPException(404, "Unknown plan")
    run = run_record(db_path, pkg["incident_id"])
    if not run:
        raise HTTPException(404, "Incident unavailable")
    job = db_path.execute(
        "SELECT state FROM plan_jobs WHERE job_id=?", (plan_id,)
    ).fetchone()
    if not job or job[0] != "complete":
        raise HTTPException(409, "Legacy proposal. Rebuild from verified evidence.")
    if body.constraints and body.action != "request_further_investigation":
        raise HTTPException(422, "Constraints require a revised review.")
    if body.action == "request_further_investigation" and pkg["version"] >= 20:
        raise HTTPException(429, "Version budget exhausted")
    if body.action == "approve" and not pkg["package"].get("verified_by_server"):
        raise HTTPException(409, "Independent checks have not passed")
    try:
        decision = record_decision(
            db_path,
            plan_id=plan_id,
            expected_sha256=body.expected_sha256,
            action=body.action,
            comment=safe_text(body.comment) if body.comment else None,
            request_key=body.idempotency_key,
            constraints=body.constraints,
            expected_version=body.version,
            current_digest=_report_sha256(run),
            approval_guard=lambda: review_hold(run, pkg["package"]),
        )
    except NotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    response.headers["Cache-Control"] = "no-store"
    return decision


@router.get("/api/plans/{plan_id}/export/json")
def export_plan_json(
    plan_id: str,
    db_path=Depends(session),
):
    filename = _safe_filename(plan_id, "json")
    pkg = get_package(db_path, plan_id)
    if pkg is None:
        raise HTTPException(404, "Plan not found.")
    return JSONResponse(
        content=_export_envelope(pkg)
        | {
            "approval_hold": review_hold(
                run_record(db_path, pkg["incident_id"]), pkg["package"]
            )
        },
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/plans/{plan_id}/export/md")
def export_plan_markdown(
    plan_id: str,
    db_path=Depends(session),
):
    filename = _safe_filename(plan_id, "md")
    pkg = get_package(db_path, plan_id)
    if pkg is None:
        raise HTTPException(404, "Plan not found.")
    return PlainTextResponse(
        content=(
            "**Review hold** · " + hold + "\n\n"
            if (
                hold := review_hold(
                    run_record(db_path, pkg["incident_id"]), pkg["package"]
                )
            )
            else ""
        )
        + _render_markdown(pkg),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def automatic_plan(incident_id, model=None):
    """Re-use server session partitioning without accepting client identity or package data."""
    from contextlib import contextmanager
    from .. import server

    with contextmanager(session)(None, get_db_path()) as db:
        providers = server.app.dependency_overrides
        result = start_plan(
            incident_id,
            CreatePlanRequest(),
            db,
            providers.get(get_planner, get_planner)(),
            providers.get(get_verifier, get_verifier)(),
            model,
        )
        if isinstance(result, JSONResponse):
            return json.loads(result.body)
        return result


def plan_offline(report, model=None, verifier=get_verifier()):
    """Use the same committed job, trace and serialization path as HTTP, without starting a server."""
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from .store import local

    with TemporaryDirectory() as tmp, local(Path(tmp) / "review.db") as db:
        db.execute(
            "INSERT INTO history VALUES(?,?)",
            (report["id"], json.dumps(report, allow_nan=False)),
        )
        result = start_plan(
            report["id"], CreatePlanRequest(), db, get_planner(), verifier, model
        )
        if isinstance(result, JSONResponse):
            return (
                json.loads(result.body),
                "Planning unavailable. Diagnosis retained.",
                [],
            )
        pid = result["plan_id"]
        pkg = get_package(db, pid)
        return _export_envelope(pkg), _render_markdown(pkg), events(db, pid, 0)
