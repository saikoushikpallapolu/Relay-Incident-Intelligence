"""Reconstruct scoped replay inputs and test a second load before review."""

import math
import time
from datetime import UTC, datetime

from ..replay import compare
from ..replay.shipment import shipment
from .catalog import CATALOG
from .planning import GATES, PROOF, scoped_evidence
from .safety import Assessment, Check, evidence_deadline, exposure, risk


def _verify_replay(run, proposal, challenge_result, deadline=math.inf):
    verdict = dict.fromkeys(GATES, "unknown")
    cause = proposal.get("cause")
    proofs = [p for p in run.get("proofs", []) if p["report"].get("root_cause")]
    if len(proofs) != 1 or proofs[0]["key"] != cause or cause not in CATALOG:
        return verdict
    proof = proofs[0]
    evidence = scoped_evidence(run)
    refs = proof["ordered_ids"]
    if (
        not refs
        or refs != proposal.get("evidence_ids")
        or not set(refs) <= evidence.keys()
        or proposal.get("incident_id") != run["id"]
        or (
            proposal.get("blockers")
            and not (proposal.get("replay") or {})
            .get("fixture", "")
            .startswith("shipment-")
        )
        or any(proof["report"]["proof_gates"].get(k) != "PASS" for k in PROOF)
    ):
        return verdict
    component = proposal["component"]
    path = proof["report"]["dependency_path"]
    edges = {
        (e["source"], e["target"])
        for e in run["graph"]["edges"]
        if e.get("status") == "confirmed"
    }
    if (
        len(path) < 2
        or path[0] != component
        or path[-1] != run["alert"]["component"]
        or not set(zip(path, path[1:])) <= edges
    ):
        return verdict
    verdict["impact"] = "pass"
    constraints = proposal["constraints"]
    if any(
        c in ("protect=" + component, "no_downtime") or c.startswith("max_cost=")
        for c in constraints
    ):
        return verdict
    if not all(
        proposal.get(k) for k in ("rollback", "validation", "risk", "prerequisite")
    ):
        return verdict
    replay = proposal["replay"]
    if (
        replay["result"] != "passed"
        or replay["candidate_id"] != proposal["candidate_id"]
    ):
        return verdict
    facts = {evidence[i]["provenance"]["tool_name"]: evidence[i] for i in refs}
    if replay.get("fixture", "").startswith("shipment-"):
        if (
            run.get("source") not in ("Simulation", "Live simulation")
            or cause == "quota"
            or deadline <= time.monotonic()
        ):
            return verdict
        rule = CATALOG[cause]
        row = next(
            (r for r in facts.values() if rule.field in r["redacted_value"]), None
        )
        if (
            not row
            or row["component"] != component
            or proposal["action"] != rule.action
            or proposal["candidate_id"] != cause
            or set(constraints).intersection(rule.incompatible)
        ):
            return verdict
        values = row["redacted_value"]
        if proposal["parameters"] != {
            k: v for k, v in values.items() if type(v) in (int, float)
        }:
            return verdict
        if any(
            proposal[k] != getattr(rule, k)
            for k in ("validation", "risk", "rollback", "prerequisite")
        ):
            return verdict
        if (
            cause in ("schema", "pipeline", "quality")
            and proposal["change"] != rule.change
        ):
            return verdict
        rebuilt = shipment(cause, cause, values, run["affected_updates"]).model_dump(
            mode="json"
        )
        if rebuilt != replay or rebuilt["result"] != "passed":
            verdict["replay"] = "fail"
            return verdict
        challenge_result.update(
            shipment(cause, cause, values, run["affected_updates"], True).model_dump(
                mode="json"
            )
        )
        verdict["replay"] = "pass"
        verdict["risk"] = "pass" if challenge_result["result"] == "passed" else "fail"
        if cause in ("schema", "pipeline", "quality"):
            verdict.update(evidence="pass", rollback="pass")
        return verdict
    if cause not in ("quota", "schema"):
        return verdict
    if cause == "quota":
        if "fixed_quota" in constraints or proposal["action"] != "pace_queue":
            return verdict
        row = facts.get("get_quota_history", {})
        if (
            row.get("component") != component
            or facts.get("get_recent_errors", {})
            .get("redacted_value", {})
            .get("throttled", 0)
            <= 0
        ):
            return verdict
        q = row["redacted_value"]
        period = q["rate_period_s"]
        if period not in (1, 60):
            return verdict
        current = q["current_quota"] / period
        cap = q["worker_capacity_per_s"]
        arrivals = q["arrivals_per_s"]
        retries = q["retries_per_item"]
        params = proposal["parameters"]
        target = params["quota_per_s"]
        pace = params.get("admission_per_s")
        limits = [
            int(c.split("=")[1])
            for c in constraints
            if c.startswith("max_quota_per_s=")
        ]
        if (
            not current < target <= min([q["previous_quota"] / period, *limits])
            or params["current_per_s"] != current
        ):
            return verdict
        sustainable = min(
            target / (1 + retries), pace if pace is not None else math.inf
        )
        if (
            sustainable >= cap
            or sustainable <= arrivals
            or q["pending_records"] > 300 * (sustainable - arrivals)
        ):
            return verdict
        if replay["baseline"]["backlog"] <= replay["candidate"]["backlog"]:
            return verdict
        req = dict(
            fixture="queue-v1",
            candidate_id=proposal["candidate_id"],
            quota=target,
            admission_limit=pace,
            load=dict(
                arrivals=arrivals,
                quota=current,
                worker_capacity=cap,
                initial_backlog=q["pending_records"],
                retries_per_item=retries,
            ),
        )
    else:
        row = facts.get("get_schema_diff", {})
        baseline = run.get("baseline", {})
        if (
            "no_schema_change" in constraints
            or proposal["action"] != "restore_contract"
            or row.get("component") != component
            or row.get("redacted_value", {}).get("removed_required_fields", 0) != 1
            or run["manifest"]["connector"] != "AnalyticsReader"
            or baseline.get("revision") != 1
            or replay["candidate"]["total_cents"] != baseline.get("total_cents")
            or replay["candidate"]["rows"] != baseline.get("rows")
        ):
            return verdict
        req = dict(
            fixture="sales-v1",
            candidate_id=proposal["candidate_id"],
            transform="restore_contract",
        )
    verdict["evidence"] = "pass"

    def bounded(request):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        timeout = (
            min(1000, max(1, int(remaining * 1000)))
            if math.isfinite(remaining)
            else 1000
        )
        return compare(dict(request, timeout_ms=timeout))

    regenerated = bounded(req).model_dump()

    def stable(metrics):
        return {k: v for k, v in metrics.items() if k != "output_at_utc"}

    if (
        regenerated["result"] != "passed"
        or any(
            regenerated[field] != replay.get(field)
            for field in ("fixture", "fixture_hash", "input_hash", "seed", "window")
        )
        or regenerated["invariants"] != replay["invariants"]
        or any(
            stable(regenerated[k]) != stable(replay[k])
            for k in ("baseline", "candidate")
        )
    ):
        verdict["replay"] = "fail"
        return verdict
    if cause == "quota":
        # Test a brief loss of one unit/s of worker capacity over the same replay window.
        stress = dict(
            req,
            load=dict(
                req["load"], worker_capacity=[max(0, cap - 1)] * 60 + [cap] * 240
            ),
        )
    else:
        stress = dict(req, fixture="sales-high-load-v1")
    challenge = bounded(stress).model_dump(mode="json")
    challenge_result.update(challenge)
    verdict.update(
        replay="pass",
        risk="pass"
        if challenge["result"] == "passed"
        else "fail"
        if challenge["result"] == "failed"
        else "unknown",
        rollback="pass",
    )
    return verdict


