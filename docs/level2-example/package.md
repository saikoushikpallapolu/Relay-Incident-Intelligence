# Relay Approval Package · PLAN-D4FB1431EED1

- **Incident:** `INC-BED0128EFF`
- **Version:** `1`
- **Parent plan:** `none`
- **Package status:** `ready`
- **Review state:** `pending_review`
- **Report SHA-256:** `cb184d5200abbf0adf2c6b75aea8b9349456da29f8cb2eef22430be9122de6bd`
- **Package SHA-256:** `0f71058dda5615d5b56b004235d02c9e6bf8c1d90402f97ca0c3e3b37a692026`
- **Created (UTC):** `2026-12-27T06:38:46.556861+00:00`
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

## Evidence_Ids

&#91;&#x27;E01&#x27;, &#x27;E02&#x27;, &#x27;E03&#x27;, &#x27;E04&#x27;, &#x27;E05&#x27;, &#x27;E06&#x27;, &#x27;E07&#x27;, &#x27;E08&#x27;, &#x27;E09&#x27;&#93;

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
- **verify** · quota-restore · blocked · Failed checks: headroom
- **verify** · quota-paced · pass · All five gates passed.
- **rank** · incident · verified · Unverified options remain review notes only.
- **package** · incident · ready · Verified proposal awaiting a human decision. Request 166.667/s and pace admission at 126.25 unique records/s.

## Outstanding checks

## Decisions

- Pending human review. No decision recorded.

