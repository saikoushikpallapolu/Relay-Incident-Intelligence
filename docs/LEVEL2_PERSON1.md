# Relay Level 02 · Backend handoff

This branch adds ingestion, measured replay and the review lifecycle. It does not execute changes. The normal investigation still uses Relay's existing LangGraph workflow. [Person 2’s planner](LEVEL2_PERSON2.md) now runs after saved investigations. Incomplete evidence returns `needs_evidence`. No proposal is approvable without an independent verifier.

## Try it locally

Use the repository's Python 3.13 environment with `requirements.lock`. From the repository root, run the following command.

```sh
python -m uvicorn backend.app.workflow.server:app --host 127.0.0.1 --port 8080
```

In another terminal run these requests. No Gemini key, live credentials or frontend are needed.

```sh
base=http://127.0.0.1:8080/api
curl -sS "$base/ingest" --json @docs/level2-snapshot.json
curl -sS "$base/analytics" --json '{}'
curl -sS "$base/replay" --json '{"fixture":"sales-v1","candidate_id":"restore","transform":"restore_contract"}'
curl -sS "$base/replay" --json '{"fixture":"queue-v1","candidate_id":"paced","load":{"arrivals":24,"quota":9,"initial_backlog":900,"worker_capacity":32,"duration_s":300},"quota":48,"admission_limit":30}'
```

Use the incident ID returned by analytics for the next calls.

```sh
incident=INC_REPLACE_ME
curl -sS "$base/runs/$incident/plans" --json '{}'
curl -sS "$base/runs/$incident/plans"
plan=PLAN_REPLACE_ME
curl -sS "$base/plans/$plan"
curl -sS "$base/plans/$plan/events/0"
curl -sS "$base/plans/$plan/export/md"
curl -sS "$base/plans/$plan/export/json"
```

## Input and investigation

- `POST /api/investigate` still accepts the original Bundle. `POST /api/ingest` accepts the [v2 snapshot](level2-snapshot.json). Treat this as a snapshot of externally supplied measurements. It cannot establish that a remote system really produced them.
- The mapping binds each tool to one source. Tenant, component, run, revision, source and event window must match. Supply one aggregate per tool. Multiple matches are ambiguous. Separate unrelated alerts into separate submissions. Use aware ISO timestamps. The default window is 30 minutes, maximum 1,440.
- Relay uses EXT for external scope and hashes identifiers before report storage. Retain the original mapping at the caller. The response contains scope hashes and known field mappings. Unknown names are fingerprinted. Raw unknown values are dropped.
- Lag supports minutes, seconds and milliseconds through explicit keys. HTTP status aliases include status, status_code, http_status and http.status_code. Check capabilities for missing, denied, timed out or incomplete sources. Audit contains only attempted reads, with source, duration, status and evidence linkage. Detection remains limited by the existing investigator's registered tools.
- `POST /api/analytics` creates a disposable SQLite fixture, measures a good batch, renames a required column, then captures the failed batch and actual schema difference. Previous publication age is simulated. The investigator opens the fixture read-only. Local `/api/analytics?release=true` adds an optional fixture release ledger. Without it, a schema break alone cannot establish a deployment.

## Replay contract

Call `await replay(ReplayRequest(...))` from `backend.app.workflow.replay`, or POST the same JSON to `/api/replay`. The caller supplies parameters only. Fixture and request hashes identify the load and candidate separately. Compare candidates with matching fixture hashes. Standalone results are exploratory. Package generation reruns the registered comparison on the server.

| Fixture | Input | Interpretation |
| --- | --- | --- |
| queue-v1 | Scalar or per-second arrivals, quota and worker_capacity. Initial backlog, pacing and retry factor are optional. Override quota, admission_limit or retries_per_item on the candidate. | 24 arrivals/s, 9 requests/s, 32 workers' completions/s and 900 initially pending give 5,400 after 300s. Restoring 48 unpaced predicts 16/s excess demand. Pacing at 30 drains in 150s with 2/s headroom. |
| sales-v1 | restore_contract, leave_broken or drop_rows | Fresh in-memory databases run the same fixed aggregate on 500 seeded orders. A dropped row fails despite a successful query. Compare IDs, types, duplicates, cents, row count and output time. |

