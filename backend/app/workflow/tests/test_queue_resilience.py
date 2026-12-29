"""Verify measured stress failures and the minimax rule separately."""

import asyncio
import math

from backend.app.workflow import investigate
from backend.app.workflow.remediation import stress
from backend.app.workflow.remediation.routes import plan_offline
from backend.app.workflow.replay import Load, ReplayRequest, compare
from backend.app.workflow.scenarios import simulate


def test_normal_speed_cannot_override_a_failed_stress_scenario():
    bundle = simulate("quota")
    report = asyncio.run(investigate(bundle.alert, bundle))
    result, markdown, _ = plan_offline(report)
    package = result["package"]
    study = package["stress_study"]
    rows = {row["candidate_id"]: row for row in study["options"]}
    candidates = {row["candidate_id"]: row for row in package["candidates"]}
    fast, paced = rows["quota-fast-paced"], rows["quota-paced"]
    assert study["complete"] and study["eligible_count"] == 1
    assert fast["trials"]["normal"]["status"] == "passed"
    assert fast["trials"]["normal"]["drain_s"] < paced["trials"]["normal"]["drain_s"]
    assert fast["trials"]["dip"]["status"] == "failed"
    assert "headroom" in fast["trials"]["dip"]["failed_checks"]
    assert (
        fast["trials"]["dip"]["fixture_hash"] == paced["trials"]["dip"]["fixture_hash"]
    )
    assert fast["worst_regret_s"] is None and paced["worst_regret_s"] > 0
    assert package["selected_candidate_id"] == "quota-paced"
    assert not candidates["quota-fast-paced"]["verified"]
    assert (
        candidates["quota-fast-paced"]["safety"]["checks"]["safety"]["code"]
        == "REQUIRED_STRESS_FAILED"
    )
    assert len(paced["probes"]) == stress.SEARCH_STEPS
    assert any(probe["outcome"]["status"] == "passed" for probe in paced["probes"])
    assert any(probe["outcome"]["status"] == "failed" for probe in paced["probes"])
    assert (
        "Tested operating conditions" in markdown
        and "maximum clearance regret" in markdown
    )


def options():
    load = Load(arrivals=10, worker_capacity=32, quota=5, initial_backlog=50)
    return [
        stress.QueueOption(req, compare(req), True)
        for req in (
            ReplayRequest(
                fixture="queue-v1",
                candidate_id="normal-fast",
                load=load,
                quota=32,
                admission_limit=25,
            ),
            ReplayRequest(
                fixture="queue-v1",
                candidate_id="steadier",
                load=load,
                quota=32,
                admission_limit=20,
            ),
        )
    ]


def test_minimax_uses_worst_difference_from_each_scenarios_best(monkeypatch):
    def modeled(request, case, deadline):
        if case.id == "boundary":
            return stress.Trial(status="passed", drain_s=10)
        time = (
            29
            if request.candidate_id == "normal-fast" and case.id == "both"
            else 4
            if request.candidate_id == "normal-fast"
            else 8
        )
        return stress.Trial(status="passed", drain_s=time)

    monkeypatch.setattr(stress, "_run", modeled)
    study = stress.study_queue(options(), math.inf)
    assert study and study.complete and study.eligible_count == 2
    scores = {row.candidate_id: row.worst_regret_s for row in study.options}
    assert scores["normal-fast"] == 21
    assert scores["steadier"] == 4
    assert min(scores, key=scores.get) == "steadier"


def test_expired_budget_has_no_ranked_option():
    study = stress.study_queue(options(), 0)
    assert study and not study.complete and study.eligible_count == 0
    assert all(row.worst_regret_s is None for row in study.options)
    assert all(row.trials["dip"].status == "unavailable" for row in study.options)
