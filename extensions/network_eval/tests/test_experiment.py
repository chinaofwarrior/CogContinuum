import json
import re

import pytest

from cogcontinuum_network_eval.experiment import prepare_synthetic_experiment, run_comparison
from memory_server.cognitive_replay import prepare_replay_disclosure
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB


def fake_model(wire):
    # Deterministic test double reads only the actual wire, not the oracle.
    messages = json.loads(wire)
    prompt = json.loads(messages[-1]["content"])
    assets = []
    if len(messages) == 2:
        data = json.loads(messages[0]["content"])
        assets = data["constraints"] + data["context"]
    text = " ".join(item["statement"] for item in assets)
    tag = re.search(r"tag-\d+", prompt["question"]).group()
    mapping = dict(re.findall(r"(tag-\d+)=(class-\d+)", text))
    routes = dict(re.findall(r"(class-\d+)=(station-\d+)", text))
    destination = routes.get(mapping.get(tag))
    choice = next((key for key, value in prompt["options"].items() if value == destination), "C")
    decision = ("abstain" if choice == "C" else
                "revise" if prompt["case_id"] == "c" else "apply")
    return json.dumps({"case_id": prompt["case_id"], "choice": choice,
                       "decision": decision, "citations": []})


def test_signed_joint_fixture_and_durable_same_format_comparison(tmp_path):
    plan, receipt = prepare_synthetic_experiment()
    assert receipt["contributing_subjects"] == 2
    assert receipt["signed_events_applied"] == 3
    assert receipt["historical_revision_restored"]
    assert prepare_synthetic_experiment()[0]["expected_plan_digest"] == plan["expected_plan_digest"]
    db = MemoryDB(str(tmp_path / "research.db"))
    try:
        project = db.create_project("synthetic-evaluation")["id"]
        store = CognitiveStore(db)
        pin = plan["expected_plan_digest"]
        authority = {"authorized_project_id": project, "current_source_revision": "a"*40,
                     "authorization_id": "1"*64, "destination_digest": "2"*64}
        grant = dict(authority, approved_disclosure_digest=prepare_replay_disclosure(pin, **authority))
        calls = []
        def execute(wire):
            calls.append(wire)
            return fake_model(wire)
        with pytest.raises(ValueError):
            run_comparison(plan, approved_plan_digest="0"*64, execute=execute,
                           store=store, disclosure=grant)
        assert calls == []
        report = run_comparison(plan, approved_plan_digest=pin, execute=execute,
                                store=store, disclosure=grant)
        assert len(calls) == 12
        metrics = report["report"]["comparisons"]["structure"]["overall"]["metrics"]["answer_decision"]
        assert metrics["baseline_passed"] == 1
        assert metrics["inherited_passed"] == 4
        assert metrics["delta_rate"] == 0.75
        assert report["token_and_money_cost"] == "not_measured"
        assert all(row["attempts"] == 4 for row in report["resources"].values())
        with pytest.raises(ValueError, match="consumed"):
            run_comparison(plan, approved_plan_digest=pin, execute=execute,
                           store=store, disclosure=grant)
        assert len(calls) == 12
        # Another independently approved destination can receive the same plan.
        authority.update(authorization_id="3"*64, destination_digest="4"*64)
        grant2 = dict(authority, approved_disclosure_digest=prepare_replay_disclosure(pin, **authority))
        run_comparison(plan, approved_plan_digest=pin, execute=execute,
                       store=store, disclosure=grant2)
        assert len(calls) == 24
    finally:
        db.close()
