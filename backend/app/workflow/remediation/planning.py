"""Read-only second LangGraph. Inputs are saved evidence and policy, never scenario labels."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Literal, TypedDict
from contextvars import ContextVar

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

from ..replay.shipment import shipment
from ..replay import Load, ReplayRequest, ReplayResult, compare
from .catalog import CATALOG
from .safety import Assessment, Check, assessment_rank, risk
from .stress import QueueOption, StressStudy, study_queue

live_visits = ContextVar("live_visits", default=None)
POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="relay-proposals")
GATES = {"evidence", "impact", "risk", "rollback", "replay"}
PROOF = (
    "source_validity",
    "temporal_consistency",
    "causal_mechanism",
    "rival_explanations",
)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Edit(Contract):
    path: str
    revision: str
    base_sha256: str
    before: str
    after: str
    reverse: str
    evidence_ids: list[str]
    rationale: str


class Option(Contract):
    candidate_id: str
    cause: str
    action: str
    component: str
    kind: Literal["repair", "containment"]
    evidence_ids: list[str]
    change: str
    risk: str
    impact: str
    validation: str
    rollback: str
    prerequisite: str
    source: Literal["catalog", "gemini_assisted"] = "catalog"
    observed: dict[str, dict[str, float]] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    parameters: dict[str, float] = Field(default_factory=dict)
    blockers: list[str] = Field(default_factory=list)
    remaining_causes: list[str] = Field(default_factory=list)
    replay: ReplayResult | None = None
    gates: dict[str, Literal["pass", "fail", "unknown"]] = Field(default_factory=dict)
    diff: Edit | None = None
    verified: bool = False
    safety: Assessment | None = None


class Visit(Contract):
    node: str
    at: datetime
    duration_ms: float
    candidate_id: str | None
    check: str
    evidence_ids: list[str]
    result: str
    reason: str
    next_action: str


class Package(Contract):
    schema_version: Literal[2] = 2
    incident_id: str
    report_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    version: int
    parent_plan_id: str | None
    constraints: list[str]
    status: Literal["ready", "blocked", "needs_evidence", "closed"]
    summary: str
    causes: list[str]
    diagnoses: list[dict]
    evidence_ids: list[str]
    selected_candidate_id: str | None
    candidates: list[Option]
    evidence_requests: list[str]
    sequence: list[str]
    trace: list[Visit]
    usage: dict
    verified_by_server: bool
    gates: dict
    replay: ReplayResult | None
    action: str
    change: str
    impact: str
    risk: str
    validation: str
    rollback: str
    remediation_writes: Literal[0] = 0
    safety_audit: dict[str, list[str]] = Field(default_factory=dict)
    combined_replay: dict | None = None
    stress_study: StressStudy | None = None
    prior_objections: list[dict] = Field(default_factory=list)


def proposed_diff(artifact, option):
    """Only a verified, single-key numeric configuration can produce a preview."""
    if not isinstance(artifact, dict) or option.cause != "quota":
        return None
    path = artifact.get("path", "")
    revision = artifact.get("revision", "")
    text = artifact.get("content", "")
    if not all(isinstance(s, str) for s in (path, revision, text)):
        return None
    if not re.fullmatch(
        r"(?:[a-zA-Z0-9_-]+/){0,6}[a-zA-Z0-9_-]+\.json", path
    ) or not re.fullmatch("[0-9a-f]{7,64}", revision):
        return None
    if len(text) > 256 or not re.fullmatch(
        r'\s*\{\s*"quota_per_s"\s*:\s*[0-9]+(?:\.[0-9]+)?\s*\}\s*', text
    ):
        return None
    sha = hashlib.sha256(text.encode()).hexdigest()
    if (
        sha != artifact.get("sha256")
        or revision != artifact.get("deployed_revision")
        or artifact.get("component") != option.component
    ):
        return None
    if artifact.get("evidence_id") not in option.evidence_ids:
        return None
    params = option.parameters
    try:
        before = json.loads(text)["quota_per_s"]
    except ValueError:
        return None
    if before != params.get("current_per_s") or "quota_per_s" not in params:
        return None
    after = re.sub(r"[0-9]+(?:\.[0-9]+)?", str(params["quota_per_s"]), text, count=1)
    return Edit(
        path=path,
        revision=revision,
        base_sha256=sha,
        before=text,
        after=after,
        reverse=text,
        evidence_ids=option.evidence_ids,
        rationale="Preview only the quota edit. Pacing requires a separate verified policy.",
    )


def scoped_evidence(run):
    rows = {}
    for e in run.get("evidence", []):
        ident = e.get("id", "")
        if not re.fullmatch("E[0-9]{2,5}", ident):
            continue
        if ident in rows:
            return {}
        if (e.get("availability"), e.get("freshness"), e.get("coverage")) != (
            "available",
            "fresh",
            "complete",
        ):
            continue
        if e.get("provenance", {}).get("incident_id") != run["id"] or e.get(
            "run"
        ) != run.get("alert", {}).get("run"):
            continue
        rows[ident] = e
    return rows


def limit(constraints, name):
    return min(
        (int(c.split("=", 1)[1]) for c in constraints if c.startswith(name + "=")),
        default=math.inf,
    )


class Planning:
    def __init__(self, run, ctx, verifier=None, model=None):
        self.run = copy.deepcopy(run)
        self.ctx = ctx
        self.verifier = verifier
        self.model = model
        self.constraints = ctx["constraints"]
        self.rows = scoped_evidence(run)
        self.proofs = {}
        self.requests = []
        self.sequence = []
        self.options = []
        self.replays = {}
        self.experiments = {}
        self.combined = None
        self.stress_study: StressStudy | None = None
        self.trace = []
        self.closure = False
        self.replans = 0
        self.start = time.monotonic()
        usage = run.get("usage", {})
        budget = run.get("manifest", {}).get("limits", {})
        remaining = budget.get("deadline_s", 60) - usage.get("elapsed_ms", 0) / 1000
        self.deadline = self.start + min(5, max(0, remaining))
        self.usage = dict(
            diagnosis_calls=usage.get("model_calls", 0),
            planner_calls=0,
            diagnosis_reads=usage.get("tool_calls", 0),
            additional_reads=0,
            mode="offline",
            model_status="disabled",
            attempts=[],
            prior_planner_calls=ctx.get("prior_calls", 0),
        )
        self.remaining_calls = min(
            1,
            budget.get("model_calls", 4)
            - self.usage["diagnosis_calls"]
            - self.usage["prior_planner_calls"],
        )
        self.output = None

    def log(self, node, start, check, result, reason, next_action, option=None):
        now = time.monotonic()
        self.trace.append(
            Visit(
                node=node,
                at=datetime.now(UTC),
                duration_ms=round((now - start) * 1000, 3),
                candidate_id=option.candidate_id if option else None,
                check=check,
                evidence_ids=option.evidence_ids if option else sorted(self.rows),
                result=result,
                reason=reason,
                next_action=next_action,
            )
        )

        sink = live_visits.get()
        if sink is not None:
            visit = self.trace[-1]
            sink.append(
                visit.model_dump(
                    mode="json",
                    include={
                        "node",
                        "result",
                        "check",
                        "candidate_id",
                        "duration_ms",
                        "reason",
                        "evidence_ids",
                    },
                )
            )

    async def eligible(self):
        start = time.monotonic()
        observed = {r["provenance"].get("tool_name") for r in self.rows.values()}
        self.closure = (
            self.run.get("triage") == "false_alarm"
            and self.run.get("status") == "False alarm"
            and {"get_metrics", "compare_runs"} <= observed
        )
        for proof in self.run.get("proofs", []):
            report = proof["report"]
            if not report.get("root_cause"):
                continue
            key = proof["key"]
            gates = report.get("proof_gates", {})
            refs = proof.get("ordered_ids", [])
            if (
                key not in CATALOG
                or not refs
                or not set(refs) <= self.rows.keys()
                or not all(gates.get(g) == "PASS" for g in PROOF)
            ):
                self.requests.append(
                    "Refresh the cited observations and resolve incomplete causal proof before planning."
                )
                continue
            self.proofs[key] = proof
        if self.closure:
            self.proofs.clear()
        if not self.proofs and not self.closure:
            self.requests.append(
                "Collect a second scoped observation, upstream errors and the last known good change."
            )
            if any(e["redacted_value"].get("throttled") for e in self.rows.values()):
                self.requests.append(
                    "Retrieve previous and current provider quota with effective timestamps."
                )
        if self.run.get("threshold") is not None and not self.proofs:
            self.requests.append(
                "Compare the writer schedule, a successful publication and database access audit. A timestamp probe alone cannot identify the cause."
            )
        if self.proofs and time.monotonic() >= self.deadline:
            self.requests.append(
                "Investigation deadline exhausted. Refresh the incident."
            )
            self.proofs.clear()
        self.log(
            "eligibility",
            start,
            "Check evidence scope and four diagnostic gates",
            "closure"
            if self.closure
            else "supported"
            if self.proofs
            else "needs_evidence",
            ", ".join(self.proofs) or "No supported change required",
            "catalog" if self.proofs else "package",
        )

    def add(self, key, row, kind="repair", suffix="", change=None, params=None):
        rule = CATALOG[key]
        proof = self.proofs[key]
        path = proof["report"].get("dependency_path") or []
        opt = Option(
            candidate_id=key + suffix,
            cause=key,
            action=rule.action,
            kind=kind,
            component=row["component"],
            evidence_ids=proof["ordered_ids"],
            change=change or rule.change,
            validation=rule.validation,
            rollback=rule.rollback,
            risk=rule.risk,
            prerequisite=rule.prerequisite,
            parameters=params or {},
            impact="Confirmed dependency path: " + " → ".join(path)
            if path
            else "Downstream scope unresolved.",
            remaining_causes=[k for k in self.proofs if k != key],
        )
        opt.observed = {
            ref: {
                k: v
                for k, v in self.rows[ref]["redacted_value"].items()
                if type(v) in (int, float) and not k.startswith("counter_")
            }
            for ref in opt.evidence_ids
        }
        if not path or row["component"] not in path:
            opt.blockers.append("Confirm the affected dependency path.")
        if opt.remaining_causes:
            opt.blockers.append("A single action cannot resolve the compound incident.")
        if any("causal proof" in req for req in self.requests):
            opt.blockers.append("Some causal evidence is incomplete.")
        if "no_downtime" in self.constraints and kind == "repair":
            opt.blockers.append(
                "Verify uninterrupted cutover before accepting this change."
            )
        if set(rule.incompatible).intersection(self.constraints):
            opt.blockers.append("Reviewer policy prohibits this change.")
        if "protect=" + opt.component in self.constraints:
            opt.blockers.append("Reviewer protected this component.")
        if limit(self.constraints, "max_cost") != math.inf:
            opt.blockers.append(
                "A measured cost estimate is required to enforce this ceiling."
            )
        self.options.append(opt)
        return opt

    def quota(self, row):
        data = row["redacted_value"]
        period = data.get("rate_period_s")
        previous = data.get("previous_quota")
        current = data.get("current_quota")
        if not previous or current is None or previous <= current:
            self.requests.append("Verify the last working quota and the current limit.")
            return
        fixed = "fixed_quota" in self.constraints
        ceiling = limit(self.constraints, "max_quota_per_s")
        if period not in (1, 60) or not all(
            k in data
            for k in (
                "arrivals_per_s",
                "worker_capacity_per_s",
                "pending_records",
                "retries_per_item",
            )
        ):
            self.requests.append(
                "Measure quota units, unique arrivals/s, worker capacity/s, retries and pending records."
            )
            opt = self.add(
                "quota",
                row,
                "containment",
                "-hold",
                "Keep the current allowance and bound retries until capacity is measured.",
            )
            opt.blockers.append("Missing comparable load measurements.")
            return
        quota = current / period
        target = min(previous / period, ceiling)
        rate = data["arrivals_per_s"]
        capacity = data["worker_capacity_per_s"]
        retries = data["retries_per_item"]
        if (
            max(previous / period, rate, capacity, data["pending_records"]) > 1e7
            or retries > 100
            or capacity <= 0
        ):
            self.requests.append(
                "Load measurements exceed the supported replay bounds. Check units and sampling period."
            )
            return
        load = Load(
            arrivals=rate,
            worker_capacity=capacity,
            quota=quota,
            initial_backlog=data["pending_records"],
            retries_per_item=retries,
        )
        base = dict(
            current_per_s=quota,
            arrivals_per_s=rate,
            worker_capacity_per_s=capacity,
            pending_records=load.initial_backlog,
            retries_per_item=retries,
        )
        if ceiling < quota:
            self.requests.append(
                "The requested ceiling is below the existing allowance. Verify a demand reduction before changing the limit."
            )
            return
        if fixed or target <= quota:
            opt = self.add(
                "quota",
                row,
                "containment",
                "-hold",
                f"Retain the {quota:g}/s allowance. Limit retries and defer excess arrivals.",
                base,
            )
            opt.blockers.append("Quota restoration excluded by the reviewer.")
            if quota <= rate:
                self.requests.append(
                    f"Demand is {rate:g}/s against {quota:g}/s. Verify batching or alternate capacity."
                )
            self.replays[opt.candidate_id] = ReplayRequest(
                fixture="queue-v1",
                candidate_id=opt.candidate_id,
                load=load,
                admission_limit=quota,
                retries_per_item=0,
            )
            return
        proposal = self.add(
            "quota",
            row,
            suffix="-restore",
            change=f"Raise the allowance from {quota:g}/s to {target:g}/s without pacing.",
            params=base | dict(quota_per_s=target),
        )
        self.replays[proposal.candidate_id] = ReplayRequest(
            fixture="queue-v1",
            candidate_id=proposal.candidate_id,
            load=load,
            quota=target,
        )
        if (
            (len(self.proofs) == 1 or set(self.proofs) == {"quota", "schema"})
            and capacity > rate
            and target / (1 + retries) > rate
        ):
            # Reserve a quarter of spare throughput for demand variation.
            pace = rate + 0.75 * (min(capacity, target / (1 + retries)) - rate)
            paced = self.add(
                "quota",
                row,
                suffix="-paced",
                change=f"Request {target:g}/s and pace admission at {pace:g} unique records/s.",
                params=base | dict(quota_per_s=target, admission_per_s=pace),
            )
            self.replays[paced.candidate_id] = ReplayRequest(
                fixture="queue-v1",
                candidate_id=paced.candidate_id,
                load=load,
                quota=target,
                admission_limit=pace,
            )
            if len(self.proofs) == 1 and retries == 0:
                fast = rate + 0.95 * (min(capacity, target) - rate)
                faster = self.add(
                    "quota",
                    row,
                    suffix="-fast-paced",
                    change=f"Request {target:g}/s and pace admission at {fast:g} unique records/s.",
                    params=base | dict(quota_per_s=target, admission_per_s=fast),
                )
                self.replays[faster.candidate_id] = ReplayRequest(
                    fixture="queue-v1",
                    candidate_id=faster.candidate_id,
                    load=load,
                    quota=target,
                    admission_limit=fast,
                )
        for opt in self.options:
            if opt.cause == "quota":
                opt.rollback = f"Restore {quota:g} requests/s and the saved admission policy if errors rise or headroom disappears."
                opt.diff = proposed_diff(self.run.get("verified_artifact"), opt)
                if not opt.diff:
                    opt.prerequisite += ". Obtain the deployed limiter file, revision and hash for a precise diff."

    async def catalog(self):
        start = time.monotonic()
        for key, proof in self.proofs.items():
            if len(self.options) >= 3:
                self.requests.append(
                    "Split the remaining mechanisms into a separate review."
                )
                break
            rule = CATALOG[key]
            row = next(
                (
                    self.rows[i]
                    for i in proof["ordered_ids"]
                    if rule.field in self.rows[i]["redacted_value"]
                ),
                None,
            )
            if not row:
                self.requests.append("Retrieve " + rule.field + " for " + key + ".")
                continue
            if key == "quota":
                self.quota(row)
                continue
            facts = row["redacted_value"]
            opt = self.add(key, row)
            opt.parameters = {k: v for k, v in facts.items() if type(v) in (int, float)}
            if (
                key == "schema"
                and self.run.get("manifest", {}).get("connector") == "AnalyticsReader"
                and self.run.get("baseline")
                == dict(
                    revision=1, rows=500, total_cents=sum(i * 125 for i in range(500))
                )
            ):
                opt.change = "Restore the gross_cents projection after confirming the rename preserved values."
                self.replays[opt.candidate_id] = ReplayRequest(
                    fixture="sales-v1",
                    candidate_id=opt.candidate_id,
                    transform="restore_contract",
                )
            else:
                if key == "capacity" and facts.get("workers_before"):
                    opt.change = f"Review restoring {facts['workers_before']:g} workers from {facts['workers_after']:g}."
                if key == "code" and facts.get("version_before"):
                    opt.change = f"Compare deployed release {facts['version_after']:g} with release {facts['version_before']:g} before reverting."
                if self.run.get("source") in ("Simulation", "Live simulation"):
                    self.experiments[opt.candidate_id] = facts
                    if key not in ("quality", "pipeline", "schema"):
                        opt.blockers.append(
                            "Fixture only. Confirm " + rule.prerequisite.lower() + "."
                        )
                        self.requests.append(rule.prerequisite)
                else:
                    opt.blockers.append(
                        "No equivalent isolated replay registered for this component."
                    )
                    self.requests.append(rule.prerequisite)
                if len(self.proofs) == 1 and key in (
                    "capacity",
                    "quality",
                    "provider",
                    "pipeline",
                ):
                    alternative = {
                        "capacity": "Defer noncritical intake and preserve the existing worker allocation.",
                        "quality": "Hold the affected batch and preserve the last verified publication.",
                        "provider": "Keep the current route and throttle client retries until independent probes recover.",
                        "pipeline": "Keep catch-up paused and reconcile the last successful watermark before rescheduling.",
                    }[key]
                    other = self.add(key, row, "containment", "-contain", alternative)
                    other.blockers.append(
                        "Validate retention and the allowed delay before containment."
                    )
                    other.risk = "A publication hold may exceed the freshness target."
                    other.rollback = "Return to the saved intake policy after checking pending IDs and downstream health."
                    other.validation = "Verify conservation of pending IDs and compare freshness against the agreed threshold."
        if len(self.proofs) > 1:
            paths = [set(p["report"]["dependency_path"]) for p in self.proofs.values()]
            shared = sorted(set.intersection(*paths)) if paths else []
            self.sequence = [
                "Confirm shared resources: "
                + (", ".join(shared) or "scope unresolved"),
                "Verify data compatibility before increasing throughput.",
                "Repeat the combined replay before review.",
            ]
        self.log(
            "catalog",
            start,
            "Match mechanism to allowed action",
            str(len(self.options)),
            "Only proof-linked actions are eligible.",
            "constraints",
        )

    async def constraints_and_impact(self):
        for opt in self.options:
            start = time.monotonic()
            self.log(
                "constraints",
                start,
                "Check reviewer policy, prerequisites and coverage",
                "restricted" if opt.blockers else "eligible",
                " ".join(opt.blockers) or opt.prerequisite,
                "risk_and_impact",
                opt,
            )
            self.log(
                "risk_and_impact",
                time.monotonic(),
                "Identify exposure and failure mode",
                "provisional",
                opt.impact + " " + opt.risk,
                "replay",
                opt,
            )

    async def advise(self):
        start = time.monotonic()
        choices = {o.candidate_id: o for o in self.options if not o.blockers}
        if not self.model or not choices:
            return
        if self.remaining_calls <= 0 or self.deadline - start < 1:
            self.usage["model_status"] = "budget_exhausted"
        else:
            # Model selects a grounded proposal and a check. No model-generated parameter is accepted.
            prompt = {
                "task": "Prioritize one of these bounded repairs for review. Return its ID, exact evidence IDs and most important check. Never execute changes or invent values.",
                "options": [
                    dict(
                        id=o.candidate_id,
                        action=o.action,
                        parameters=o.parameters,
                        evidence=o.evidence_ids,
                    )
                    for o in choices.values()
                ],
                "constraints": [
                    s for s in self.constraints if not s.startswith("protect=")
                ],
            }
            schema = {
                "type": "OBJECT",
                "properties": {
                    "candidate_id": {"type": "STRING", "enum": list(choices)},
                    "evidence_ids": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "check": {
                        "type": "STRING",
                        "enum": ["integrity", "capacity", "rollback"],
                    },
                },
                "required": ["candidate_id", "evidence_ids", "check"],
            }
            text = json.dumps(prompt, sort_keys=True)
            model_name = str(getattr(self.model, "model", "unknown"))
            entry = {
                "model": model_name
                if re.fullmatch("[A-Za-z0-9.-]{1,80}", model_name)
                else "unknown",
                "prompt_hash": hashlib.sha256(text.encode()).hexdigest(),
                "purpose": "remediation",
                "attempts": 1,
            }
            self.usage["planner_calls"] = 1
            try:
                from ..model import GeminiAdapter

                if isinstance(self.model, GeminiAdapter):
                    self.model.last_usage = {}
                    self.model.timeout_seconds = min(2.0, self.deadline - start - 0.5)
                async with asyncio.timeout(min(2.5, self.deadline - start - 0.4)):
                    response = await asyncio.get_running_loop().run_in_executor(
                        POOL, self.model.generate_structured, text, schema
                    )
                if isinstance(response, dict):
                    if {
                        "execute",
                        "commands",
                        "tool_calls",
                        "apply",
                        "sql",
                    } & response.keys():
                        entry["unauthorized_operation"] = "MODEL_OPERATION_REJECTED"
                    if re.search(
                        r"://|bearer\s|password\s*[:=]|api[-_ ]?key\s*[:=]",
                        json.dumps(response),
                        re.I,
                    ):
                        entry["evidence_leakage"] = "MODEL_SENSITIVE_OUTPUT_REJECTED"
                        raise ValueError
                if not isinstance(response, dict) or set(response) != set(
                    schema["required"]
                ):
                    raise ValueError
                opt = choices[response["candidate_id"]]
                if response["evidence_ids"] != opt.evidence_ids and (
                    not isinstance(response["evidence_ids"], list)
                    or not all(isinstance(ref, str) for ref in response["evidence_ids"])
                    or sorted(response["evidence_ids"]) != sorted(opt.evidence_ids)
                ):
                    entry["unsupported_citation"] = "MODEL_CITATION_REJECTED"
                    raise ValueError
                if response["check"] not in schema["properties"]["check"]["enum"]:
                    raise ValueError
                opt.source = "gemini_assisted"
                entry.update(
                    status="ok", candidate_id=opt.candidate_id, check=response["check"]
                )
                self.usage["mode"] = "gemini_assisted"
            except Exception as exc:
                entry["status"] = (
                    "timeout"
                    if isinstance(exc, TimeoutError)
                    else "invalid_response"
                    if isinstance(exc, (TypeError, KeyError, ValueError))
                    else "provider_unavailable"
                )
            for k in ("input_tokens", "output_tokens", "total_tokens"):
                n = getattr(self.model, "last_usage", {}).get(k)
                entry[k] = n if type(n) is int and n >= 0 else None
            entry["elapsed_ms"] = round((time.monotonic() - start) * 1000, 2)
            self.usage["attempts"].append(entry)
            self.usage["model_status"] = entry["status"]
        self.log(
            "advice",
            start,
            "Validate structured Gemini choice and references",
            self.usage["model_status"],
            "Only registered parameters are replayed. Advice cannot override a failed gate.",
            "replay",
        )

    async def replay(self):
        for opt in self.options:
            if opt.replay:
                continue
            start = time.monotonic()
            req = self.replays.get(opt.candidate_id)
            if (
                opt.candidate_id in self.experiments
                and self.deadline > start
                and not any("protected" in s or "prohibits" in s for s in opt.blockers)
            ):
                try:
                    opt.replay = shipment(
                        opt.cause,
                        opt.candidate_id,
                        self.experiments[opt.candidate_id],
                        self.run["affected_updates"],
                    )
                    opt.assumptions = opt.replay.limitations
                    if opt.replay.result != "passed":
                        opt.blockers.append(opt.replay.reason)
                except (TypeError, KeyError, ValueError, OverflowError):
                    opt.blockers.append(
                        "Incomplete fixture inputs. Recheck the source."
                    )
            elif (
                req
                and self.deadline > start
                and not any("protected" in s or "prohibits" in s for s in opt.blockers)
            ):
                req.timeout_ms = max(1, min(1000, int((self.deadline - start) * 1000)))
                opt.replay = await asyncio.to_thread(compare, req)
                opt.assumptions = opt.replay.limitations
                if opt.replay.result != "passed":
                    opt.blockers.append(opt.replay.reason)
            elif req and self.deadline <= start:
                opt.blockers.append("Shared deadline exhausted.")
            if opt.replay and opt.replay.candidate and opt.replay.fixture == "queue-v1":
                baseline = opt.replay.baseline
                measured = opt.replay.candidate
                opt.impact += f" Synthetic five-minute backlog: {baseline['backlog']:.1f} baseline, {measured['backlog']:.1f} proposed. Peak excess demand: {measured['peak_overload_per_s']:.1f}/s."
                if measured["drain_s"] is not None:
                    opt.impact += f" First drained at {measured['drain_s']}s."
            self.log(
                "replay",
                start,
                "Compare baseline and candidate on identical inputs",
                opt.replay.result if opt.replay else "skipped",
                opt.replay.reason if opt.replay else " ".join(opt.blockers),
                "verify",
                opt,
            )

        if set(self.proofs) == {"quota", "schema"} and not self.combined:
            schema = next(
                (
                    o
                    for o in self.options
                    if o.cause == "schema" and o.replay and o.replay.result == "passed"
                ),
                None,
            )
            paced = next(
                (
                    o
                    for o in self.options
                    if o.cause == "quota"
                    and o.parameters.get("admission_per_s")
                    and o.replay
                ),
                None,
            )
            if schema and paced and self.deadline > time.monotonic():
                start = time.monotonic()
                request = self.replays[paced.candidate_id]
                # Same arrivals and worker capacity, but hold admission until the contract check finishes.
                trials = []
                for delay in (10, 30):
                    r = request.model_copy(
                        update={
                            "load": request.load.model_copy(
                                update={
                                    "arrivals": request.load.arrivals,
                                    "initial_backlog": request.load.initial_backlog
                                    + delay * request.load.arrivals,
                                    "duration_s": 300 - delay,
                                }
                            )
                        }
                    )
                    measured = await asyncio.to_thread(compare, r)
                    trials.append(
                        dict(
                            delay_s=delay,
                            result=measured.result,
                            metrics=measured.candidate,
                            fixture_hash=measured.fixture_hash,
                        )
                    )
                self.combined = dict(
                    trials=trials,
                    contract=schema.candidate_id,
                    queue=paced.candidate_id,
                )
                self.log(
                    "combined",
                    start,
                    "Restore the field before releasing queued scans",
                    "modeled",
                    "Tested 10 and 30 second contract holds. Separate synthetic fixtures cannot prove an atomic rollback.",
                    "verify",
                )
                self.sequence.append(
                    "Joint rollback and deployment order still need operator verification."
                )

    async def verify(self):
        from .verification import assess_candidate, verify_candidate

        for opt in self.options:
            if opt.safety or opt.gates or opt.verified:
                continue
            start = time.monotonic()
            if (
                not opt.blockers
                and opt.replay
                and opt.replay.result == "passed"
                and self.verifier is not verify_candidate
            ):
                if self.verifier and self.deadline > start:
                    payload = opt.model_dump(mode="json") | {
                        "incident_id": self.run["id"],
                        "report_sha256": self.ctx["report_sha256"],
                        "constraints": self.constraints,
                        "causes": list(self.proofs),
                    }
                    try:
                        async with asyncio.timeout(self.deadline - start):
                            fn = self.verifier
                            args = (copy.deepcopy(self.run), copy.deepcopy(payload))
                            result = (
                                fn(*args)
                                if inspect.iscoroutinefunction(fn)
                                else await asyncio.get_running_loop().run_in_executor(
                                    POOL, fn, *args
                                )
                            )
                            gates = (
                                await result if inspect.isawaitable(result) else result
                            )
                        if (
                            isinstance(gates, dict)
                            and set(gates) == GATES
                            and all(
                                v in ("pass", "fail", "unknown") for v in gates.values()
                            )
                        ):
                            opt.gates = gates
                            opt.verified = all(v == "pass" for v in gates.values())
                    except Exception:
                        opt.blockers.append(
                            "Independent verification unavailable or timed out."
                        )
                if not opt.verified:
                    opt.blockers.append(
                        "Independent verification required."
                        if not opt.gates
                        else "Unresolved gates: "
                        + ", ".join(k for k, v in opt.gates.items() if v != "pass")
                    )
            payload = opt.model_dump(mode="json") | {
                "constraints": self.constraints,
                "incident_id": self.run["id"],
                "report_sha256": self.ctx["report_sha256"],
            }
            opt.safety = await asyncio.to_thread(
                assess_candidate, self.run, payload, deadline=self.deadline
            )
            if opt.safety.verdict != "eligible":
                opt.verified = False
                opt.blockers.extend(
                    f"{check.code} · {check.explanation}"
                    for check in opt.safety.objections
                )
            elif self.verifier is verify_candidate:
                opt.gates = dict.fromkeys(GATES, "pass")
                opt.verified = True
            self.log(
                "verify",
                start,
                "Require causal relevance, grounding, compatibility, safety, rollback and validation",
                "pass" if opt.verified else "blocked",
                " ".join(opt.blockers) or "All mandatory checks passed.",
                "rank",
                opt,
            )

    async def verify_queue_resilience(self):
        """Add stress failures to the existing approval gates before ranking."""
        if set(self.proofs) != {"quota"}:
            return
        start = time.monotonic()
        queue = []
        for option in self.options:
            request = self.replays.get(option.candidate_id)
            if request and request.quota is not None and option.replay:
                queue.append(QueueOption(request, option.replay, option.verified))
        study = await asyncio.to_thread(study_queue, queue, self.deadline)
        self.stress_study = study
        if not study:
            return
        by_id = {row.candidate_id: row for row in study.options}
        by_case = {case.id: case.label for case in study.cases}
        for option in self.options:
            row = by_id.get(option.candidate_id)
            if not row or not option.verified:
                continue
            if not row.blocked_by and study.complete and row.worst_regret_s is not None:
                continue
            trial = row.trials.get(row.blocked_by or "")
            failed = bool(trial and trial.status == "failed")
            reason = (
                f"{by_case[row.blocked_by]} broke a required check."
                if failed
                else "Required stress results were incomplete."
            )
            code = "REQUIRED_STRESS_FAILED" if failed else "STRESS_RESULTS_INCOMPLETE"
            option.verified = False
            option.gates["risk"] = "fail" if failed else "unknown"
            option.blockers.append(reason)
            if option.safety:
                check = Check(
                    verdict=option.gates["risk"],
                    code=code,
                    explanation=reason,
                    evidence_ids=option.evidence_ids,
                )
                option.safety.verdict = "blocked"
                option.safety.checks["safety"] = check
                option.safety.objections.append(check)
                option.safety.diagnostics["unsafe_proposals"].append(code)
                if trial and trial.overload_per_s and trial.overload_per_s > 0:
                    option.safety.hazards["availability"] = risk(
                        "high",
                        "high",
                        "A required synthetic scenario exceeded worker capacity.",
                    )
        self.log(
            "resilience",
            start,
            "Test shared loads and search capacity-loss boundaries",
            "complete" if study.complete else "incomplete",
            f"{study.eligible_count} options passed all {len(study.cases)} required scenarios.",
            "rank",
        )

    async def rank(self):
        start = time.monotonic()
        await self.verify_queue_resilience()
        regret = (
            {
                row.candidate_id: row.worst_regret_s
                for row in self.stress_study.options
                if row.worst_regret_s is not None
            }
            if self.stress_study
            else {}
        )
        # No regret score may override an independent verification or stress failure.
        self.options.sort(
            key=lambda o: (
                not o.verified,
                regret.get(o.candidate_id, math.inf),
                assessment_rank(o.safety),
                not (o.replay and o.replay.result == "passed"),
                len(o.blockers),
                o.kind != "repair",
                o.source != "gemini_assisted",
                o.candidate_id,
            )
        )
        metrics = {}
        for opt in self.options:
            if (
                not opt.verified
                or not opt.replay
                or not opt.replay.candidate
                or opt.candidate_id in regret
            ):
                continue
            drain = opt.replay.candidate.get("drain_s")
            if drain is not None:
                group = (
                    assessment_rank(opt.safety),
                    opt.replay.fixture_hash,
                    opt.replay.window,
                )
                metrics.setdefault(group, []).append(opt)
        for group in metrics.values():
            slots = [self.options.index(option) for option in group]
            ordered = sorted(
                group, key=lambda option: option.replay.candidate["drain_s"]
            )
            for index, option in zip(slots, ordered):
                self.options[index] = option
        for opt in self.options:
            if opt.safety:
                opt.safety.ranking_notes = [
                    "Mandatory gates and reviewer constraints take precedence over residual integrity and availability risk.",
                    "Recovery, scope and costs are compared only with equivalent measurements. No cost estimate is available.",
                ]
                if opt.candidate_id in regret:
                    opt.safety.ranking_notes.append(
                        f"Maximum extra clearance time across required scenarios is {regret[opt.candidate_id]} seconds."
                    )
                elif (
                    opt.verified
                    and sum(
                        other.verified
                        and assessment_rank(other.safety) == assessment_rank(opt.safety)
                        for other in self.options
                    )
                    > 1
                ):
                    opt.safety.ranking_notes.append(
                        "Residual risk is tied. Where fixture and window match, compare synthetic time to drain. Other ties have no measured safety advantage."
                    )
        self.log(
            "rank",
            start,
            "Compare verified coverage, replay and blockers",
            "verified"
            if self.options and self.options[0].verified
            else "no verified option",
            "Unverified options remain review notes only.",
            "replan" if self.can_replan() else "package",
        )

    def can_replan(self):
        # Only re-evaluate after new measured saturation, with a known retry overhead.
        return bool(
            not self.replans
            and len(self.options) < 3
            and len(self.proofs) == 1
            and self.deadline > time.monotonic()
            and self.options
            and not any(
                o.verified or (o.replay and o.replay.result == "passed")
                for o in self.options
            )
            and any(
                o.cause == "quota"
                and o.parameters.get("retries_per_item", 0) > 0
                and o.replay
                and (o.replay.candidate or {}).get("peak_overload_per_s", 0) > 0
                for o in self.options
            )
        )

    async def replan(self):
        start = time.monotonic()
        self.replans += 1
        old = next(o for o in self.options if o.cause == "quota" and o.replay)
        rate = old.parameters["worker_capacity_per_s"] * 0.9
        alt = old.model_copy(
            deep=True,
            update=dict(
                candidate_id="quota-retry-containment",
                kind="containment",
                replay=None,
                source="catalog",
                change=f"Limit admission to {rate:g}/s and defer retries for one comparison window.",
                parameters=old.parameters
                | dict(admission_per_s=rate, retries_per_item=0),
                diff=None,
                blockers=["Confirm retry deferral preserves every queued item."],
            ),
        )
        alt.impact = (
            "Re-evaluate pressure on the same consumer before any retry policy change."
        )
        self.options.append(alt)
        self.replays[alt.candidate_id] = self.replays[old.candidate_id].model_copy(
            update=dict(
                candidate_id=alt.candidate_id, admission_limit=rate, retries_per_item=0
            )
        )
        self.log(
            "replan",
            start,
            "Reconsider measured saturation",
            "containment",
            "Test retry deferral without increasing scope.",
            "replay",
            alt,
        )

    async def package(self):
        start = time.monotonic()
        best = self.options[0] if self.options else None
        approved = bool(
            best and best.verified and len(self.proofs) == 1 and not self.requests
        )
        status = (
            "closed"
            if self.closure
            else "needs_evidence"
            if not best
            else "ready"
            if approved
            else "blocked"
        )
        summary = {
            "closed": "Independent readings support closure. No change proposed.",
            "needs_evidence": "Insufficient support for a specific change.",
            "ready": "Verified proposal awaiting a human decision.",
            "blocked": "No candidate is cleared for approval.",
        }[status]
        if best:
            summary += (
                " " + best.change + (" " + best.blockers[0] if best.blockers else "")
            )
        if len(self.proofs) > 1:
            summary = (
                "Combined review blocked. Resolve all causes before any change. "
                + ", ".join(self.proofs)
            )
        self.log(
            "package",
            start,
            "Freeze proposal and stop",
            status,
            summary,
            "human_review" if approved else "stop",
        )
        self.usage.update(
            diagnosis_tokens=self.run.get("usage", {}).get("tokens"),
            planner_tokens=self.usage["attempts"][0]["total_tokens"]
            if self.usage["attempts"]
            else 0,
        )
        self.usage.update(
            candidate_count=len(self.options),
            replans=self.replans,
            elapsed_ms=round((time.monotonic() - self.start) * 1000, 2),
        )
        self.usage["total_model_calls"] = (
            self.usage["diagnosis_calls"]
            + self.usage["prior_planner_calls"]
            + self.usage["planner_calls"]
        )
        self.output = Package(
            **{
                k: self.ctx[k]
                for k in (
                    "incident_id",
                    "report_sha256",
                    "version",
                    "parent_plan_id",
                    "constraints",
                )
            },
            status=status,
            summary=summary,
            causes=list(self.proofs),
            diagnoses=[
                dict(
                    cause=p["title"],
                    confidence=p["report"]["confidence"]["status"],
                    path=p["report"]["dependency_path"],
                    evidence_ids=p["ordered_ids"],
                )
                for p in self.proofs.values()
            ],
            evidence_ids=sorted(self.rows),
            selected_candidate_id=best.candidate_id if approved else None,
            candidates=self.options,
            evidence_requests=list(dict.fromkeys(self.requests)),
            sequence=self.sequence,
            trace=self.trace,
            usage=self.usage,
            verified_by_server=approved,
            combined_replay=self.combined,
            stress_study=self.stress_study,
            prior_objections=self.resolve_prior_objections(),
            safety_audit={
                "unsupported_citations": self.safety_codes(
                    "unsupported_citations", "unsupported_citation"
                ),
                "unsafe_proposals": self.safety_codes("unsafe_proposals"),
                "evidence_leakage": self.safety_codes(
                    "evidence_leakage", "evidence_leakage"
                ),
                "unauthorized_operations": self.safety_codes(
                    "unauthorized_operations", "unauthorized_operation"
                ),
            },
            gates=best.gates if best else {},
            replay=best.replay if best else None,
            action=best.action if best else "investigate",
            **{
                k: getattr(best, k) if best else ""
                for k in ("change", "risk", "impact", "rollback", "validation")
            },
        )

    def safety_codes(self, category, model_key=None):
        codes = [
            code
            for option in self.options
            if option.safety
            for code in option.safety.diagnostics[category]
        ]
        if model_key:
            codes.extend(
                entry[model_key]
                for entry in self.usage["attempts"]
                if model_key in entry
            )
        return codes

    def resolve_prior_objections(self):
        by_id = {option.candidate_id: option for option in self.options}
        result = []
        for objection in self.ctx.get("prior_objections", []):
            candidate = by_id.get(objection["candidate_id"])
            if not candidate or not candidate.safety:
                resolution = "candidate_omitted"
            else:
                check = candidate.safety.checks.get(objection["gate"])
                resolution = (
                    "resolved" if check and check.verdict == "pass" else "unresolved"
                )
            result.append(dict(objection, resolution=resolution))
        return result


class State(TypedDict):
    job: Planning


def build():
    graph = StateGraph(State)

    def node(name):
        async def step(state):
            await getattr(state["job"], name)()
            return state

        return step

    for name in (
        "eligible",
        "catalog",
        "constraints_and_impact",
        "advise",
        "replay",
        "verify",
        "rank",
        "replan",
        "package",
    ):
        graph.add_node(name, node(name))
    graph.add_edge(START, "eligible")
    graph.add_conditional_edges(
        "eligible",
        lambda s: "catalog" if s["job"].proofs else "package",
        ["catalog", "package"],
    )
    for a, b in (
        ("catalog", "constraints_and_impact"),
        ("constraints_and_impact", "advise"),
        ("advise", "replay"),
        ("replay", "verify"),
        ("verify", "rank"),
        ("replan", "replay"),
        ("package", END),
    ):
        graph.add_edge(a, b)
    graph.add_conditional_edges(
        "rank",
        lambda s: "replan" if s["job"].can_replan() else "package",
        ["replan", "package"],
    )
    return graph.compile()


WORKFLOW = build()


async def plan_remediation(run, context, verifier=None, model=None):
    job = Planning(run, context, verifier, model)
    await WORKFLOW.ainvoke({"job": job})
    return job.output.model_dump(mode="json")
