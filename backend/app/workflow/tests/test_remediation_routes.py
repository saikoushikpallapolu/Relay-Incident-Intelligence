"""Tests for lean remediation HTTP routes, exports, and route safety scan."""

import json
import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.workflow import server
from backend.app.workflow.remediation.routes import get_db_path, get_planner, router


def _make_client(tmp_path: Path, planner=None) -> tuple[TestClient, Path]:
    db_path = tmp_path / "runs.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, payload TEXT)"
        )
        conn.execute(
            "INSERT INTO history VALUES (?, ?)",
            (
                "INC-AAA111",
                json.dumps(
                    {
                        "id": "INC-AAA111",
                        "status": "Supported",
                        "proofs": [
                            {
                                "key": "schema",
                                "ordered_ids": ["E01"],
                                "report": {"root_cause": "contract"},
                            }
                        ],
                        "evidence": [{"id": "E01"}],
                    }
                ),
            ),
        )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db_path] = lambda: db_path
    if planner is not None:
        app.dependency_overrides[get_planner] = lambda: planner
    return TestClient(app), db_path


def test_no_execute_apply_merge_or_deploy_routes_exist():
    forbidden = ("execute", "apply", "merge", "deploy")
    app = FastAPI()
    app.include_router(router)
    all_paths = [
        getattr(r, "path", "").lower()
        for r in list(app.routes) + list(server.app.routes)
    ]
    assert all(word not in path for path in all_paths for word in forbidden), all_paths


def test_sample_responses_fixture_has_all_five_states():
    fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "remediation"
            / "sample_responses.json"
        ).read_text()
    )
    assert set(fixture) == {
        "ready",
        "blocked",
        "pending",
        "timeout",
        "version_conflict",
    }
    assert fixture["version_conflict"]["status_code"] == 409
    assert fixture["timeout"]["status_code"] == 503


def proposal(run, ctx):
    return dict(
        summary="Restore <script> contract",
        status="ready",
        evidence_ids=["E01"],
        change="Restore original field",
        action="restore_contract",
        impact="One aggregate",
        validation="Compare totals",
        rollback="Revert migration",
        risk="Consumer drift",
        replay=dict(candidate_id="A", fixture="sales-v1", transform="restore_contract"),
    )


def checks(run, body):
    assert body["replay"]["result"] == "passed"
    return dict.fromkeys(("impact", "risk", "rollback", "evidence", "replay"), "pass")


def decision(p, action="approve", **kwargs):
    return (
        dict(
            action=action,
            version=p["version"],
            expected_sha256=p["package_sha256"],
            idempotency_key="review-" + p["plan_id"],
        )
        | kwargs
    )


RUN = "/api/runs/INC-AAA111/plans"


def test_full_lifecycle_create_list_read_events_decide_export(tmp_path):
    from backend.app.workflow.remediation.routes import get_verifier

    c, path = _make_client(tmp_path, proposal)
    c.app.dependency_overrides[get_verifier] = lambda: checks
    v1 = c.post(RUN, json={}).json()
    assert v1["status"] == "ready" and c.post(RUN, json={}).json() == v1
    url = v1["status_url"]
    revision = decision(
        v1, "request_further_investigation", constraints=["fixed_quota"]
    )
    r = c.post(url + "/decisions", json=revision)
    assert r.status_code == 201
    assert c.post(url + "/decisions", json=revision).json() == r.json()
    assert c.post(url + "/decisions", json=decision(v1)).status_code == 409
    v2 = c.post(RUN, json={"parent_plan_id": v1["plan_id"]}).json()
    assert v2["version"] == 2 and v2["plan_id"] == r.json()["revision_job_id"]
    assert len(c.get(RUN).json()["versions"]) == 2
    assert (
        c.post(
            url + "/decisions", json=decision(v1, idempotency_key="other-key")
        ).status_code
        == 409
    )
    url = v2["status_url"]
    for change in ({"version": 1}, {"expected_sha256": "0" * 64}):
        assert (
            c.post(url + "/decisions", json=decision(v2, **change)).status_code == 409
        )
    approved = c.post(url + "/decisions", json=decision(v2, comment="password=hidden"))
    assert approved.status_code == 201 and approved.json()["review_state"] == "approved"
    assert "hidden" not in approved.text
    assert (
        c.post(
            url + "/decisions", json=decision(v2, "reject", idempotency_key="different")
        ).status_code
        == 409
    )
    assert c.get(url + "/export/json").json() == c.get(url).json()
    md = c.get(url + "/export/md")
    assert (
        "text/markdown" in md.headers["content-type"]
        and "attachment" in md.headers["content-disposition"]
    )
    assert "<script>" not in md.text and "&lt;script&gt;" in md.text
    assert v2["package_sha256"] in md.text
    rows = c.get(url + "/events").json()["events"]
    assert [x["event_type"] for x in rows] == [
        "revision_queued",
        "planning_started",
        "replay_completed",
        "package_created",
        "decision_recorded",
    ]
    assert c.get(url + "/events/3").json()["events"] == rows[3:]
    other, _ = _make_client_at_other_owner(tmp_path)
    assert other.get(url).status_code == 404
    for suffix in ("/events", "/export/md", "/export/json"):
        assert other.get(url + suffix).status_code == 404


