"""Check the planner with real LangGraph diagnoses and offline provider boundaries."""

import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.workflow import server, investigate
from backend.app.workflow.live import Line
from backend.app.workflow.scenarios import simulate
from backend.app.workflow.remediation.catalog import CATALOG
from backend.app.workflow.remediation.planning import Package, proposed_diff
from backend.app.workflow.remediation.routes import plan_offline, get_verifier


def report(case="quota", hide=False):
    bundle = simulate(case, withhold=hide)
    return asyncio.run(investigate(bundle.alert, bundle))


def verified(run, body):
    assert body["replay"]["result"] == "passed"
    return dict.fromkeys(("impact", "risk", "rollback", "evidence", "replay"), "pass")


def test_all_mechanisms_and_closure():
    seen = set()
    for case in (
        "quota",
        "burst",
        "outage",
        "pipeline",
        "schema",
        "sql",
        "cloud",
        "auth",
        "infra",
        "quality",
        "code",
    ):
        run = report(case)
        package = plan_offline(run, verifier=None)[0]["package"]
        Package.model_validate(package)
        assert package["status"] == "blocked"
        assert package["selected_candidate_id"] is None
        for c in package["candidates"]:
            seen.add(c["cause"])
            assert set(c["evidence_ids"]) <= set(package["evidence_ids"])
            assert all(
                c[k]
                for k in (
                    "risk",
                    "prerequisite",
                    "validation",
                    "rollback",
                    "impact",
                    "change",
                )
            )
    assert seen == set(CATALOG)
    assert plan_offline(report("healthy"))[0]["status"] == "closed"
    for r in [report("unknown"), report("quota", True), report("late")]:
        body = plan_offline(r)[0]["package"]
        assert body["status"] == "needs_evidence" and not body["candidates"]
    both = plan_offline(report("compound"), verifier=verified)[0]["package"]
    assert len(both["causes"]) == 2 and both["sequence"]
    assert all(c["remaining_causes"] and not c["verified"] for c in both["candidates"])


