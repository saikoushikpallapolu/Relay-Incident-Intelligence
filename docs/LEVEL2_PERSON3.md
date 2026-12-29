# Person 3 implementation checklist

- [x] Keep diagnostic confidence separate from remediation eligibility. Record causal relevance, grounding, compatibility, safety, rollback, and validation with stable reason codes.
- [x] Require justified applicability and fail closed on unresolved mandatory checks. Display conditional review only where policy allows it.
- [x] Separate observed impact from proposed exposure. Follow verified downstream edges, deduplicate nodes, retain paths and provenance, and isolate uncertain edges.
- [x] Report measured counts and units. Keep unmeasured business exposure explicit.
- [x] Classify integrity, availability, security, scope, and reversibility hazards by severity and likelihood. Rank by hard gates, constraints, and residual risk before comparable recovery metrics. Explain ties and missing data.
- [x] Independently reproduce replay inputs and baseline. Compare windows and invariants and challenge with an alternate load or dependency delay.
- [x] Recheck eligibility at approval. Preserve objections and resolutions per version. Track unsafe claims, unsupported citations, leakage, and unauthorized operations separately.
- [x] Verify unsafe fast options lose, missing capacity blocks guarantees, shared downstream nodes count once, and false alarms cannot authorize a repair.


## Policy

A recommendation is eligible for human review when all six mandatory checks pass. Candidates without enough evidence remain blocked. Quota and registered sales schema actions require replay. Server-generated shipment scenarios additionally allow simulated review of scan contract restoration, job catch-up and duplicate quarantine after replay, a second load and independent checks. Imported reports cannot select shipment fixture privileges. Other modeled actions require more evidence. A disputed or reopened diagnosis, a restored live incident or a changed live throughput envelope stops approval.

The package retains the original diagnostic confidence and a separate change assessment. A confirmed, fresh dependency edge contributes to potential exposure. Assumed or stale edges remain investigative leads. The same downstream node is listed once per candidate. Measured counts retain their evidence IDs and original units.

| Severity | Low likelihood | Medium likelihood | High likelihood |
| --- | --- | --- | --- |
| Low | Low | Low | Medium |
| Medium | Low | Medium | High |
| High | Medium | High | High |

Unknown likelihood or severity produces unknown risk. Mandatory gates and constraints always outrank residual risk. Compare time to drain only among eligible candidates at the same risk level with matching fixtures and windows. Costs, customer counts, ETA impact and SLA impact require independent measurements.

Replay verification rebuilds the baseline and candidate from scoped evidence and checks input and fixture hashes, seed, window, and invariants. The queue challenge removes one completion per second of worker capacity for the first minute. The schema challenge increases the fixture from 500 to 625 rows. Both remain simulations.

Approval rechecks the stored report, version, package digest, reviewer constraints and the 30-minute review window measured from the incident timestamp. A revised package retains prior objections and records whether each is resolved, unresolved, or attached to an omitted candidate. Safety audit events keep unsupported citations, unsafe proposals, suspected evidence leakage and unauthorized model operations in separate categories. The audit records codes without storing the rejected model output.

## Verification

Run the focused Person 3 acceptance checks with `python -m pytest -q backend/app/workflow/tests/test_person3.py`. Run the complete backend suite and frontend build before a demo. The PostgreSQL integration checks use a disposable database.