def _make_client_at_other_owner(tmp_path):
    second = tmp_path / "other"
    second.mkdir()
    return _make_client(second)


def test_client_cannot_create_or_approve_unverified_plan(tmp_path):
    c, _ = _make_client(tmp_path)
    assert c.post("/api/runs/INC-NOPE/plans", json={}).status_code == 404
    for payload in (
        {"package": {}},
        {"report_sha256": "test"},
        {"status": "ready"},
        {"version": 1},
    ):
        assert c.post(RUN, json=payload).status_code == 422
    plan = c.post(RUN, json={}).json()
    assert plan["status"] == "needs_evidence"
    assert (
        c.post(plan["status_url"] + "/decisions", json=decision(plan)).status_code
        == 409
    )
    for bad in ("execute", "apply", "merge", "deploy", "request_changes"):
        assert (
            c.post(
                plan["status_url"] + "/decisions", json=decision(plan, bad)
            ).status_code
            == 422
        )


def test_missing_verifier_and_mutated_report(tmp_path):
    c, path = _make_client(tmp_path, proposal)
    p = c.post(RUN, json={}).json()
    assert p["status"] == "blocked"
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE history SET payload=?",
            (json.dumps({"id": "INC-AAA111", "status": "changed"}),),
        )
    assert (
        c.post(p["status_url"] + "/decisions", json=decision(p, "reject")).status_code
        == 409
    )


def test_job_recovery_and_timeout(tmp_path):
    def timeout(*args):
        raise TimeoutError()

    c, path = _make_client(tmp_path, timeout)
    failure = c.post(RUN, json={})
    assert failure.status_code == 503
    pid = failure.json()["job_id"]
    assert c.get("/api/plans/" + pid).json()["status"] == "timeout"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE plan_jobs SET state='running:2000-01-01T00:00:00+00:00'")
    assert c.get("/api/plans/" + pid).json()["status"] == "interrupted"
    c.app.dependency_overrides[get_planner] = lambda: proposal
    assert c.post(RUN, json={}).json()["plan_id"] == pid
    assert "interrupted" in c.get("/api/plans/" + pid + "/events").text


def test_eviction_removes_review_rows(tmp_path):
    from backend.app.workflow.remediation.repository import prune_local_history

    c, path = _make_client(tmp_path)
    p = c.post(RUN, json={}).json()
    assert (
        c.post(
            p["status_url"] + "/decisions",
            json=decision(p, "request_further_investigation"),
        ).status_code
        == 201
    )
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM history")
        prune_local_history(db)
        for table in (
            "plan_packages",
            "plan_decisions",
            "plan_receipts",
            "plan_jobs",
            "plan_events",
        ):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert c.get(p["status_url"]).status_code == 404