def test_scope_and_replay():
    r = report()
    q = next(e for e in r["evidence"] if "current_quota" in e["redacted_value"])
    q["redacted_value"].update(
        previous_quota=48,
        current_quota=9,
        arrivals_per_s=24,
        rate_period_s=1,
        worker_capacity_per_s=32,
        pending_records=900,
    )
    r["alert"]["alert_id"] = "new-identifier"
    result, md, events = plan_offline(r, verifier=verified)
    p = result["package"]
    assert result["status"] == "ready" and p["selected_candidate_id"] == "quota-paced"
    assert p["replay"]["baseline"]["backlog"] == 5400
    assert p["replay"]["candidate"]["drain_s"] == 150
    unpaced = next(c for c in p["candidates"] if c["candidate_id"] == "quota-restore")
    assert unpaced["replay"]["candidate"]["peak_overload_per_s"] == 16
    assert unpaced["replay"]["fixture_hash"] == p["replay"]["fixture_hash"]
    assert result["package_sha256"] in md and "quota-paced" in md
    encoded = json.dumps(p, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert hashlib.sha256(encoded.encode()).hexdigest() == result["package_sha256"]
    assert "Seconds to clear · 150.00" in md
    assert "Peak excess scans/s · 16.00" in md
    assert "matching JSON download" in md
    assert [v["detail"] for v in events if v["event_type"] == "planning_visit"] == p[
        "trace"
    ]
    q["provenance"]["incident_id"] = "INC-other"
    assert plan_offline(r, verifier=verified)[0]["status"] == "needs_evidence"


def test_live_reader_and_revision(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB", tmp_path / "demo.db")
    line = Line()
    try:
        line.inject("quota", "MEM", False, None)
        for _ in range(6):
            line.tick()
        b = line.snapshot()
        run = asyncio.run(investigate(b.alert, b))
        p = server.save(run)["planning"]
        client = TestClient(server.app)
        package = client.get(p["status_url"]).json()
        assert (
            package["package"]["candidates"][0]["parameters"]["admission_per_s"] == 30
        )
        endpoint = f"/api/runs/{run['id']}/plans"
        assert client.post(endpoint, json={}).json() == p
        decision = dict(
            version=1,
            action="request_further_investigation",
            expected_sha256=p["package_sha256"],
            idempotency_key="fixed-1234",
        )
        url = p["status_url"] + "/decisions"
        assert (
            client.post(
                url, json=decision | {"constraints": ["disable_verification"]}
            ).status_code
            == 422
        )
        revised = client.post(
            url, json=decision | {"constraints": ["fixed_quota"]}
        ).json()
        payload = {"parent_plan_id": p["plan_id"]}
        v2 = client.post(endpoint, json=payload).json()
        assert v2["version"] == 2 and v2["plan_id"] == revised["revision_job_id"]
        assert client.post(endpoint, json=payload).json() == v2
        data = client.get(v2["status_url"] + "/export/json").json()
        assert all(
            "quota_per_s" not in c["parameters"] for c in data["package"]["candidates"]
        )
        assert (
            data["status"] == "blocked"
            and "fixed_quota" in data["package"]["constraints"]
        )
        assert v2["package_sha256"] in client.get(v2["status_url"] + "/export/md").text
        assert client.get(p["status_url"]).json()["package"] == package["package"]
    finally:
        line.db.close()


def test_sales_and_authorization(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB", tmp_path / "demo.db")
    c = TestClient(server.app)
    monkeypatch.setitem(server.app.dependency_overrides, get_verifier, lambda: None)
    p = c.post("/api/analytics", json={}).json()["planning"]
    assert p["status"] == "blocked"
    monkeypatch.setitem(server.app.dependency_overrides, get_verifier, lambda: verified)
    r = c.post("/api/analytics", json={}).json()
    p = r["planning"]
    assert p["status"] == "ready"
    assert c.get(p["status_url"]).json()["package"]["replay"]["fixture"] == "sales-v1"
    assert (
        c.post(
            p["status_url"] + "/decisions",
            json=dict(
                version=1,
                action="approve",
                expected_sha256=p["package_sha256"],
                idempotency_key="review-sales",
            ),
        ).status_code
        == 201
    )


@pytest.mark.parametrize("mode", ["ok", "invented", "timeout", "failure"])
def test_model_boundary(mode):
    class Model:
        last_usage = {"total_tokens": 23}

        def generate_structured(self, prompt, schema):
            assert "PRIVATE-MARKER" not in prompt
            if mode == "timeout":
                raise TimeoutError()
            if mode == "failure":
                raise ConnectionError()
            chosen = json.loads(prompt)["options"][-1]
            return {
                "candidate_id": chosen["id"],
                "evidence_ids": chosen["evidence"] if mode == "ok" else ["E99"],
                "check": "capacity",
            }

    run = report()
    run["comment"] = "PRIVATE-MARKER"
    p = plan_offline(run, model=Model(), verifier=None)[0]["package"]
    assert p["usage"]["planner_calls"] == 1
    assert (p["usage"]["mode"] == "gemini_assisted") == (mode == "ok")
    assert p["status"] == "blocked" and "PRIVATE-MARKER" not in json.dumps(p)
    run["usage"]["model_calls"] = 4
    assert plan_offline(run, model=Model())[0]["package"]["usage"]["planner_calls"] == 0


def test_source_backed_preview():
    option = Package.model_validate(plan_offline(report())[0]["package"]).candidates[0]
    before = json.dumps({"quota_per_s": option.parameters["current_per_s"]})
    artifact = dict(
        path="service/quota.json",
        content=before,
        sha256=hashlib.sha256(before.encode()).hexdigest(),
        component=option.component,
        evidence_id=option.evidence_ids[0],
        revision="a" * 40,
        deployed_revision="a" * 40,
    )
    assert proposed_diff(artifact, option).reverse == before
    assert proposed_diff(artifact | {"revision": "b" * 40}, option) is None
    assert proposed_diff(artifact | {"content": "unverified"}, option) is None


def test_schema_current():
    path = Path(__file__).parents[4] / "docs" / "level2-package.schema.json"
    assert json.loads(path.read_text()) == Package.model_json_schema()


def test_bounded_replan():
    r = report()
    q = next(e for e in r["evidence"] if "current_quota" in e["redacted_value"])
    q["redacted_value"].update(
        previous_quota=90,
        current_quota=9,
        arrivals_per_s=24,
        rate_period_s=1,
        worker_capacity_per_s=32,
        pending_records=9000,
        retries_per_item=1,
    )
    p = plan_offline(r)[0]["package"]
    assert p["usage"]["replans"] == 1 and len(p["candidates"]) == 3
    assert p["status"] == "blocked"


def test_report_survives_planning_failure(tmp_path, monkeypatch):
    from backend.app.workflow.remediation import routes

    monkeypatch.setattr(server, "DB", tmp_path / "history.db")

    def unavailable(*args):
        raise RuntimeError("PRIVATE-MARKER")

    monkeypatch.setattr(routes, "automatic_plan", unavailable)
    c = TestClient(server.app)
    r = c.post("/api/simulate", json={}).json()
    assert r["planning"]["status"] == "unavailable" and r["status"] == "Supported"
    assert c.get("/api/runs/" + r["id"]).json()["proofs"] == r["proofs"]
    assert "PRIVATE-MARKER" not in json.dumps(r)


def test_default_checks_rebuild_from_evidence():
    run = report()
    pkg = plan_offline(run)[0]["package"]
    assert pkg["status"] == "ready" and pkg["diagnoses"][0]["evidence_ids"]
    opt = pkg["candidates"][0] | dict(incident_id=run["id"], constraints=[])
    verify = get_verifier()
    assert all(x == "pass" for x in verify(run, opt).values())
    assert "unknown" in verify(run, opt | dict(constraints=["fixed_quota"])).values()
    opt["replay"]["candidate"]["backlog"] = 700
    assert verify(run, opt)["replay"] == "fail"
    run["graph"]["edges"] = []
    assert "unknown" in verify(run, opt).values()


def test_default_verifier_rejects_unsupported_changes():
    for case in (
        "schema",
        "compound",
        "cloud",
        "code",
        "quality",
        "outage",
        "infra",
        "pipeline",
        "sql",
        "auth",
        "burst",
    ):
        assert plan_offline(report(case))[0]["status"] == "blocked"
