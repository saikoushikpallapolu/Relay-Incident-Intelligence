"""Versioned, scoped adapters for external observation snapshots."""

import hashlib
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..contracts import TOOLS, Alert, Bundle, ToolResponse, project


def tag(value):
    return hashlib.sha256(value.encode()).hexdigest()[:24]


class SourceMapping(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    tenant: str = Field(min_length=1, max_length=128)
    component: str = Field(min_length=1, max_length=128)
    run: str = Field(min_length=1, max_length=128)
    revision: str = Field(min_length=1, max_length=128)
    sources: dict[str, str] = Field(min_length=1, max_length=32)
    window_minutes: int = Field(30, ge=1, le=1440)


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[2]
    mapping: SourceMapping
    observed_at: str = Field(max_length=50)
    records: list[dict] = Field(max_length=128)


class ScopedBundle(Bundle):
    inventory: dict
    scope: dict
    audit: list[dict] = Field(default_factory=list)

    async def read(self, tool, alert):
        start = time.monotonic()
        outcome = "denied"
        try:
            if self.alert != alert:
                raise PermissionError()
            state = self.inventory.get(tool, {}).get("state")
            if state == "denied":
                raise PermissionError()
            if state == "timeout":
                outcome = "timeout"
                raise TimeoutError()
            if state in ("incomplete", "error"):
                outcome = state
                raise ValueError("incomplete observation")
            response = await super().read(tool, alert)
            outcome = response.availability
            return response
        except LookupError:
            outcome = self.inventory.get(tool, {}).get("state", "missing")
            raise
        finally:
            self.audit.append(
                dict(
                    tool=tool,
                    method="snapshot.read",
                    operation="read",
                    status=outcome,
                    at=datetime.now(UTC).isoformat(),
                    scope=self.scope,
                    source=self.inventory.get(tool, {}).get("source"),
                    outcome=outcome,
                    duration_ms=round((time.monotonic() - start) * 1000, 3),
                    redacted=True,
                    evidence_ids=[],
                )
            )


def instant(value):
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("missing timezone")
    return dt.astimezone(UTC)


def measurement(tool, values):
    aliases = {key: (key, 1) for key in TOOLS[tool]}
    if tool == "get_metrics":
        aliases.update(
            lag_ms=("lag_min", 60000),
            lag_seconds=("lag_min", 60),
            lag_s=("lag_min", 60),
            affected_rows=("affected_updates", 1),
        )
    if tool == "get_api_responses":
        for key in ("status", "status_code", "http_status", "http.status_code"):
            aliases[key] = ("status_code", 1)
    if tool == "get_api_metrics":
        aliases.update(requests_per_second=("request_rate", 1), rps=("request_rate", 1))
    clean, fields, unknown = {}, {}, []
    if not isinstance(values, dict) or len(values) > 64:
        raise ValueError("invalid fields")
    for key, value in values.items():
        if key not in aliases:
            if key in ("lag", "latency", "duration", "rate"):
                raise ValueError("ambiguous units")
            unknown.append(tag(key))
            continue
        name, scale = aliases[key]
        if (
            name == "status_code"
            and isinstance(value, str)
            and re.fullmatch("[1-5][0-9]{2}", value)
        ):
            value = int(value)
        if type(value) not in (int, float) or not 0 <= value <= 1e12:
            raise ValueError("invalid number")
        if name == "status_code" and (type(value) != int or not 100 <= value <= 599):
            raise ValueError("invalid status")
        value = value / scale if scale != 1 else value
        if name in clean and value != clean[name]:
            raise ValueError("conflicting alias")
        clean[name] = value
        fields[key] = name
    result = project(tool, clean)
    if not result:
        raise ValueError("no usable measurement")
    return clean if tool == "get_recent_errors" else result, fields, unknown[:8]


async def normalize_incident(raw: dict, mapping: SourceMapping) -> ScopedBundle:
    mapping = SourceMapping.model_validate(mapping)
    observed = instant(raw["observed_at"])
    if not 2 <= observed.year <= 9998:
        raise ValueError("invalid time range")
    if set(mapping.sources) - TOOLS.keys() or any(
        not s or len(s) > 128 for s in mapping.sources.values()
    ):
        raise ValueError("unknown source")
    scope = {
        k: tag(getattr(mapping, k)) for k in ("tenant", "component", "run", "revision")
    }
    alert = Alert(
        alert_id="ext-" + tag(str(scope) + observed.isoformat()),
        site="EXT",
        component="ext-" + scope["component"],
        run=scope["run"],
        signal="unknown",
        observed_at=observed,
        window_minutes=mapping.window_minutes,
    )
    inventory = {
        k: dict(source=tag(s), state="missing") for k, s in mapping.sources.items()
    }
    observations = {}
    seen = set()
    records = raw["records"]
    if len(records) > 128:
        raise ValueError("too many records")
    for row in records:
        tool = row.get("tool")
        if (
            not isinstance(tool, str)
            or tool not in inventory
            or row.get("source_id") != mapping.sources[tool]
        ):
            continue
        if any(row.get(k) != getattr(mapping, k) for k in scope):
            continue
        info = inventory[tool]
        try:
            event = instant(row.get("event_time", row.get("timestamp")))
            if "timestamp" in row and instant(row["timestamp"]) != event:
                raise ValueError("conflicting alias")
            if (
                not observed - timedelta(minutes=mapping.window_minutes)
                <= event
                <= observed
            ):
                continue
            if tool in seen:
                raise ValueError("ambiguous observations")
            seen.add(tool)
            state = row.get("availability", "available")
            if state not in ("available", "denied", "timeout", "missing", "error"):
                raise ValueError("invalid availability")
            info["state"] = state
            if state != "available":
                continue
            captured = instant(row.get("captured_at"))
            if not event <= captured <= observed + timedelta(minutes=1):
                raise ValueError("invalid collection time")
            uncertainty = row.get("clock_uncertainty_ms", 0)
            if type(uncertainty) not in (int, float) or not 0 <= uncertainty <= 60000:
                raise ValueError("invalid uncertainty")
            if (
                row.get("coverage", "complete") != "complete"
                or row.get("freshness", "fresh") != "fresh"
            ):
                raise ValueError("incomplete or stale")
            data, fields, unknown = measurement(tool, row.get("data", {}))
            info.update(
                fields=fields,
                unknown_fields=unknown,
                delay_ms=(captured - event).total_seconds() * 1000,
                clock_uncertainty_ms=uncertainty,
                kind="http" if tool == "get_api_responses" else "metrics",
            )
            observations[tool] = ToolResponse(
                source_ref=info["source"],
                component=alert.component,
                run=alert.run,
                time_window=alert.window,
                event_time=event,
                captured_at=captured,
                data=data,
                provenance=dict(site=alert.site, clock_uncertainty_ms=uncertainty),
            )
        except (ValueError, TypeError, OverflowError) as exc:
            seen.add(tool)
            observations.pop(tool, None)
            reason = str(exc)
            info.update(
                state="incomplete",
                reason=reason
                if reason
                in (
                    "missing timezone",
                    "ambiguous units",
                    "conflicting alias",
                    "ambiguous observations",
                    "invalid collection time",
                    "incomplete or stale",
                    "missing timestamp",
                )
                else "invalid measurement",
            )
    return ScopedBundle(
        alert=alert, observations=observations, scope=scope, inventory=inventory
    )
