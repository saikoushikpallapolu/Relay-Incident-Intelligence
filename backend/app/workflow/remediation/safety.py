"""Independent remediation assessment and reviewer-facing evidence."""

from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field

Verdict = Literal["pass", "fail", "unknown", "not_applicable"]
Band = Literal["low", "medium", "high", "unknown"]
REVIEW_WINDOW = timedelta(minutes=30)
POLICY_VERSION = "level2-safety-v1"


class Check(BaseModel):
    verdict: Verdict
    code: str
    explanation: str
    evidence_ids: list[str]


class Hazard(BaseModel):
    severity: Band
    likelihood: Band
    band: Band
    explanation: str


class Exposure(BaseModel):
    node_id: str
    path: list[str]
    evidence_ids: list[str]


class Impact(BaseModel):
    observed_nodes: list[str]
    potential: list[Exposure]
    leads: list[dict]
    measurements: list[dict]
    edge_provenance: list[dict]
    unavailable: list[str]


class Assessment(BaseModel):
    policy: str = POLICY_VERSION
    verdict: Literal["eligible", "blocked", "conditional_review"]
    checks: dict[str, Check]
    impact: Impact
    hazards: dict[str, Hazard]
    challenge: dict | None = None
    rollback: dict = Field(default_factory=dict)
    validation: dict = Field(default_factory=dict)
    diagnostics: dict[str, list[str]]
    objections: list[Check]
    ranking_notes: list[str] = Field(default_factory=list)
    valid_until: datetime | None = None


def risk(severity, likelihood, explanation):
    matrix = {
        "low": ("low", "low", "medium"),
        "medium": ("low", "medium", "high"),
        "high": ("medium", "high", "high"),
    }
    band = (
        matrix[severity][("low", "medium", "high").index(likelihood)]
        if severity != "unknown" and likelihood != "unknown"
        else "unknown"
    )
    return Hazard(
        severity=severity, likelihood=likelihood, band=band, explanation=explanation
    )


def exposure(run, component, evidence):
    links = {}
    leads = []
    provenance = []
    for edge in run.get("graph", {}).get("edges", []):
        source, target = edge["source"], edge["target"]
        refs = edge.get("source_evidence_ids", [])
        verified = (
            edge.get("status") == "confirmed"
            and bool(refs)
            and all(ref in evidence for ref in refs)
        )
        entry = {
            "source": source,
            "target": target,
            "verified": verified,
            "status": edge.get("status", "unknown"),
            "evidence_ids": refs,
            "event_times": [
                evidence[ref].get("event_time") for ref in refs if ref in evidence
            ],
        }
        provenance.append(entry)
        if verified:
            links.setdefault(source, []).append((target, refs))
        else:
            leads.append(entry)
    pending = deque([(component, [component], [])])
    seen = {component}
    potential = []
    while pending:
        node, path, refs = pending.popleft()
        for target, ids in sorted(links.get(node, [])):
            if target in seen:
                continue
            seen.add(target)
            route = [*path, target]
            sources = list(dict.fromkeys([*refs, *ids]))
            potential.append(Exposure(node_id=target, path=route, evidence_ids=sources))
            pending.append((target, route, sources))
    metrics = {
        "affected_updates": "updates",
        "lag_min": "minutes",
        "throttled": "attempts",
        "pending_records": "records",
        "rows": "rows",
        "worker_capacity_per_s": "records/s",
        "arrivals_per_s": "records/s",
    }
    measured = []
    affected = set()
    for ref, row in evidence.items():
        facts = row.get("redacted_value", {})
        for key, unit in metrics.items():
            value = facts.get(key)
            if type(value) not in (int, float) or value < 0:
                continue
            measured.append(
                {
                    "metric": key,
                    "value": value,
                    "unit": unit,
                    "node_id": row.get("component"),
                    "evidence_id": ref,
                    "event_time": row.get("event_time"),
                }
            )
            if (
                key in {"affected_updates", "lag_min", "throttled", "pending_records"}
                and value
            ):
                if row.get("component"):
                    affected.add(row["component"])
    return Impact(
        observed_nodes=sorted(affected),
        potential=potential,
        leads=leads,
        measurements=measured,
        edge_provenance=provenance,
        unavailable=[
            "Unique affected shipments and customers",
            "Financial impact and SLA cost",
            "Observed ETA and notification impact unless independently measured",
        ],
    )


def evidence_deadline(run):
    observed = run.get("alert", {}).get("observed_at")
    try:
        instant = (
            datetime.fromisoformat(observed) if isinstance(observed, str) else observed
        )
        return instant + REVIEW_WINDOW if instant and instant.tzinfo else None
    except ValueError:
        return None


def approval_current(package, created_at, now=None):
    """Recompute the freshness and constraint binding for a frozen ready package."""
    if package.get("schema_version") != 2 or "candidates" not in package:
        return True  # The legacy provider path retains its existing approval contract.
    candidate = next(
        (
            item
            for item in package["candidates"]
            if item["candidate_id"] == package.get("selected_candidate_id")
        ),
        None,
    )
    assessment = (candidate or {}).get("safety")
    if not assessment or assessment.get("verdict") != "eligible":
        return False
    try:
        created = datetime.fromisoformat(created_at)
        current = now or datetime.now(UTC)
        return (
            assessment["policy"] == POLICY_VERSION
            and assessment["validation"]["constraints"] == package["constraints"]
            and created <= current < datetime.fromisoformat(assessment["valid_until"])
        )
    except (KeyError, ValueError, TypeError):
        return False


def assessment_rank(assessment):
    bands = {"low": 0, "medium": 1, "high": 2, "unknown": 3}
    if assessment is None:
        return (3, 3)
    return tuple(
        bands[assessment.hazards[key].band] for key in ("integrity", "availability")
    )