The queue is a lossless fluid approximation. Retry attempts consume provider quota. Workers are assumed to deduplicate. Oldest age is measured since replay start. Schema restoration assumes the rename preserved values. No arbitrary SQL, source URLs or executable diffs are accepted. Replay is in-process with fixed operations, 3,600 steps maximum, a cooperative deadline up to 2 seconds and SQLite progress cancellation. It is not an OS sandbox. Unsupported fixtures and timeouts cannot pass verification.

## Integration owners

**Person 2** registers a trusted function via `server.app.dependency_overrides[get_planner] = lambda: planner`. Import hooks and Proposal from `backend.app.workflow.remediation.routes`. The sync or async signature is `planner(run, context)`. Return a Proposal or matching dictionary. Context includes incident, report hash, version, parent and reviewer constraints. See `Proposal.model_json_schema()` for strict fields. Cite evidence IDs on a supported proof and supply an appropriate replay. Current eligible action pairs are pace_queue with quota and restore_contract with schema. Other cases require additional evidence or blocked status until additional replay adapters are registered. Do not send credentials or raw connection metadata to a model.

**Person 3** registers `get_verifier` the same way. The function `verifier(run, package)` receives a copy with measured replay and parameters. Return evidence, impact, risk, rollback and replay keys, each pass, fail or unknown. Check that candidate assumptions, fixture inputs and reference IDs match the incident. Any missing or nonpassing verdict blocks approval. Provider calls share a six-second deadline. Sync providers must enforce their own network timeouts since Python cannot kill a running thread.

**Person 4** can use the [sample responses](../backend/app/workflow/remediation/sample_responses.json) for UI development. Ready and blocked examples use test providers. No provider is enabled by those files. Display planning separately from RCA review. Use the returned status_url, then events/{after} with next_cursor. Only offer approval for a verified ready package. Keep the same browser session for simulator reports. Include the Supabase bearer token on every personal planning request. Do not send it for simulator runs.

## Decisions and recovery

POST to `/api/plans/{plan_id}/decisions` with the exact version and package digest from GET. Generate one random idempotency key per intended action. Reuse it only for retries.

```json
{
  "action": "request_further_investigation",
  "version": 1,
  "expected_sha256": "REPLACE_WITH_PACKAGE_DIGEST",
  "idempotency_key": "review-unique-001",
  "constraints": ["fixed_quota"],
  "comment": "Check whether pacing alone can meet the target."
}
```

- Allowed actions are approve, reject and request_further_investigation. Reviewer identity is derived from the session. A demo decision is a simulation. No decision executes a change.
- A revision request atomically creates a queued job. Start or resume it by posting `{"parent_plan_id":"PLAN-..."}` to the incident's plans route. Additional constraints are no_schema_change and no_downtime. Free-form comments are audit text only.
- Planning runs during the POST. Concurrent readers can poll committed job state. Retry the same POST after a timeout or interrupted lease (15 seconds). No background worker automatically runs queued revisions. Limits are four attempts per job and 20 completed versions per incident.
- Missing owner scope returns 404, conflicting decisions or changed evidence return 409, invalid payloads return 422, exhausted budgets return 429. On 503 keep the report and inspect the job. An earlier unverified client package cannot authorize a decision.

## Hosting and verification

Apply [hosting/level2.sql](../hosting/level2.sql) once as Relay Core owner after the existing state and core migrations. Never run it against a monitored database. Deploy Python and Pages together after approval. Simulator plan records use visitor scope and expire together after 24 hours without new jobs, subject to the running hourly cleanup. Personal records use account and active monitor scope with cascading deletion on disconnect or expiry. Local SQLite follows the latest 100 investigations. The deployment gateway forwards JSON and Markdown exports and strips query strings. Use path cursors.

```sh
python -m pytest -q backend/app/workflow/tests
node --test hosting/pages.test.mjs
```

For disposable PostgreSQL checks install requirements-postgres.txt and set RELAY_TEST_PG_BIN to a local directory containing initdb, pg_ctl and postgres. Run the same suite as a non-root user. Tests use a private temporary Unix socket and remove the cluster on completion. These tests exercise real PostgreSQL with simulated account authentication. Cloud authentication, hosted secrets, public routing and browser behavior require staging verification.
