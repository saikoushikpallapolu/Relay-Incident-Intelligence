"""Independent checks for the two bounded, replayable action families."""

import math
from .planning import GATES, PROOF, scoped_evidence
from ..replay import compare


def verify_candidate(run, proposal):
    verdict = dict.fromkeys(GATES, "unknown")
    cause = proposal.get("cause")
    proofs = [p for p in run.get("proofs", []) if p["report"].get("root_cause")]
    if (
        len(proofs) != 1
        or proofs[0]["key"] != cause
        or cause not in ("quota", "schema")
    ):
        return verdict
    proof = proofs[0]
    evidence = scoped_evidence(run)
    refs = proof["ordered_ids"]
    if (
        not refs
        or refs != proposal.get("evidence_ids")
        or not set(refs) <= evidence.keys()
        or proposal.get("incident_id") != run["id"]
        or proposal.get("blockers")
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
    regenerated = compare(req).model_dump()

    def stable(metrics):
        return {k: v for k, v in metrics.items() if k != "output_at_utc"}

    if (
        regenerated["result"] != "passed"
        or regenerated["fixture_hash"] != replay["fixture_hash"]
        or regenerated["invariants"] != replay["invariants"]
        or any(
            stable(regenerated[k]) != stable(replay[k])
            for k in ("baseline", "candidate")
        )
    ):
        verdict["replay"] = "fail"
        return verdict
    verdict.update(replay="pass", risk="pass", rollback="pass")
    return verdict
