"""Transaction boundary for local SQLite and Relay Core. Never opens a monitored DB."""

import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from fastapi import Depends, HTTPException, Request


class Session:
    def __init__(self, conn, actor, source=None, postgres=False):
        self.conn = conn
        self.actor = actor
        self.source = source
        self.postgres = postgres

    def resume(self):
        if not self.postgres:
            self.conn.execute("BEGIN IMMEDIATE")
            return
        pg = self.conn
        pg.execute("SET LOCAL statement_timeout='5s'")
        pg.execute("SET LOCAL lock_timeout='3s'")
        pg.execute("SET LOCAL search_path=relay_private,pg_catalog")
        pg.execute("SELECT set_config('relay.owner',%s,true)", (self.actor,))
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.actor,))
        if self.user:
            row = pg.execute(
                """SELECT id,data FROM relay_private.sources WHERE owner_id=%s
                AND due IS NOT NULL AND (expires IS NULL OR expires>now()) FOR SHARE""",
                (self.user,),
            ).fetchone()
            if not row or (self.source and self.source[0] != row[0]):
                raise HTTPException(404, "Active monitor not found")
            self.source = row
            pg.execute("SELECT set_config('relay.source',%s,true)", (row[0],))

    def execute(self, statement, params=()):
        if self.postgres:
            statement = statement.replace("?", "%s")
        return self.conn.execute(statement, params)


def get_db_path():
    from .. import server

    sid = server.visitor.get()
    return server.DB.with_name(f"{sid}.sqlite") if sid else server.DB


@contextmanager
def local(path):
    from .repository import init_schema

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=4, isolation_level=None, check_same_thread=False)
    try:
        init_schema(db)
        db.execute(
            "CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY,payload TEXT)"
        )
        db.execute("BEGIN IMMEDIATE")
        yield Session(db, "local-reviewer")
        db.commit()
    finally:
        db.close()


def session(request: Request, path=Depends(get_db_path)):
    from .. import server

    sid = server.visitor.get()
    if not sid:
        with local(path) as db:
            yield db
        return
    from .. import connected

    personal = request is not None and "authorization" in request.headers
    user = connected.owner(request) if personal else None
    actor = ("account:" if personal else "demo:") + hashlib.sha256(
        (user or sid).encode()
    ).hexdigest()
    with connected.state() as pg:
        store = Session(pg, actor, postgres=True)
        store.user = user
        store.resume()
        yield store


def run_record(db, incident_id):
    if db.source:
        return next(
            (r for r in db.source[1]["reports"] if r["id"] == incident_id), None
        )
    import json

    if db.postgres:
        path = get_db_path()
        if path.exists():
            from contextlib import closing

            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
                row = c.execute(
                    "SELECT payload FROM history WHERE id=?", (incident_id,)
                ).fetchone()
                if row:
                    return json.loads(row[0])
        row = db.execute(
            "SELECT payload FROM plan_reports WHERE incident_id=?", (incident_id,)
        ).fetchone()
    else:
        row = db.execute(
            "SELECT payload FROM history WHERE id=?", (incident_id,)
        ).fetchone()
    return json.loads(row[0]) if row else None
