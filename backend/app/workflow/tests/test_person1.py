import asyncio

import pytest
from fastapi.testclient import TestClient

from backend.app.workflow import server
from backend.app.workflow.gateway import permitted
from backend.app.workflow.ingestion import normalize_incident
from backend.app.workflow.replay import compare, simulate_queue


def sample():
    scope = dict(
        component="warehouse/eu-west/orders",
        tenant="privateTenant",
        run="jobs:daily",
        revision="v2",
    )
    mapping = dict(
        **scope,
        window_minutes=90,
        sources={
            "get_metrics": "sql",
            "get_api_responses": "http",
            "get_recent_changes": "repo",
        },
    )
    base = dict(
        **scope,
        timestamp="2026-01-01T10:00:00+01:00",
        captured_at="2026-01-01T09:00:01Z",
    )
    return dict(
        version=2,
        mapping=mapping,
        observed_at="2026-01-01T10:00:00Z",
        records=[
            dict(
                **base,
                tool="get_metrics",
                source_id="sql",
                data=dict(lag_ms=900000, token="secret-value"),
            ),
            dict(
                **base,
                tool="get_api_responses",
                source_id="http",
                data={"http.status_code": "503"},
            ),
            dict(
                **base,
                tool="get_recent_changes",
                source_id="repo",
                availability="denied",
            ),
        ],
    )


def test_scoped_snapshot(tmp_path, monkeypatch):
    payload = sample()
    payload["records"].append(payload["records"][0] | {"tenant": "other"})
    b = asyncio.run(normalize_incident(payload, payload["mapping"]))
    assert b.observations["get_metrics"].data == {"lag_min": 15}
    assert b.observations["get_api_responses"].data["samples"] == [{"status_code": 503}]
    assert b.inventory["get_recent_changes"]["state"] == "denied"
    assert b.inventory["get_metrics"]["delay_ms"] == 1000
    monkeypatch.setattr(server, "DB", tmp_path / "run.db")
    c = TestClient(server.app)
    r = c.post("/api/ingest", json=payload)
    assert (
        r.status_code == 200
        and "privateTenant" not in r.text
        and "secret-value" not in r.text
    )
    assert (
        r.json()["audit"]
        and r.json()["capabilities"]["get_metrics"]["fields"]["lag_ms"] == "lag_min"
    )
    assert c.post("/api/runs/" + r.json()["id"] + "/plans", json={}).status_code == 202
    sales = c.post("/api/analytics", json={}).json()
    assert sales["baseline"]["rows"] == 500 and sales["status"] == "Supported"
    assert sales["capabilities"]["get_recent_changes"]["state"] == "missing"


@pytest.mark.parametrize(
    "change",
    [
        {"timestamp": "2026-01-01T09:00:00"},
        {"data": {"lag": 5}},
        {"data": {"lag_min": 1, "lag_s": 300}},
        {"freshness": "stale"},
        {"coverage": "partial"},
    ],
)
def test_incomplete(change):
    p = sample()
    p["records"][0].update(change)
    b = asyncio.run(normalize_incident(p, p["mapping"]))
    assert "get_metrics" not in b.observations
    assert b.inventory["get_metrics"]["state"] == "incomplete"


def test_replays():
    load = dict(arrivals=24, quota=9, worker_capacity=32, initial_backlog=900)
    request = dict(fixture="queue-v1", load=load, quota=48, candidate_id="A")
    assert compare(request).result == "failed"
    result = compare(request | {"admission_limit": 30})
    assert result.baseline["backlog"] == 5400 and result.candidate["drain_s"] == 150
    assert result.result == "passed"
    assert simulate_queue(**load, retries_per_item=2, duration_s=1).total_completed == 3
    with pytest.raises(ValueError):
        simulate_queue(**load, duration_s=3601)
    sales = dict(fixture="sales-v1", candidate_id="B")
    assert compare(sales | {"transform": "drop_rows"}).result == "failed"
    assert compare(sales | {"transform": "restore_contract"}).result == "passed"
    assert compare(sales | {"fixture": "other"}).result == "unsupported"
    c = TestClient(server.app)
    assert c.post("/api/replay", json=request).status_code == 200
    assert c.post("/api/replay", json=request | {"sql": "SELECT 1"}).status_code == 422


def test_gateway():
    p = "/api/plans/PLAN-ABCD12345678"
    assert permitted(p + "/export/md", "GET") and permitted(p + "/events/1", "GET")
    assert permitted(p + "/decisions", "POST")
    assert permitted("/api/runs/INC-F123456789/plans", "POST")
    assert permitted("/api/runs/01234567890123456789/plans", "GET")
    assert not permitted(p + "/apply", "POST") and not permitted(p, "DELETE")


def test_release_scope_and_real_failed_batch(tmp_path):
    from backend.app.workflow.analytics import start_batch

    async def collect():
        for has_release in (True, False):
            reader = start_batch(tmp_path / f"batch-{has_release}.db", has_release)
            for tool, key in (
                ("get_schema_diff", "removed_required_fields"),
                ("get_recent_errors", "missing_fields"),
            ):
                assert (await reader.read(tool, reader.alert)).data[key] == 1
            if has_release:
                assert (await reader.read("get_recent_changes", reader.alert)).data[
                    "version_after"
                ] == 2
            else:
                with pytest.raises(LookupError):
                    await reader.read("get_recent_changes", reader.alert)

    asyncio.run(collect())


def test_timeout_retains_partial_metrics(monkeypatch):
    import importlib

    module = importlib.import_module("backend.app.workflow.replay.compare")
    original = module.schema_metrics

    def first_only(transform, deadline):
        if transform == "restore_contract":
            raise TimeoutError()
        return original(transform, deadline)

    monkeypatch.setattr(module, "schema_metrics", first_only)
    res = compare(
        dict(fixture="sales-v1", candidate_id="A", transform="restore_contract")
    )
    assert res.result == "timeout" and res.baseline["error"] and res.candidate is None
