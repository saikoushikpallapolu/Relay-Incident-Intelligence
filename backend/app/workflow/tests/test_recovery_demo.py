"""Cross-check the dashboard contract and the authorization boundary."""

import pytest
from fastapi.testclient import TestClient
from backend.app.workflow import server
from backend.app.workflow.remediation.planning import live_visits


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB", tmp_path / "state.db")
    with TestClient(server.app) as c:
        yield c


def proposal(client, scenario):
    r = client.post("/api/simulate", json={"scenario": scenario}).json()
    url = r["planning"]["status_url"]
    return r, url, client.get(url).json()["package"]


@pytest.mark.parametrize("decision", ["reject", "reopen"])
def test_feedback_invalidates_plan(client, decision):
    r, url, p = proposal(client, "quota")
    assert p["verified_by_server"]
    body = dict(
        action="approve",
        version=1,
        expected_sha256=r["planning"]["package_sha256"],
        idempotency_key="operator-01",
    )
    assert (
        client.post(
            "/api/runs/" + r["id"] + "/review", json={"decision": decision}
        ).status_code
        == 200
    )
    assert client.get(url).json()["approval_hold"]
    assert client.post(url + "/decisions", json=body).status_code == 409
    assert client.get(url + "/export/json").json()["decisions"] == []


def test_same_workload(client):
    visits = []
    token = live_visits.set(visits)
    try:
        _, _, p = proposal(client, "quota")
    finally:
        live_visits.reset(token)
    assert [v["node"] for v in visits] == [v["node"] for v in p["trace"]]
    c = p["candidates"][0]
    v = c["parameters"]
    req = dict(
        fixture="queue-v1",
        candidate_id="what-if",
        quota=v["quota_per_s"],
        load=dict(
            arrivals=v["arrivals_per_s"],
            quota=v["current_per_s"],
            worker_capacity=v["worker_capacity_per_s"],
            initial_backlog=v["pending_records"],
            retries_per_item=v["retries_per_item"],
        ),
    )
    for rate in [0, v["admission_per_s"], v["quota_per_s"]]:
        test = client.post("/api/replay", json=req | {"admission_limit": rate}).json()
        assert test["fixture_hash"] == c["replay"]["fixture_hash"]
        assert test["candidate"]["series"][-1] == [300, test["candidate"]["backlog"]]
        assert (test["result"] == "passed") == (rate == v["admission_per_s"])


@pytest.mark.parametrize(
    "case",
    "schema quality pipeline code burst sql infra outage auth cloud compound".split(),
)
def test_registered_fixtures(client, case):
    _, _, p = proposal(client, case)
    assert any(
        c["replay"] and c["replay"]["fixture"].startswith("shipment-")
        for c in p["candidates"]
    )
    assert p["verified_by_server"] == (case in ("schema", "quality", "pipeline"))
    if p["verified_by_server"]:
        assert p["candidates"][0]["safety"]["challenge"]["result"] == "passed"
    if case == "compound":
        a, b = p["combined_replay"]["trials"]
        assert a["metrics"]["series"][0][1] < b["metrics"]["series"][0][1]
