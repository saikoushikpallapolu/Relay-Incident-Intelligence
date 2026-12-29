"""Bounded synthetic experiments. Only the server's shipment simulators supply these fixtures."""

import hashlib
import json
from .compare import ReplayResult


def shipment(cause, candidate, facts, volume, stress=False):
    sample = max(1, min(int(volume), 2000))
    n = sample + (max(1, sample // 4) if stress else 0)
    ids = list(range(n))
    assumption = "Synthetic shipment fixture. No production access or change."
    unit = "records"
    if cause == "schema":
        if facts["removed_required_fields"] != 1:
            raise ValueError
        # The fixture retains a source of truth outside the broken projection.
        original = [
            {"scan_id": i, "scanCode": ("PU", "IT", "OD", "DL")[i % 4]} for i in ids
        ]
        broken = [{"scan_id": row["scan_id"]} for row in original]
        source_by_id = {row["scan_id"]: row["scanCode"] for row in original}
        restored = [dict(row, scanCode=source_by_id[row["scan_id"]]) for row in broken]
        before = sum("scanCode" not in r for r in broken)
        after = sum(r != src for r, src in zip(restored, original))
        checks = {
            "unique_ids": len({r["scan_id"] for r in restored}) == n,
            "same_rows": original == restored,
            "compatible_types": all(
                type(r["scan_id"]) is int and isinstance(r["scanCode"], str)
                for r in restored
            ),
        }
        detail = "Rebuild the required scan code by ID from preserved source rows. Both consumer projections must retain every original value."
    elif cause == "quality":
        extra = min(2000, int(facts["duplicate_events"]))
        batch = ids + [i % n for i in range(extra)]
        accepted = set()
        quarantine = []
        for i in batch:
            if i in accepted:
                quarantine.append(i)
            else:
                accepted.add(i)
        before = len(batch) - len(set(batch))
        after = len(accepted) - len(set(accepted))
        checks = {
            "conservation": len(accepted) + len(quarantine) == len(batch),
            "unique_keys": accepted == set(ids),
            "isolated": len(quarantine) == extra,
        }
        detail = "Repeated IDs are exact duplicates in this fixture. Quarantine repeats and reconcile every original."
        n = len(batch)
    elif cause == "pipeline":
        jobs = min(2000, int(facts["queued_jobs"]))
        watermark = int(facts["missed_starts"])
        n = jobs + (max(1, jobs // 4) if stress else 0)
        expected = list(range(watermark + 1, watermark + n + 1))
        completed = set()
        for job in expected + expected:
            completed.add(job)
        before = n
        after = len(set(expected) - completed)
        checks = {
            "watermark": max(completed, default=0) == watermark + n,
            "no_duplicates": len(completed) == n,
        }
        detail = "Replay queued jobs twice using a unique job key and advance the last successful watermark."
        unit = "jobs"
    elif cause == "sql":
        errors = min(n, int(facts["arithmetic_errors"]))
        rows = [(i, 0 if i < errors else 2) for i in ids]
        corrected = [a / b if b else None for a, b in rows]
        before = sum(b == 0 for _, b in rows)
        after = sum(b != 0 and value != a / b for (a, b), value in zip(rows, corrected))
        checks = {
            "nulls": corrected.count(None) == before,
            "preserved": len(corrected) == n,
        }
        detail = "Boundary test only. Division by zero returns null. The actual query and intended null policy still need confirmation."
    elif cause == "access":
        n = min(2000, int(facts["denied_requests"]))
        if stress:
            n += max(1, n // 4)
        expected = {"read:scans"}

        def allowed(expired, scope):
            return not expired and scope in expected

        before = sum(
            not allowed(facts["expired_keys"] > 0, "read:scans") for _ in range(n)
        )
        after = sum(not allowed(False, "read:scans") for _ in range(n))
        checks = {
            "write_denied": not allowed(False, "write:scans"),
            "other_data_denied": not allowed(False, "read:orders"),
        }
        detail = "Simulate renewing a read-only grant. No credentials are issued. Verify actual identity ownership separately."
        unit = "requests"
    elif cause == "code":
        old, new = facts["version_before"], facts["version_after"]

        # A canary with a decoder that expects a missing field on the new version.
        def decode(v):
            failures = 0
            for i in ids:
                row = {"scan_id": i}
                failures += row.get("new_id" if v == new else "scan_id") != i
            return failures

        before, after = decode(new), decode(old)
        checks = {"distinct_versions": old != new, "clean_canary": after == 0}
        detail = f"Canary model of a decoder regression on release {new:g}. Test release {old:g} against the same IDs. Actual artifact compatibility remains unverified."
    elif cause in ("cloud", "provider", "traffic", "capacity"):
        unit = "requests"
        if cause == "cloud":
            n = min(2000, int(facts["regional_errors"]))
            if stress:
                n += max(1, n // 4)
            before = n
            spare = 600
            after = max(0, n - spare)
            detail = "Route failed requests to a synthetic peer with 600 spare slots. Real peer capacity and residency approval are unknown."
        elif cause == "provider":
            total = int(facts["total_probes"])
            failed = int(facts["failed_probes"])
            if not 0 < failed <= total:
                raise ValueError
            before = sum(i % total < failed for i in ids)
            # Open breaker on first failure. Release only after two successful probes.
            pending = 0
            healthy = 0
            for i in ids:
                healthy = healthy + 1 if i >= failed + (2 if stress else 0) else 0
                pending = 0 if healthy >= 2 else pending + 1
            after = pending
            detail = "Hold requests until two consecutive healthy probes. The provider is assumed to recover after the initial failure window."
        elif cause == "traffic":
            n = min(1000000, int(facts["request_rate"]))
            cap = int(facts["baseline_request_rate"])
            if stress:
                n += max(1, n // 4)
            before = max(0, n - cap)
            after = max(0, before - cap)
            detail = "Spread one burst across two windows at the observed baseline rate. Sustained excess traffic still needs capacity."
        else:
            n = int(facts["pending_tasks"])
            if stress:
                n += max(1, n // 4)
            before = max(0, n - int(facts["workers_after"]) * 30)
            after = max(0, n - int(facts["workers_before"]) * 30)
            unit = "tasks"
            detail = "Compare previous and current allocations at 30 tasks per worker per window. Confirm cost and storage capacity separately."
        checks = {
            "within_capacity": after == 0,
            "improvement": 0 <= after < before <= n,
        }
    else:
        raise ValueError
    checks.update(reproduced=before > 0, resolved=after == 0)
    digest = hashlib.sha256(
        json.dumps([cause, facts, volume, n, stress], sort_keys=True).encode()
    ).hexdigest()
    passed = all(checks.values())
    return ReplayResult(
        candidate_id=candidate,
        fixture=f"shipment-{cause}-v1",
        fixture_hash=digest,
        input_hash=hashlib.sha256((digest + candidate).encode()).hexdigest(),
        window=f"{n} {unit}",
        baseline={"tested": n, "unresolved": before},
        candidate={"tested": n, "unresolved": after},
        limitations=[assumption, detail],
        invariants=checks,
        result="passed" if passed else "failed",
        reason=detail
        if passed
        else "Failed checks: " + ", ".join(k for k, v in checks.items() if not v),
    )