## Frozen package JSON

    {
      "action": "pace_queue",
      "candidates": [
        {
          "action": "pace_queue",
          "assumptions": [
            "Synthetic fixture only. No live infrastructure changes.",
            "FIFO fluid model. Initial age unknown, measured from replay start.",
            "Retries consume provider quota. Workers deduplicate. No competing clients."
          ],
          "blockers": [],
          "candidate_id": "quota-paced",
          "cause": "quota",
          "change": "Request 166.667/s and pace admission at 126.25 unique records/s.",
          "component": "scan-feed",
          "diff": null,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "gates": {
            "evidence": "pass",
            "impact": "pass",
            "replay": "pass",
            "risk": "pass",
            "rollback": "pass"
          },
          "impact": "Confirmed dependency path: scan-feed → scan-ingest → tracking-view Synthetic five-minute backlog: 21840.0 baseline, 0.0 proposed. Peak excess demand: 0.0/s. First drained at 71s.",
          "kind": "repair",
          "observed": {
            "E01": {
              "affected_updates": 1840.0,
              "baseline": 10000.0,
              "lag_min": 14.0,
              "throughput": 2000.0
            },
            "E04": {
              "cloud_timeouts": 0.0,
              "crashes": 0.0,
              "evictions": 0.0,
              "invalid_records": 0.0,
              "missing_fields": 0.0,
              "query_errors": 0.0,
              "rejected_auth": 0.0,
              "service_errors": 0.0,
              "stalled_runs": 0.0,
              "throttled": 8000.0
            },
            "E05": {
              "arrivals_per_s": 100.0,
              "current_quota": 2000.0,
              "pending_records": 1840.0,
              "previous_quota": 10000.0,
              "rate_period_s": 60.0,
              "retries_per_item": 0.0,
              "worker_capacity_per_s": 135.0
            }
          },
          "parameters": {
            "admission_per_s": 126.25,
            "arrivals_per_s": 100.0,
            "current_per_s": 33.333333333333336,
            "pending_records": 1840.0,
            "quota_per_s": 166.66666666666666,
            "retries_per_item": 0.0,
            "worker_capacity_per_s": 135.0
          },
          "prerequisite": "Provider authorization and comparable worker capacity. Obtain the deployed limiter file, revision and hash for a precise diff.",
          "remaining_causes": [],
          "replay": {
            "baseline": {
              "attempts": 10000.000000000004,
              "backlog": 21840.000000000036,
              "completed": 10000.000000000004,
              "conserved": true,
              "drain_s": null,
              "duplicates": 0,
              "failed_attempts": 0.0,
              "min_headroom_per_s": 101.66666666666666,
              "peak_overload_per_s": 0.0,
              "peak_pending_age_s": 219
            },
            "candidate": {
              "attempts": 31840.0,
              "backlog": 0.0,
              "completed": 31840.0,
              "conserved": true,
              "drain_s": 71,
              "duplicates": 0,
              "failed_attempts": 0.0,
              "min_headroom_per_s": 8.75,
              "peak_overload_per_s": 0.0,
              "peak_pending_age_s": 15
            },
            "candidate_id": "quota-paced",
            "fixture": "queue-v1",
            "fixture_hash": "407150e2b1fbb0872302e6bc85060a7290a0966f1797d5464228af2533596349",
            "input_hash": "5bb5db3bf3a04e162ec170a9fe9a4e871256eef5558576669f43c1042188296b",
            "invariants": {
              "conservation": true,
              "drained": true,
              "headroom": true,
              "retries_not_increased": true
            },
            "limitations": [
              "Synthetic fixture only. No live infrastructure changes.",
              "FIFO fluid model. Initial age unknown, measured from replay start.",
              "Retries consume provider quota. Workers deduplicate. No competing clients."
            ],
            "reason": "All fixture checks passed",
            "result": "passed",
            "seed": 0,
            "window": "300 seconds"
          },
          "risk": "A release burst can saturate the consumer.",
          "rollback": "Restore 33.3333 requests/s and the saved admission policy if errors rise or headroom disappears.",
          "source": "catalog",
          "validation": "Over five minutes check queue age, unique completions, 429s and worker headroom.",
          "verified": true
        },
        {
          "action": "pace_queue",
          "assumptions": [
            "Synthetic fixture only. No live infrastructure changes.",
            "FIFO fluid model. Initial age unknown, measured from replay start.",
            "Retries consume provider quota. Workers deduplicate. No competing clients."
          ],
          "blockers": [
            "Failed checks: headroom"
          ],
          "candidate_id": "quota-restore",
          "cause": "quota",
          "change": "Raise the allowance from 33.3333/s to 166.667/s without pacing.",
          "component": "scan-feed",
          "diff": null,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "gates": {},
          "impact": "Confirmed dependency path: scan-feed → scan-ingest → tracking-view Synthetic five-minute backlog: 21840.0 baseline, 0.0 proposed. Peak excess demand: 31.7/s. First drained at 53s.",
          "kind": "repair",
          "observed": {
            "E01": {
              "affected_updates": 1840.0,
              "baseline": 10000.0,
              "lag_min": 14.0,
              "throughput": 2000.0
            },
            "E04": {
              "cloud_timeouts": 0.0,
              "crashes": 0.0,
              "evictions": 0.0,
              "invalid_records": 0.0,
              "missing_fields": 0.0,
              "query_errors": 0.0,
              "rejected_auth": 0.0,
              "service_errors": 0.0,
              "stalled_runs": 0.0,
              "throttled": 8000.0
            },
            "E05": {
              "arrivals_per_s": 100.0,
              "current_quota": 2000.0,
              "pending_records": 1840.0,
              "previous_quota": 10000.0,
              "rate_period_s": 60.0,
              "retries_per_item": 0.0,
              "worker_capacity_per_s": 135.0
            }
          },
          "parameters": {
            "arrivals_per_s": 100.0,
            "current_per_s": 33.333333333333336,
            "pending_records": 1840.0,
            "quota_per_s": 166.66666666666666,
            "retries_per_item": 0.0,
            "worker_capacity_per_s": 135.0
          },
          "prerequisite": "Provider authorization and comparable worker capacity. Obtain the deployed limiter file, revision and hash for a precise diff.",
          "remaining_causes": [],
          "replay": {
            "baseline": {
              "attempts": 10000.000000000004,
              "backlog": 21840.000000000036,
              "completed": 10000.000000000004,
              "conserved": true,
              "drain_s": null,
              "duplicates": 0,
              "failed_attempts": 0.0,
              "min_headroom_per_s": 101.66666666666666,
              "peak_overload_per_s": 0.0,
              "peak_pending_age_s": 219
            },
            "candidate": {
              "attempts": 33475.00000000001,
              "backlog": 0.0,
              "completed": 31840.0,
              "conserved": true,
              "drain_s": 53,
              "duplicates": 0,
              "failed_attempts": 0.0,
              "min_headroom_per_s": -31.666666666666657,
              "peak_overload_per_s": 31.666666666666657,
              "peak_pending_age_s": 14
            },
            "candidate_id": "quota-restore",
            "fixture": "queue-v1",
            "fixture_hash": "407150e2b1fbb0872302e6bc85060a7290a0966f1797d5464228af2533596349",
            "input_hash": "147112405e76383a24bea3959e8f26badcc79d6e908800991977410669dacef0",
            "invariants": {
              "conservation": true,
              "drained": true,
              "headroom": false,
              "retries_not_increased": true
            },
            "limitations": [
              "Synthetic fixture only. No live infrastructure changes.",
              "FIFO fluid model. Initial age unknown, measured from replay start.",
              "Retries consume provider quota. Workers deduplicate. No competing clients."
            ],
            "reason": "Failed checks: headroom",
            "result": "failed",
            "seed": 0,
            "window": "300 seconds"
          },
          "risk": "A release burst can saturate the consumer.",
          "rollback": "Restore 33.3333 requests/s and the saved admission policy if errors rise or headroom disappears.",
          "source": "catalog",
          "validation": "Over five minutes check queue age, unique completions, 429s and worker headroom.",
          "verified": false
        }
      ],
      "causes": [
        "quota"
      ],
      "change": "Request 166.667/s and pace admission at 126.25 unique records/s.",
      "constraints": [],
      "diagnoses": [
        {
          "cause": "A lower API quota blocked scan updates",
          "confidence": "supported/moderate",
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "path": [
            "scan-feed",
            "scan-ingest",
            "tracking-view"
          ]
        }
      ],
      "evidence_ids": [
        "E01",
        "E02",
        "E03",
        "E04",
        "E05",
        "E06",
        "E07",
        "E08",
        "E09"
      ],
      "evidence_requests": [],
      "gates": {
        "evidence": "pass",
        "impact": "pass",
        "replay": "pass",
        "risk": "pass",
        "rollback": "pass"
      },
      "impact": "Confirmed dependency path: scan-feed → scan-ingest → tracking-view Synthetic five-minute backlog: 21840.0 baseline, 0.0 proposed. Peak excess demand: 0.0/s. First drained at 71s.",
      "incident_id": "INC-BED0128EFF",
      "parent_plan_id": null,
      "remediation_writes": 0,
      "replay": {
        "baseline": {
          "attempts": 10000.000000000004,
          "backlog": 21840.000000000036,
          "completed": 10000.000000000004,
          "conserved": true,
          "drain_s": null,
          "duplicates": 0,
          "failed_attempts": 0.0,
          "min_headroom_per_s": 101.66666666666666,
          "peak_overload_per_s": 0.0,
          "peak_pending_age_s": 219
        },
        "candidate": {
          "attempts": 31840.0,
          "backlog": 0.0,
          "completed": 31840.0,
          "conserved": true,
          "drain_s": 71,
          "duplicates": 0,
          "failed_attempts": 0.0,
          "min_headroom_per_s": 8.75,
          "peak_overload_per_s": 0.0,
          "peak_pending_age_s": 15
        },
        "candidate_id": "quota-paced",
        "fixture": "queue-v1",
        "fixture_hash": "407150e2b1fbb0872302e6bc85060a7290a0966f1797d5464228af2533596349",
        "input_hash": "5bb5db3bf3a04e162ec170a9fe9a4e871256eef5558576669f43c1042188296b",
        "invariants": {
          "conservation": true,
          "drained": true,
          "headroom": true,
          "retries_not_increased": true
        },
        "limitations": [
          "Synthetic fixture only. No live infrastructure changes.",
          "FIFO fluid model. Initial age unknown, measured from replay start.",
          "Retries consume provider quota. Workers deduplicate. No competing clients."
        ],
        "reason": "All fixture checks passed",
        "result": "passed",
        "seed": 0,
        "window": "300 seconds"
      },
      "report_sha256": "cb184d5200abbf0adf2c6b75aea8b9349456da29f8cb2eef22430be9122de6bd",
      "risk": "A release burst can saturate the consumer.",
      "rollback": "Restore 33.3333 requests/s and the saved admission policy if errors rise or headroom disappears.",
      "schema_version": 2,
      "selected_candidate_id": "quota-paced",
      "sequence": [],
      "status": "ready",
      "summary": "Verified proposal awaiting a human decision. Request 166.667/s and pace admission at 126.25 unique records/s. ",
      "trace": [
        {
          "at": "2026-12-27T06:38:46.549643Z",
          "candidate_id": null,
          "check": "Check evidence scope and four diagnostic gates",
          "duration_ms": 0.008,
          "evidence_ids": [
            "E01",
            "E02",
            "E03",
            "E04",
            "E05",
            "E06",
            "E07",
            "E08",
            "E09"
          ],
          "next_action": "catalog",
          "node": "eligibility",
          "reason": "quota",
          "result": "supported"
        },
        {
          "at": "2026-12-27T06:38:46.550097Z",
          "candidate_id": null,
          "check": "Match mechanism to allowed action",
          "duration_ms": 0.089,
          "evidence_ids": [
            "E01",
            "E02",
            "E03",
            "E04",
            "E05",
            "E06",
            "E07",
            "E08",
            "E09"
          ],
          "next_action": "constraints",
          "node": "catalog",
          "reason": "Only proof-linked actions are eligible.",
          "result": "2"
        },
        {
          "at": "2026-12-27T06:38:46.550261Z",
          "candidate_id": "quota-restore",
          "check": "Check reviewer policy, prerequisites and coverage",
          "duration_ms": 0.001,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "risk_and_impact",
          "node": "constraints",
          "reason": "Provider authorization and comparable worker capacity. Obtain the deployed limiter file, revision and hash for a precise diff.",
          "result": "eligible"
        },
        {
          "at": "2026-12-27T06:38:46.550266Z",
          "candidate_id": "quota-restore",
          "check": "Identify exposure and failure mode",
          "duration_ms": 0.001,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "replay",
          "node": "risk_and_impact",
          "reason": "Confirmed dependency path: scan-feed → scan-ingest → tracking-view A release burst can saturate the consumer.",
          "result": "provisional"
        },
        {
          "at": "2026-12-27T06:38:46.550269Z",
          "candidate_id": "quota-paced",
          "check": "Check reviewer policy, prerequisites and coverage",
          "duration_ms": 0.001,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "risk_and_impact",
          "node": "constraints",
          "reason": "Provider authorization and comparable worker capacity. Obtain the deployed limiter file, revision and hash for a precise diff.",
          "result": "eligible"
        },
        {
          "at": "2026-12-27T06:38:46.550271Z",
          "candidate_id": "quota-paced",
          "check": "Identify exposure and failure mode",
          "duration_ms": 0.0,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "replay",
          "node": "risk_and_impact",
          "reason": "Confirmed dependency path: scan-feed → scan-ingest → tracking-view A release burst can saturate the consumer.",
          "result": "provisional"
        },
        {
          "at": "2026-12-27T06:38:46.551732Z",
          "candidate_id": "quota-restore",
          "check": "Compare baseline and candidate on identical inputs",
          "duration_ms": 1.181,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "verify",
          "node": "replay",
          "reason": "Failed checks: headroom",
          "result": "failed"
        },
        {
          "at": "2026-12-27T06:38:46.552853Z",
          "candidate_id": "quota-paced",
          "check": "Compare baseline and candidate on identical inputs",
          "duration_ms": 1.117,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "verify",
          "node": "replay",
          "reason": "All fixture checks passed",
          "result": "passed"
        },
        {
          "at": "2026-12-27T06:38:46.553016Z",
          "candidate_id": "quota-restore",
          "check": "Require independent evidence, impact, risk, rollback and replay checks",
          "duration_ms": 0.001,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "rank",
          "node": "verify",
          "reason": "Failed checks: headroom",
          "result": "blocked"
        },
        {
          "at": "2026-12-27T06:38:46.554930Z",
          "candidate_id": "quota-paced",
          "check": "Require independent evidence, impact, risk, rollback and replay checks",
          "duration_ms": 1.91,
          "evidence_ids": [
            "E05",
            "E04",
            "E01"
          ],
          "next_action": "rank",
          "node": "verify",
          "reason": "All five gates passed.",
          "result": "pass"
        },
        {
          "at": "2026-12-27T06:38:46.555116Z",
          "candidate_id": null,
          "check": "Compare verified coverage, replay and blockers",
          "duration_ms": 0.005,
          "evidence_ids": [
            "E01",
            "E02",
            "E03",
            "E04",
            "E05",
            "E06",
            "E07",
            "E08",
            "E09"
          ],
          "next_action": "package",
          "node": "rank",
          "reason": "Unverified options remain review notes only.",
          "result": "verified"
        },
        {
          "at": "2026-12-27T06:38:46.555428Z",
          "candidate_id": null,
          "check": "Freeze proposal and stop",
          "duration_ms": 0.002,
          "evidence_ids": [
            "E01",
            "E02",
            "E03",
            "E04",
            "E05",
            "E06",
            "E07",
            "E08",
            "E09"
          ],
          "next_action": "human_review",
          "node": "package",
          "reason": "Verified proposal awaiting a human decision. Request 166.667/s and pace admission at 126.25 unique records/s. ",
          "result": "ready"
        }
      ],
      "usage": {
        "additional_reads": 0,
        "attempts": [],
        "candidate_count": 2,
        "diagnosis_calls": 0,
        "diagnosis_reads": 9,
        "diagnosis_tokens": 0,
        "elapsed_ms": 6.05,
        "mode": "offline",
        "model_status": "disabled",
        "planner_calls": 0,
        "planner_tokens": 0,
        "prior_planner_calls": 0,
        "replans": 0,
        "total_model_calls": 0
      },
      "validation": "Over five minutes check queue age, unique completions, 429s and worker headroom.",
      "verified_by_server": true,
      "version": 1
    }

_Recording an approval stops the workflow. Relay never executes changes._