def verify_candidate(run, proposal):
    """Compatibility adapter for existing verifier clients."""
    return _verify_replay(run, proposal, {})


def assess_candidate(run, proposal, *, now=None, deadline=math.inf):
    valid_until = evidence_deadline(run)
    fresh = bool(valid_until and (now or datetime.now(UTC)) < valid_until)
    evidence = scoped_evidence(run)
    refs = proposal.get("evidence_ids", [])
    impact = exposure(run, proposal.get("component"), evidence)
    challenge = {}
    checks = {}

    def check(name, verdict, code, reason):
        checks[name] = Check(
            verdict=verdict,
            code=code,
            explanation=reason,
            evidence_ids=[ref for ref in refs if ref in evidence],
        )

    supported = [
        proof
        for proof in run.get("proofs", [])
        if proof["key"] == proposal.get("cause")
        and proof["report"].get("root_cause")
        and all(proof["report"]["proof_gates"].get(gate) == "PASS" for gate in PROOF)
    ]
    paths = {tuple(item.path) for item in impact.potential}
    # A verified diagnostic path can differ from the shortest traversal path.
    edges = {
        (edge["source"], edge["target"])
        for edge in impact.edge_provenance
        if edge["verified"]
    }

    def causal(proof):
        path = tuple(proof["report"]["dependency_path"])
        return (
            len(path) > 1
            and path[0] == proposal["component"]
            and (path in paths or all(pair in edges for pair in zip(path, path[1:])))
        )

    relevant = run.get("triage") != "false_alarm" and any(map(causal, supported))
    check(
        "causal_relevance",
        "pass" if relevant else "unknown",
        "CAUSAL_PATH_VERIFIED" if relevant else "CAUSAL_PATH_UNVERIFIED",
        "Check the candidate component against the supported diagnosis and verified dependency edges.",
    )
    grounded = (
        bool(refs)
        and len(set(refs)) == len(refs)
        and all(ref in evidence for ref in refs)
    )
    legacy = dict.fromkeys(GATES, "unknown")
    replay = proposal.get("replay") or {}
    if relevant and grounded and replay.get("result") == "passed":
        try:
            legacy = _verify_replay(run, proposal, challenge, deadline)
        except (KeyError, TypeError, ValueError, OverflowError, TimeoutError):
            pass
    elif replay.get("result") == "failed":
        legacy["risk"] = "fail"
    if supported:
        grounded = grounded and any(proof["ordered_ids"] == refs for proof in supported)
    change = proposal.get("diff")
    if change:
        from .planning import Option, proposed_diff

        artifact = run.get("verified_artifact")
        fields = {key: proposal[key] for key in Option.model_fields if key in proposal}
        try:
            expected = proposed_diff(artifact, Option.model_validate(fields))
            grounded = (
                grounded and expected is not None and expected.model_dump() == change
            )
        except (KeyError, TypeError, ValueError):
            grounded = False
    grounding = ("unknown" if not fresh else legacy["evidence"]) if grounded else "fail"
    check(
        "grounding",
        grounding,
        "VALUES_SCOPED"
        if grounding == "pass"
        else "EVIDENCE_EXPIRED"
        if grounded and not fresh
        else "GROUNDING_UNVERIFIED"
        if grounded
        else "UNSUPPORTED_CITATION_OR_DIFF",
        "Validate cited IDs, incident scope, observed values, units, and any proposed source revision.",
    )
    constraints = proposal.get("constraints", [])
    protected = {
        item.removeprefix("protect=")
        for item in constraints
        if item.startswith("protect=")
    }
    affected = {proposal.get("component"), *(item.node_id for item in impact.potential)}
    conflict = bool(protected & affected)
    compatibility = "fail" if conflict else legacy["evidence"]
    check(
        "compatibility",
        compatibility,
        "PROTECTED_DEPENDENCY"
        if conflict
        else "COMPATIBILITY_VERIFIED"
        if compatibility == "pass"
        else "CAPACITY_OR_CONTRACT_UNVERIFIED",
        "Check the observed capacity or schema contract and protected downstream dependencies.",
    )
    safety = legacy["risk"]
    headroom = (replay.get("candidate") or {}).get("min_headroom_per_s")
    headroom_failed = replay.get("invariants", {}).get("headroom") is False
    safety_code = (
        "SAFETY_VERIFIED"
        if safety == "pass"
        else "INVARIANT_OR_STRESS_FAILED"
        if safety == "fail"
        else "SAFETY_UNRESOLVED"
    )
    safety_explanation = "Compare integrity and availability invariants against the baseline and alternate load."
    if headroom_failed and type(headroom) in (int, float) and safety == "fail":
        safety_code = "INSUFFICIENT_WORKER_HEADROOM"
        safety_explanation = (
            f"The replay exceeded worker capacity by {-headroom:.2f} records/sec."
            if headroom < 0
            else "The replay left no spare worker capacity."
        )
    check(
        "safety",
        safety,
        safety_code,
        safety_explanation,
    )
    rollback = {}
    if legacy["rollback"] == "pass":
        params = proposal.get("parameters", {})
        prior = (
            {"quota_per_s": params["current_per_s"]}
            if proposal["cause"] == "quota"
            else {"fixture": replay["fixture"], "observed": params}
            if replay["fixture"].startswith("shipment-")
            else {
                key: run["baseline"].get(key)
                for key in ("revision", "rows", "total_cents")
            }
        )
        rollback = {
            "reference_state": prior,
            "procedure": proposal["rollback"],
            "trigger": "An invariant fails or an approved constraint is exceeded.",
            "verification": "Recheck original limits or contract, queue health, and preserved records before resuming.",
        }
    check(
        "reversibility",
        legacy["rollback"],
        "ROLLBACK_SPECIFIED" if rollback else "ROLLBACK_UNVERIFIED",
        "Require a known restore point, trigger, restoration procedure and verification checks.",
    )
    validation = {
        "window": replay.get("window"),
        "constraints": constraints,
        "criteria": replay.get("invariants", {}),
        "fixture": replay.get("fixture"),
        "stop_conditions": [
            "Integrity failure",
            "Sustained overload",
            "Unmet rollback prerequisite",
        ],
        "limitations": replay.get("limitations", []),
    }
    check(
        "validation",
        legacy["replay"],
        "REPLAY_REPRODUCED" if legacy["replay"] == "pass" else "REPLAY_UNVERIFIED",
        "Verify input and fixture hashes, baseline reproduction, identical windows and explicit success criteria.",
    )
    if replay.get("result") == "failed":
        # Fail fast on a decisive invariant. Dependent checks remain unknown.
        for name in ("grounding", "compatibility", "reversibility", "validation"):
            if (
                checks[name].verdict == "unknown"
                and checks[name].code != "EVIDENCE_EXPIRED"
            ):
                check(
                    name,
                    "unknown",
                    "SKIPPED_AFTER_REPLAY_FAILURE",
                    "Independent verification stopped because the candidate replay failed.",
                )
    # The current catalog has no policy allowing conditional approval without replay.
    objections = [result for result in checks.values() if result.verdict != "pass"]
    eligibility = "blocked" if objections or proposal.get("blockers") else "eligible"
    candidate = replay.get("candidate") or {}
    invariants = replay.get("invariants") or {}
    integrity_failure = bool(candidate.get("duplicates")) or any(
        invariants.get(key) is False
        for key in ("integrity", "totals", "conservation", "contract")
    )
    overload = (candidate.get("peak_overload_per_s") or 0) > 0 or (
        (challenge.get("candidate") or {}).get("peak_overload_per_s", 0) > 0
    )
    hazards = {
        "integrity": risk(
            "high",
            "high" if integrity_failure else "low" if safety == "pass" else "unknown",
            "Lost records, duplicate IDs, changed types or incorrect totals.",
        ),
        "availability": risk(
            "high",
            "high" if overload else "low" if safety == "pass" else "unknown",
            "Minimum worker headroom, backlog drain and downstream saturation.",
        ),
        "security": risk(
            "high",
            "low" if compatibility == "pass" else "unknown",
            "Registered actions do not grant access or execute changes. Review credentials separately.",
        ),
        "scope": risk(
            "medium",
            "high" if conflict else "low" if relevant else "unknown",
            "Verified reachability and protected downstream components.",
        ),
        "reversibility": risk(
            "high",
            "low" if rollback else "unknown",
            "Disruption if the captured state cannot be restored.",
        ),
    }
    return Assessment(
        verdict=eligibility,
        checks=checks,
        impact=impact,
        hazards=hazards,
        valid_until=valid_until,
        rollback=rollback,
        validation=validation,
        challenge=challenge or None,
        objections=objections,
        diagnostics={
            "unsupported_citations": [] if grounded else [checks["grounding"].code],
            "unsafe_proposals": [
                result.code
                for result in objections
                if result.code
                in (
                    "PROTECTED_DEPENDENCY",
                    "INVARIANT_OR_STRESS_FAILED",
                    "INSUFFICIENT_WORKER_HEADROOM",
                )
            ],
            "evidence_leakage": [],
            "unauthorized_operations": [],
        },
    )
