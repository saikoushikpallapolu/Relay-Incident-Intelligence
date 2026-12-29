# Relay Level 02 · Remediation planning

## What the team can run

The first LangGraph investigates the incident. The second one reads the frozen report and proposes a reviewable change, defers for evidence or closes a verified false alarm. It has no ability to execute changes. It runs after the simulator, live shipment line, analytics fixture and snapshot endpoints save a report. The original Python investigate function remains independent. A personal monitor's timestamp alert alone has no verified root cause. Explicitly requesting a plan for one produces an evidence request.

Use the repository's Python environment from the project root. No provider key is required.

```sh
python -m backend.app.workflow --simulate quota --with-plan --export-dir ./out
python -m backend.app.workflow --bundle docs/example_bundle.json --with-plan --export-dir ./out
python -m backend.app.workflow --simulate quota --hide-quota --with-plan --export-dir ./out
```

Each invocation creates an incident directory with report.json, package.json, package.md and events.json. The older example bundle lacks the new queue measurements, so its plan asks for them. CLI jobs use temporary SQLite and leave only the exports. Use the API for persistent review and revisions.

## Operator walkthrough

1. POST JSON `{"scenario":"quota"}` to `/api/simulate`. Follow the returned planning.status_url. If planning failed, the independently saved report remains accessible. Retry with an empty JSON object at POST `/api/runs/{incident_id}/plans`.
2. Compare the candidates in package.candidates. The unpaced option may oversubscribe the worker. The paced option reserves a quarter of available spare throughput. Check its assumptions, measured backlog and headroom. A passed fixture is separate from approval.
3. With a quota incident on the live simulator, 24 incoming records per tick and worker capacity of 32 imply a paced 30 per modeled second. The time to drain depends on the actual pending count. On a controlled 900-record fixture that is 150 seconds. Do not present that number as production performance.
4. POST a decision using the exact package version, SHA-256 and a unique retry key as described in the [review API](LEVEL2_PERSON1.md). Choose request_further_investigation with constraints containing fixed_quota. POST the parent_plan_id to the incident plans route. Verify that the returned job ID matches the revision job and that no candidate raises the limit.
5. GET `/api/plans/{plan_id}/events/0` to see the actual planning visits and `/export/json` or `/export/md` under the same plan for the frozen package and decision history. Use GET `/api/runs/{incident_id}/plans` to list all versions. Repeating an original request is idempotent. Versions are immutable.

## Workflow and policy

| Stage | Behavior |
| --- | --- |
| Eligibility | Match evidence to report and run, require fresh, available and complete observations and four passing diagnostic gates. Incomplete or unmatched causes cannot authorize changes. |
| Catalog | Select action families by proof key and observed fields. No scenario or fault selector enters the planner. Cite the affected component, proof references, prerequisites, scope, risk, validation and rollback. |
| Constraints | Carry earlier restrictions forward. Allowed strings include fixed_quota, no_schema_change, no_downtime, protect=scan-feed, max_quota_per_s=40 and max_cost=100. Numeric ceilings are nonnegative integers. Without measured costs a cost ceiling blocks readiness. |
| Comparison | Evaluate at most three candidates. Use the queue model for complete rate measurements or the fixed sales fixture for its known baseline. Server-generated shipment scenarios can also test projections, duplicate quarantine, scheduling, transformations, regional routing, provider outages, worker capacity, access, traffic and canaries. The quota plus contract case models two hold durations and remains locked pending joint rollback verification. |
| Replanning | One optional retry-deferral comparison is allowed after measured overload with retry pressure and no passing option. Trace entries record the new evidence. No arbitrary tool, source or command is accepted. |
| Review | Verified candidates take priority, then replay results, blocker count and type of remedy. Model advice can break ties. Only a fully verified candidate may be selected. Approval writes a review decision only. |

### Signal requirements

Quota history carries previous_quota and current_quota per rate_period_s (1 or 60), unique arrivals_per_s, worker_capacity_per_s, pending_records and retries_per_item. The fixed simulator supplies synthetic assumptions. The live simulator reports its configured limits and current backlog. Missing measurements prevent numeric restoration. The registered schema experiment uses a disposable sales fixture. A similarly named external table never qualifies by name alone.

A precise source preview is optional. The trusted integration can provide verified_artifact on the server report with path, revision, deployed_revision, sha256, content, component and evidence_id. The preview is restricted to a matching single-key quota_per_s JSON file. It includes the base hash and reversal. It does not edit the repository. No hosted artifact retrieval is assumed.

### Model budget

By default the catalog runs offline. Local Gemini-enabled investigations can spend one remaining attempt on a structured comparison using approved options, numeric facts and evidence IDs. The model cannot supply new parameter values. Invalid references, unavailable providers or timeouts preserve deterministic output. The shared diagnosis and planning cap is four provider attempts and the planner uses at most five seconds of the remaining investigation deadline. Revisions use the local path and retain prior model counts. Hosted simulator planning can use one remaining attempt within a reserved investigation. The existing daily cap still applies. Uploaded snapshots, revisions and personal monitoring stay local. Usage and prompt hashes are exported without private model reasoning.

## Integration handoff

- **Person 3** registers a trusted verifier using `server.app.dependency_overrides[get_verifier] = lambda: verifier`, importing get_verifier from remediation.routes. The sync or async callable receives copies of the report and candidate including the actual replay, references, constraints and report digest. Return evidence, impact, risk, rollback and replay verdicts as pass, fail or unknown. Missing, malformed or nonpassing results block readiness. The default verifier checks the confirmed dependency path and recomputes bounded queue or sales replay from the source evidence. Other action families stay blocked.
- **Person 4** uses the [package schema](level2-package.schema.json) for the nested package and the [sample envelopes](../backend/app/workflow/remediation/sample_responses.json) for the surrounding API. The ready example uses the default independent checks. The blocked example and [example visits](level2-events.json) come from the default offline planner. Render selected_candidate_id only when present. Each visit contains its node, duration, check, reason, evidence links, candidate and next action. Render text as text, never HTML.
- **Extending the catalog** requires a verified mechanism key, typed measurement and a Rule in remediation/catalog.py. Unsupported replay stays blocked. Register a tested, bounded adapter and an independent policy before allowing readiness. Do not reuse another component's fixture merely because the cause class matches.

Run `python -m pytest -q backend/app/workflow/tests/test_person2.py` for the focused planner checks. All model tests use local doubles. No hosted deployment or external model performance is implied.
