-- Apply once in Relay Core after core.sql, never on a monitored database.
BEGIN;
SET LOCAL search_path=relay_private,pg_catalog;
CREATE TABLE plan_reports (
 incident_id text NOT NULL, payload text NOT NULL
);
CREATE TABLE plan_jobs (
 job_id text PRIMARY KEY, incident_id text NOT NULL, request_key text NOT NULL,
 parent_id text, report_digest text NOT NULL, state text NOT NULL, created_at text NOT NULL
);
CREATE TABLE plan_events (
 plan_id text NOT NULL, seq int NOT NULL, event_type text NOT NULL,
 created_at text NOT NULL, detail text NOT NULL, PRIMARY KEY(plan_id,seq)
);
CREATE TABLE plan_receipts (
 request_key text NOT NULL, plan_id text UNIQUE NOT NULL, request_digest text NOT NULL,
 actor text NOT NULL, revision_id text, constraints_json text NOT NULL
);
CREATE TABLE plan_packages (
 plan_id text PRIMARY KEY, incident_id text NOT NULL, version int NOT NULL,
 parent_plan_id text, status text NOT NULL, report_sha256 text NOT NULL,
 package_sha256 text NOT NULL, package_json text NOT NULL, created_at text NOT NULL
);
CREATE TABLE plan_decisions (
 decision_id text PRIMARY KEY, plan_id text UNIQUE NOT NULL REFERENCES plan_packages ON DELETE CASCADE,
 version int NOT NULL, package_sha256 text NOT NULL,
 action text NOT NULL CHECK(action IN ('approve','reject','request_further_investigation')),
 comment text, created_at text NOT NULL
);
DO $$
DECLARE t text;
BEGIN
 FOREACH t IN ARRAY ARRAY['plan_reports','plan_jobs','plan_events','plan_receipts','plan_packages','plan_decisions']
 LOOP
  EXECUTE format($ddl$ALTER TABLE %I
    ADD owner_key text NOT NULL DEFAULT current_setting('relay.owner',true),
    ADD source_id text DEFAULT nullif(current_setting('relay.source',true),'') REFERENCES sources(id) ON DELETE CASCADE,
    ADD purge_at timestamptz NOT NULL DEFAULT (now()+interval '1 day'),
    ADD CHECK ((owner_key LIKE 'demo:%%' AND source_id IS NULL) OR
               (owner_key LIKE 'account:%%' AND source_id IS NOT NULL))$ddl$,t);
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format($policy$CREATE POLICY scope ON %I TO relay_runtime
    USING (owner_key=current_setting('relay.owner',true)
      AND source_id IS NOT DISTINCT FROM nullif(current_setting('relay.source',true),''))
    WITH CHECK (owner_key=current_setting('relay.owner',true)
      AND source_id IS NOT DISTINCT FROM nullif(current_setting('relay.source',true),''))$policy$,t);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',t);
  EXECUTE format('GRANT SELECT,INSERT ON %I TO relay_runtime',t);
  EXECUTE format('CREATE INDEX ON %I (source_id)',t);
 END LOOP;
END $$;
ALTER TABLE plan_jobs ADD UNIQUE(owner_key,incident_id,request_key);
ALTER TABLE plan_reports ADD PRIMARY KEY(owner_key,incident_id);
ALTER TABLE plan_receipts ADD PRIMARY KEY(owner_key,request_key);
ALTER TABLE plan_packages ADD UNIQUE(owner_key,incident_id,version);
GRANT UPDATE(state) ON plan_jobs TO relay_runtime;
GRANT UPDATE(payload) ON plan_reports TO relay_runtime;
-- Expire a demo's whole owner partition together. Personal records cascade on disconnect/expiry.
CREATE FUNCTION relay_private.purge_demo_plans() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,relay_private AS $$
DECLARE k text;
BEGIN
 FOR k IN SELECT owner_key FROM relay_private.plan_jobs WHERE source_id IS NULL
          GROUP BY owner_key HAVING max(purge_at)<now() LIMIT 50 LOOP
   PERFORM pg_advisory_xact_lock(hashtext(k));
   IF EXISTS(SELECT 1 FROM relay_private.plan_jobs WHERE owner_key=k AND purge_at>=now()) THEN CONTINUE; END IF;
   DELETE FROM relay_private.plan_receipts WHERE owner_key=k;
   DELETE FROM relay_private.plan_events WHERE owner_key=k;
   DELETE FROM relay_private.plan_packages WHERE owner_key=k;
   DELETE FROM relay_private.plan_reports WHERE owner_key=k;
   DELETE FROM relay_private.plan_jobs WHERE owner_key=k;
 END LOOP;
END $$;
REVOKE ALL ON FUNCTION relay_private.purge_demo_plans() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION relay_private.purge_demo_plans() TO relay_runtime;
COMMIT;
