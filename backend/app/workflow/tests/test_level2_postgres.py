"""Opt-in disposable Unix socket PostgreSQL integration. No existing DSN is used."""

from contextlib import contextmanager
import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.workflow import server


@pytest.mark.skipif(
    not os.getenv("RELAY_TEST_PG_BIN"), reason="Needs disposable PostgreSQL binaries"
)
def test_private_storage(tmp_path, monkeypatch):
    import psycopg

    from backend.app.workflow import connected

    with isolated_cluster() as directory:
        dsn = f"host={directory} dbname=postgres"
        with psycopg.connect(dsn + " user=postgres", autocommit=True) as admin:
            for sql in (
                "scripts/relay_state.sql",
                "hosting/core.sql",
                "hosting/level2.sql",
            ):
                admin.execute(Path(sql).read_text())
            monkeypatch.setenv("RELAY_STATE_DSN", dsn + " user=relay_runtime")
            monkeypatch.setattr(server, "DB", tmp_path / "runs.db")
            client = TestClient(server.app)
            token = server.visitor.set("a" * 32)
            try:
                run = client.post("/api/analytics", json={}).json()
                path = "/api/runs/" + run["id"] + "/plans"
                r = client.post(path, json={})
                assert r.status_code == 202, r.text
                p = r.json()
                assert run["planning"] == p
                url = p["status_url"]
                assert client.get(url).status_code == 200
                assert client.post(path, json={}).json() == p
                decision = dict(
                    version=1,
                    action="reject",
                    comment="Need a fresh baseline",
                    expected_sha256=p["package_sha256"],
                    idempotency_key="decision-01",
                )
                assert client.post(url + "/decisions", json=decision).status_code == 201
                assert client.post(url + "/decisions", json=decision).status_code == 201
                disputed = client.post(
                    "/api/simulate", json={"scenario": "quota"}
                ).json()
                assert (
                    client.post(
                        "/api/runs/" + disputed["id"] + "/review",
                        json={"decision": "reject"},
                    ).status_code
                    == 200
                )
                (tmp_path / ("a" * 32 + ".sqlite")).unlink()
                assert client.get(disputed["planning"]["status_url"]).json()[
                    "approval_hold"
                ]
                assert client.get(url).json()["review_state"] == "rejected"
                server.visitor.set("b" * 32)
                assert client.get(url).status_code == 404
                assert client.get(path).status_code == 404
                monkeypatch.setattr(connected, "owner", lambda req: "user1")
                report = {"id": "a" * 20, "evidence": []}
                admin.execute(
                    "INSERT INTO relay_private.sources(id,owner_id,credential,data,due) VALUES('monitor','user1',%s,%s,now())",
                    (b"unused", json.dumps({"reports": [report]})),
                )
                headers = {"Authorization": "Bearer local-fixture"}
                personal = client.post(
                    "/api/runs/" + report["id"] + "/plans", headers=headers, json={}
                ).json()
                assert client.get(personal["status_url"]).status_code == 404
                assert (
                    client.get(personal["status_url"], headers=headers).status_code
                    == 200
                )
                admin.execute("DELETE FROM relay_private.sources WHERE id='monitor'")
                assert (
                    admin.execute(
                        "SELECT count(*) FROM relay_private.plan_packages WHERE source_id IS NOT NULL"
                    ).fetchone()[0]
                    == 0
                )
                admin.execute(
                    "UPDATE relay_private.plan_jobs SET purge_at=now()-interval '1 day'"
                )
                with connected.state() as pg:
                    pg.execute("SELECT relay_private.purge_demo_plans()")
                assert (
                    admin.execute(
                        "SELECT count(*) FROM relay_private.plan_packages"
                    ).fetchone()[0]
                    == 0
                )
            finally:
                server.visitor.reset(token)


@contextmanager
def isolated_cluster():
    binaries = Path(os.environ["RELAY_TEST_PG_BIN"]).resolve()
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        data = directory + "/data"
        subprocess.run(
            [
                binaries / "initdb",
                "-D",
                data,
                "-U",
                "postgres",
                "-A",
                "trust",
                "--no-locale",
                "-E",
                "UTF8",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        control = [binaries / "pg_ctl", "-D", data]
        subprocess.run(
            control
            + [
                "-l",
                directory + "/pg.log",
                "-o",
                f"-k {directory} -c listen_addresses=''",
                "-w",
                "start",
            ],
            check=True,
        )
        try:
            yield directory
        finally:
            subprocess.run(control + ["-m", "fast", "-w", "stop"], check=True)
