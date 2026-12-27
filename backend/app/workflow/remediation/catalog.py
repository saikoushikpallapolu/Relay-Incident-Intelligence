"""Mechanisms and bounded review actions. All text is developer-authored."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    field: str
    action: str
    change: str
    prerequisite: str
    risk: str
    validation: str
    rollback: str
    incompatible: tuple[str, ...] = ()


CATALOG = {
    "quota": Rule(
        "current_quota",
        "pace_queue",
        "Restore the last allowance with bounded admission.",
        "Provider authorization and comparable worker capacity",
        "A release burst can saturate the consumer.",
        "Over five minutes check queue age, unique completions, 429s and worker headroom.",
        "If headroom disappears or errors rise, restore the prior limiter and recheck queue age.",
    ),
    "traffic": Rule(
        "request_rate",
        "shape_demand",
        "Queue excess work behind the last validated admission rate.",
        "Sustainable destination capacity and maximum queue age",
        "Queued work can miss its deadline.",
        "Compare unique arrivals, 429s and queue age for two windows.",
        "Revert the admission policy if queue age exceeds its budget. Preserve queued IDs.",
    ),
    "provider": Rule(
        "failed_probes",
        "isolate_provider",
        "Open a bounded circuit breaker and preserve pending work.",
        "Retry safety, probe interval and provider recovery policy",
        "A premature retry can amplify the outage.",
        "Check two independent healthy probe windows and backlog growth.",
        "Restore the previous circuit policy if probe errors increase.",
    ),
    "pipeline": Rule(
        "missed_starts",
        "restore_schedule",
        "Restore the last verified schedule before considering a bounded catch-up.",
        "Last successful schedule revision, watermark and idempotency key",
        "Overlapping batches can duplicate records.",
        "Verify two on-time starts, an advancing watermark and no duplicate IDs.",
        "Stop catch-up and restore the saved scheduler revision on overlap.",
    ),
    "schema": Rule(
        "removed_required_fields",
        "restore_contract",
        "Restore compatibility for the removed required field.",
        "Last compatible schema and consumer type contract",
        "A renamed field may have different semantics.",
        "Replay the old and new consumers. Compare IDs, types, row count, totals and output time.",
        "Revert the projection to the captured version and hold publication on a totals mismatch.",
        ("no_schema_change",),
    ),
    "sql": Rule(
        "arithmetic_errors",
        "correct_transform",
        "Review the failing arithmetic expression against the last successful transform.",
        "Exact expression, deployed query revision and expected null semantics",
        "A guard can silently alter totals.",
        "Compare null counts, boundary inputs and totals against a known-good batch.",
        "Restore the previous query and verified output if any aggregate changes unexpectedly.",
    ),
    "cloud": Rule(
        "regional_errors",
        "restore_routing",
        "Evaluate shifting affected traffic to a verified healthy destination.",
        "Peer health, spare capacity, residency approval and route snapshot",
        "Failover may overload a peer or cross a data boundary.",
        "Check destination error rates, saturation and residency before and after a canary.",
        "Restore the prior routing weights on an error or capacity regression.",
    ),
    "access": Rule(
        "expired_keys",
        "renew_binding",
        "Renew the expired identity with the same minimum permissions.",
        "Identity owner and last valid grant set",
        "Scope expansion can expose unrelated records.",
        "Confirm the authorized read and inspect denied write privileges without issuing a write.",
        "Revoke the replacement and restore a known valid binding if the grant comparison fails.",
    ),
    "capacity": Rule(
        "workers_after",
        "restore_workers",
        "Restore the last observed worker allocation.",
        "Worker health, available quota and approved cost ceiling",
        "Additional workers can overload shared storage.",
        "Compare evictions, pending work and downstream saturation over two windows.",
        "Restore the previous allocation on saturation and retain pending work.",
    ),
    "quality": Rule(
        "duplicate_events",
        "quarantine_duplicates",
        "Stage duplicate IDs separately and retain every original row.",
        "Stable business key, reconciliation policy and immutable originals",
        "Incorrect deduplication may discard legitimate updates.",
        "Reconcile input count against retained plus quarantined rows and verify distinct keys.",
        "Restore the original batch and withdraw the staged mapping if conservation fails.",
    ),
    "code": Rule(
        "version_after",
        "revert_release",
        "Review the prior working release as a rollback candidate.",
        "Deployed artifact hash and compatible state migrations",
        "A downgrade may break persisted state.",
        "Compare canary errors, output counts and schema compatibility with the clean release.",
        "Restore the recorded current artifact if the canary regresses.",
        ("no_downtime",),
    ),
}
