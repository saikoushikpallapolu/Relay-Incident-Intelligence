# Relay Approval Package · PLAN-AF82CE63828B

- **Incident:** `INC-2803E267A6`
- **Version:** `1`
- **Parent plan:** `none`
- **Package status:** `ready`
- **Review state:** `pending_review`
- **Report SHA-256:** `baa39aba1e6bd811493311424d588bed49165cdde81788440d3df2e2e12477f7`
- **Package SHA-256:** `a9d8d6c87e2517c53b8a08965338dd883ac793690fbdc7dd714becc8d435108b`
- **Created (UTC):** `2026-12-29T14:02:51.055335+00:00`
- **External remediation writes:** `0`

## Summary

Verified proposal awaiting a human decision. Request 166.667/s and pace admission at 126.25 unique records/s.

## Change

Request 166.667/s and pace admission at 126.25 unique records/s.
## Impact

Confirmed dependency path: scan-feed → scan-ingest → tracking-view Synthetic five-minute backlog: 21840.0 baseline, 0.0 proposed. Peak excess demand: 0.0/s. First drained at 71s.
## Risk

A release burst can saturate the consumer.
## Validation

Over five minutes check queue age, unique completions, 429s and worker headroom.
## Rollback

Restore 33.3333 requests/s and the saved admission policy if errors rise or headroom disappears.
## Evidence Ids

E01, E02, E03, E04, E05, E06, E07, E08, E09
## Diagnostic basis
- A lower API quota blocked scan updates · supported/moderate · scan-feed → scan-ingest → tracking-view · E05, E04, E01

## Candidate comparison
- **quota-paced** · scan-feed · Request 166.667/s and pace admission at 126.25 unique records/s. Evidence E05, E04, E01. Replay passed.
- **quota-restore** · scan-feed · Raise the allowance from 33.3333/s to 166.667/s without pacing. Evidence E05, E04, E01. Replay failed. Failed checks: headroom

## Planning trace
- **eligibility** · incident · supported · quota
- **catalog** · incident · 2 · Only proof-linked actions are eligible.
- **constraints** · quota-restore · eligible · Provider authorization and comparable worker capacity. Obtain the deployed limiter file, revision and hash for a precise diff.
- **risk_and_impact** · quota-restore · provisional · Confirmed dependency path: scan-feed → scan-ingest → tracking-view A release burst can saturate the consumer.
- **constraints** · quota-paced · eligible · Provider authorization and comparable worker capacity. Obtain the deployed limiter file, revision and hash for a precise diff.
- **risk_and_impact** · quota-paced · provisional · Confirmed dependency path: scan-feed → scan-ingest → tracking-view A release burst can saturate the consumer.
- **replay** · quota-restore · failed · Failed checks: headroom
- **replay** · quota-paced · passed · All fixture checks passed
- **verify** · quota-restore · blocked · Failed checks: headroom SKIPPED_AFTER_REPLAY_FAILURE · Independent verification stopped because the candidate replay failed. SKIPPED_AFTER_REPLAY_FAILURE · Independent verification stopped because the candidate replay failed. INSUFFICIENT_WORKER_HEADROOM · The replay exceeded worker capacity by 31.67 records/sec. SKIPPED_AFTER_REPLAY_FAILURE · Independent verification stopped because the candidate replay failed. SKIPPED_AFTER_REPLAY_FAILURE · Independent verification stopped because the candidate replay failed.
- **verify** · quota-paced · pass · All mandatory checks passed.
- **rank** · incident · verified · Unverified options remain review notes only.
- **package** · incident · ready · Verified proposal awaiting a human decision. Request 166.667/s and pace admission at 126.25 unique records/s.

## Outstanding checks

## Decisions

- No decision recorded. Awaiting human review.

## Independent checks


### quota-paced

- Review eligibility · eligible
- Replay window · 300 seconds
- Additional test · passed
- Risk · A release burst can saturate the consumer.
- Rollback · Restore 33.3333 requests/s and the saved admission policy if errors rise or headroom disappears.
- Seconds to clear · 71.00
- Remaining scans · 0.00
- Peak excess scans/s · 0.00
- causal relevance · pass · Check the candidate component against the supported diagnosis and verified dependency edges.
- compatibility · pass · Check the observed capacity or schema contract and protected downstream dependencies.
- grounding · pass · Validate cited IDs, incident scope, observed values, units, and any proposed source revision.
- reversibility · pass · Require a known restore point, trigger, restoration procedure and verification checks.
- safety · pass · Compare integrity and availability invariants against the baseline and alternate load.
- validation · pass · Verify input and fixture hashes, baseline reproduction, identical windows and explicit success criteria.
- Synthetic fixture only. No live infrastructure changes.
- FIFO fluid model. Initial age unknown, measured from replay start.
- Retries consume provider quota. Workers deduplicate. No competing clients.

### quota-restore

- Review eligibility · blocked
- Replay window · 300 seconds
- Additional test · not run
- Risk · A release burst can saturate the consumer.
- Rollback · Restore 33.3333 requests/s and the saved admission policy if errors rise or headroom disappears.
- Seconds to clear · 53.00
- Remaining scans · 0.00
- Peak excess scans/s · 31.67
- causal relevance · pass · Check the candidate component against the supported diagnosis and verified dependency edges.
- compatibility · unknown · Independent verification stopped because the candidate replay failed.
- grounding · unknown · Independent verification stopped because the candidate replay failed.
- reversibility · unknown · Independent verification stopped because the candidate replay failed.
- safety · fail · The replay exceeded worker capacity by 31.67 records/sec.
- validation · unknown · Independent verification stopped because the candidate replay failed.
- Synthetic fixture only. No live infrastructure changes.
- FIFO fluid model. Initial age unknown, measured from replay start.
- Retries consume provider quota. Workers deduplicate. No competing clients.

The matching JSON download contains all inputs, measurements and replay series. Compare the package SHA-256 above to verify the version.

_Recording an approval stops the workflow. Relay never executes changes._
