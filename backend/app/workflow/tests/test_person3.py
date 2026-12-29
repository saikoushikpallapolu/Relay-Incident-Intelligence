"""Acceptance checks for the independent remediation policy."""

import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from backend.app.workflow import investigate
from backend.app.workflow.remediation.routes import plan_offline
from backend.app.workflow.remediation.safety import approval_current, exposure
from backend.app.workflow.remediation.verification import assess_candidate
from backend.app.workflow.scenarios import simulate


def report(case="quota", withhold=False):
    bundle = simulate(case, withhold=withhold)
    return asyncio.run(investigate(bundle.alert, bundle))


def parameters(run, package, candidate):
    return candidate | {"incident_id": run["id"], "constraints": package["constraints"]}


def test_hard_failure_loses_and_replay_inputs_are_checked():
    run = report()
    package = plan_offline(run)[0]["package"]
    assert package["selected_candidate_id"] == "quota-paced"
    candidates = {candidate["candidate_id"]: candidate for candidate in package["candidates"]}
    ready, unsafe = candidates["quota-paced"], candidates["quota-restore"]
    assert ready["safety"]["verdict"] == "eligible"
    assert ready["safety"]["challenge"]["result"] == "passed"
    assert unsafe["safety"]["hazards"]["availability"]["band"] == "high"
    assert unsafe["safety"]["verdict"] == "blocked"
    checks = unsafe["safety"]["checks"]
    assert checks["safety"]["code"] == "INSUFFICIENT_WORKER_HEADROOM"
    assert checks["validation"]["code"] == "SKIPPED_AFTER_REPLAY_FAILURE"
    assert checks["validation"]["verdict"] == "unknown"
    original = parameters(run, package, deepcopy(ready))
    for key, value in (("input_hash", "wrong"), ("window", "one hour"), ("seed", 1)):
        modified = original | {"replay": original["replay"] | {key: value}}
        assert assess_candidate(run, modified).checks["validation"].verdict != "pass"


def test_capacity_required_for_safe_change():
    run = report()
    package = plan_offline(run)[0]["package"]
    original = parameters(run, package, package["candidates"][0])
    for row in run["evidence"]:
        row["redacted_value"].pop("worker_capacity_per_s", None)
    assessment = assess_candidate(run, original)
    assert assessment.verdict == "blocked"
    assert assessment.checks["compatibility"].verdict == "unknown"


def test_downstream_shared_cycle_and_unverified_edge():
    refs = {
        "E01": {
            "component": "orders",
            "redacted_value": {"affected_updates": 8},
            "event_time": "2026-01-01T00:00:00Z",
        },
    }

    def link(source, target, status="confirmed"):
        return {
            "source": source,
            "target": target,
            "status": status,
            "source_evidence_ids": ["E01"],
        }

    graph = {
        "graph": {
            "edges": [
                link("writer", "api"),
                link("writer", "batch"),
                link("api", "tracking"),
                link("batch", "tracking"),
                link("tracking", "writer"),
                link("tracking", "notify", "assumed"),
            ]
        }
    }
    impact = exposure(graph, "writer", refs)
    assert impact.observed_nodes == ["orders"]
    assert [node.node_id for node in impact.potential] == ["api", "batch", "tracking"]
    assert impact.potential[-1].path == ["writer", "api", "tracking"]
    assert impact.potential[-1].evidence_ids == ["E01"]
    assert impact.leads[0]["target"] == "notify"
    assert {measurement["unit"] for measurement in impact.measurements} == {"updates"}


def test_protected_dependency_revokes_eligibility_and_expiry_blocks_approval():
    run = report()
    package = plan_offline(run)[0]["package"]
    candidate = package["candidates"][0]
    target = candidate["safety"]["impact"]["potential"][0]["node_id"]
    proposal = parameters(run, package, candidate) | {
        "constraints": ["protect=" + target]
    }
    blocked = assess_candidate(run, proposal)
    assert blocked.checks["compatibility"].code == "PROTECTED_DEPENDENCY"
    assert blocked.verdict == "blocked"
    created = datetime.now(UTC)
    assert approval_current(package, created.isoformat(), created)
    assert not approval_current(
        package, created.isoformat(), created + timedelta(hours=1)
    )
    assert not approval_current(
        package | {"constraints": ["fixed_quota"]}, created.isoformat(), created
    )
    stale = assess_candidate(
        run, parameters(run, package, candidate), now=created + timedelta(hours=1)
    )
    assert stale.checks["grounding"].code == "EVIDENCE_EXPIRED"


def test_false_alarm_closes_without_candidate():
    result = plan_offline(report("healthy"))[0]
    assert result["status"] == "closed"
    assert not result["package"]["candidates"]
    assert not result["package"]["verified_by_server"]


def test_approval_and_revision_keep_safety_versions(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app.workflow import server
    from backend.app.workflow.remediation import safety

    monkeypatch.setattr(server, "DB", tmp_path / "review.db")
    client = TestClient(server.app)
    first = server.save(report())["planning"]
    uri = first["status_url"]
    decision = {
        "action": "approve",
        "version": first["version"],
        "expected_sha256": first["package_sha256"],
        "idempotency_key": "review-current",
    }

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(hours=1)

    with monkeypatch.context() as delayed:
        delayed.setattr(safety, "datetime", Future)
        result = client.post(uri + "/decisions", json=decision)
        assert result.status_code == 409
        assert "expired" in result.json()["detail"]
        assert not client.get(uri).json()["decisions"]

    revision = decision | {
        "action": "request_further_investigation",
        "idempotency_key": "review-revise",
        "constraints": ["fixed_quota"],
    }
    assert client.post(uri + "/decisions", json=revision).status_code == 201
    route = "/api/runs/" + first["incident_id"] + "/plans"
    new = client.post(route, json={"parent_plan_id": first["plan_id"]}).json()
    package = client.get(new["status_url"]).json()["package"]
    assert new["version"] == 2
    assert package["prior_objections"]
    assert all(
        item["version"] == 1 and item["resolution"]
        for item in package["prior_objections"]
    )
    assert client.get(uri).json()["package"]["verified_by_server"]
    assert not package["verified_by_server"]


def test_model_boundary_audits_without_retaining_rejected_content():
    import json

    class UnsafeOpinion:
        def generate_structured(self, prompt, schema):
            return {"execute": "password=demo-test-marker"}

    package, markdown, events = plan_offline(report(), model=UnsafeOpinion())
    audit = package["package"]["safety_audit"]
    assert audit["unauthorized_operations"] == ["MODEL_OPERATION_REJECTED"]
    assert audit["evidence_leakage"] == ["MODEL_SENSITIVE_OUTPUT_REJECTED"]
    assert {"evidence_leakage", "unauthorized_operations"} <= {
        item["event_type"] for item in events
    }
    assert "demo-test-marker" not in markdown + json.dumps([package, events])


def test_registered_schema_replay_stress_is_a_distinct_fixture(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app.workflow import server

    monkeypatch.setattr(server, "DB", tmp_path / "schema.db")
    client = TestClient(server.app)
    planning = client.post("/api/analytics", json={}).json()["planning"]
    package = client.get(planning["status_url"]).json()["package"]
    active = next(item for item in package["candidates"] if item["verified"])
    challenge = active["safety"]["challenge"]
    assert challenge["fixture"] == "sales-high-load-v1"
    assert challenge["fixture_hash"] != active["replay"]["fixture_hash"]
    assert challenge["candidate"]["rows"] == 625
    assert challenge["invariants"]["integrity"]
