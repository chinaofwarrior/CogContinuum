"""Synthetic regressions for the trusted local host action preflight."""
import pytest

from memory_server.action_governor import (
    compile_action_context, prepare_action, preflight_action)
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB
from memory_server.responsibility import ResponsibilityLedger


def ref(asset):
    return "cognitive:{asset_id}@{revision}:{digest}".format(**asset)


@pytest.fixture
def local(tmp_path):
    db = MemoryDB(str(tmp_path / "governor.db"))
    p = db.create_project("synthetic-one")["id"]
    q = db.create_project("synthetic-two")["id"]
    store = CognitiveStore(db)
    asset = store.put(p, "method", "method", "Inspect fixture",
                      "Synthetic rationale", ["synthetic-evidence"])
    ledger = ResponsibilityLedger(store)
    fields = dict(task_id="task-a", goal="Synthetic goal",
                  next_action="Inspect fixture", blockers=[],
                  source_revision="a" * 40, cognitive_refs=[ref(asset)])
    record = ledger.commit(p, expected_digest=None, **fields)
    try:
        yield store, p, q, ledger, fields, record, asset
    finally:
        db.close()


def prepare(store, p, args=None):
    return prepare_action(p, compile_action_context(store, p),
                          operation="inspect", resource="fixture",
                          arguments={"limit": 1} if args is None else args)


def check(store, p, result, **changes):
    host = dict(reviewed_digest=result["digest"], authorized_project_id=p,
                authorized_scope=("inspect", "fixture"),
                current_source_revision="a" * 40)
    return preflight_action(store, result["proposal"], **(host | changes))


def test_exact_host_review_and_detached_arguments(local):
    store, p, _, _, _, _, _ = local
    args = {"items": [1]}
    result = prepare(store, p, args)
    args["items"].append(2)
    assert prepare(store, p, {"items": [1]}) == result
    verified = check(store, p, result)
    assert verified["action"]["arguments"] == {"items": [1]}
    assert verified["status"] == "preflight_verified"
    assert verified["semantic_validity"] == "not_assessed"
    assert verified["execution"] == "not_performed"
    verified["action"]["arguments"]["items"].append(3)
    assert check(store, p, result)["action"]["arguments"] == {"items": [1]}


@pytest.mark.parametrize("change", ["pin", "project", "scope", "source", "arguments"])
def test_independent_authority_and_tampering(local, change):
    store, p, q, _, _, _, _ = local
    result = prepare(store, p)
    changes = {}
    if change == "pin":
        changes["reviewed_digest"] = "0" * 64
    elif change == "project":
        changes["authorized_project_id"] = q
    elif change == "scope":
        changes["authorized_scope"] = ("inspect", "*")
    elif change == "source":
        changes["current_source_revision"] = "b" * 40
    else:
        result["proposal"]["action"]["arguments"]["limit"] = 2
    with pytest.raises(ValueError):
        check(store, p, result, **changes)


@pytest.mark.parametrize("change", ["responsibility", "constraint", "revision", "challenge"])
def test_state_changes_invalidate_review(local, change):
    store, p, _, ledger, fields, record, asset = local
    result = prepare(store, p)
    if change == "responsibility":
        ledger.commit(p, expected_digest=record["digest"],
                      **(fields | {"next_action": "Different fixture"}))
    elif change == "constraint":
        store.put(p, "rule", "constraint", "New rule", "Synthetic rationale", ["external"])
    elif change == "revision":
        store.put(p, "method", "method", "Revised method", "Synthetic rationale",
                  ["external"], expected_revision=1)
    else:
        store.put(p, "counter", "counterexample", "Synthetic counterexample",
                  "Synthetic rationale", [ref(asset)])
    with pytest.raises(ValueError):
        check(store, p, result)


def test_review_pin_cannot_override_current_challenge(local):
    store, p, _, _, _, _, asset = local
    store.put(p, "counter", "counterexample", "Synthetic counterexample",
              "Synthetic rationale", [ref(asset)])
    result = prepare(store, p)
    with pytest.raises(ValueError, match="conflict|dependency"):
        check(store, p, result)


def test_context_digest_and_json_boundary(local):
    store, p, _, _, _, _, _ = local
    context = compile_action_context(store, p)
    context["serialized_context"] += " "
    with pytest.raises(ValueError, match="digest"):
        prepare_action(p, context, operation="inspect", resource="fixture", arguments={})
    for args in ({1: "invalid"}, {"bad": float("nan")}, {"bad": "x" * 65536}):
        with pytest.raises(ValueError):
            prepare(store, p, args)
