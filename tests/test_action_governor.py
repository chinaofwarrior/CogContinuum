"""Synthetic regressions for the trusted local host action preflight."""
import pytest

from memory_server.action_governor import (
    compile_action_context, prepare_action, preflight_action,
    claim_action, read_action_claim, reconcile_action_claim,
    execute_local_inspection, read_local_inspection)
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


def claim(store, p, result, owner="host-a", **changes):
    host = dict(reviewed_digest=result["digest"], authorized_project_id=p,
                authorized_scope=("inspect", "fixture"),
                current_source_revision="a" * 40, owner_id=owner)
    return claim_action(store, result["proposal"], **(host | changes))


def recover(store, p, result):
    return read_action_claim(store, authorized_project_id=p,
                             reviewed_digest=result["digest"])


def reconcile(store, p, result, reservation, **changes):
    host = dict(authorized_project_id=p, reviewed_digest=result["digest"],
                owner_id=reservation["owner_id"], epoch=reservation["epoch"],
                disposition="host_reported_no_effect", report_digest="c" * 64)
    return reconcile_action_claim(store, **(host | changes))


def test_durable_claim_restart_and_reconciliation(local):
    store, p, q, _, _, _, _ = local
    result = prepare(store, p)
    reserved = claim(store, p, result)
    assert reserved["status"] == "claimed_unresolved"
    assert reserved["execution"] == "not_performed"
    assert reserved["disposition"] is None
    assert recover(store, q, result) is None
    reopened = MemoryDB(store.db.db_path)
    try:
        new_store = CognitiveStore(reopened)
        row = recover(new_store, p, result)
        assert row["epoch"] == reserved["epoch"]
        assert read_action_claim(new_store, authorized_project_id=p) == row
        assert read_action_claim(new_store, authorized_project_id=q) is None
        assert "action" not in row
        assert row["disposition"] is None
        with pytest.raises(ValueError, match="consumed"):
            claim(new_store, p, result)
        different = prepare(new_store, p, {"limit": 2})
        with pytest.raises(ValueError, match="reconciliation"):
            claim(new_store, p, different)
        for changes in ({"owner_id": "host-b"}, {"epoch": row["epoch"] + 1},
                        {"authorized_project_id": q}, {"disposition": "unknown"}):
            with pytest.raises(ValueError):
                reconcile(new_store, p, result, reserved, **changes)
        assert recover(new_store, p, result)["disposition"] is None
        terminal = reconcile(new_store, p, result, reserved)
        assert terminal["disposition"] == "host_reported_no_effect"
        assert terminal["report_digest"] == "c" * 64
        with pytest.raises(ValueError):
            reconcile(new_store, p, result, reserved)
        with pytest.raises(ValueError, match="consumed"):
            claim(new_store, p, result)
        assert claim(new_store, p, different)["epoch"] > row["epoch"]
    finally:
        reopened.close()


def test_invalid_claim_rolls_back_and_preserves_caller_transaction(local):
    store, p, _, _, _, _, _ = local
    result = prepare(store, p)
    with pytest.raises(ValueError, match="scope"):
        claim(store, p, result, authorized_scope=("inspect", "other"))
    assert recover(store, p, result) is None
    conn = store.db.conn
    conn.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            claim(store, p, result)
        assert conn.in_transaction
    finally:
        conn.rollback()
    assert claim(store, p, result)["disposition"] is None


def test_stale_claim_rejected_even_after_point_in_time_preflight(local):
    store, p, _, ledger, fields, record, _ = local
    result = prepare(store, p)
    check(store, p, result)
    ledger.commit(p, expected_digest=record["digest"],
                  **(fields | {"next_action": "Different fixture"}))
    with pytest.raises(ValueError, match="changed"):
        claim(store, p, result)
    assert recover(store, p, result) is None


def test_concurrent_claims_serialize_across_connections(local):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    store, p, _, _, _, _, _ = local
    proposals = [prepare(store, p, {"limit": i}) for i in (1, 2)]
    barrier = Barrier(2, timeout=10)

    def compete(i):
        barrier.wait()
        try:
            return claim(store, p, proposals[i], owner=f"host-{i}")
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(compete, range(2)))
    assert sum(isinstance(row, dict) for row in results) == 1
    assert sum(isinstance(row, str) and "reconciliation" in row
               for row in results) == 1
    assert sum(recover(store, p, proposal) is not None
               for proposal in proposals) == 1


def inspection(store, p):
    return prepare_action(p, compile_action_context(store, p),
                          operation="inspect", resource="responsibility", arguments={})


def inspect_local(store, p, candidate, **changes):
    host = dict(reviewed_digest=candidate["digest"], authorized_project_id=p,
                authorized_scope=("inspect", "responsibility"),
                current_source_revision="a" * 40, owner_id="host-a")
    return execute_local_inspection(store, candidate["proposal"], **(host | changes))


def read_inspection(store, p, candidate):
    return read_local_inspection(store, authorized_project_id=p,
                                 reviewed_digest=candidate["digest"])


def test_local_inspection_observation_restart_and_single_use(local):
    store, p, q, ledger, fields, record, _ = local
    candidate = inspection(store, p)
    result = inspect_local(store, p, candidate)
    receipt = result["receipt"]
    assert result["execution"] == "local_inspection_observed"
    assert result["semantic_validity"] == "not_assessed"
    assert receipt["responsibility_digest"] == record["digest"]
    assert receipt["responsibility_sequence"] == record["sequence"]
    assert receipt["context_digest"] == candidate["proposal"]["context_digest"]
    assert receipt["source_revision"] == fields["source_revision"]
    assert receipt["proposal_digest"] == candidate["digest"]
    reservation = recover(store, p, candidate)
    assert reservation["epoch"] == receipt["epoch"]
    assert reservation["disposition"] == "host_reported_no_effect"
    assert reservation["report_digest"] == result["digest"]
    assert read_action_claim(store, authorized_project_id=p) is None
    assert read_inspection(store, q, candidate) is None
    with pytest.raises(ValueError, match="consumed"):
        inspect_local(store, p, candidate)
    reopened = MemoryDB(store.db.db_path)
    try:
        assert read_inspection(CognitiveStore(reopened), p, candidate) == result
    finally:
        reopened.close()
    # Historical observation remains available after a revision, but it
    # does not authorize another execution or assert current freshness.
    ledger.commit(p, expected_digest=record["digest"],
                  **(fields | {"next_action": "Different fixture"}))
    assert read_inspection(store, p, candidate) == result
    with pytest.raises(ValueError):
        inspect_local(store, p, candidate)


def test_local_inspection_rejects_unreviewed_or_unsupported_action(local):
    store, p, q, _, _, _, _ = local
    candidate = inspection(store, p)
    for changes in ({"reviewed_digest": "0" * 64},
                    {"authorized_project_id": q},
                    {"authorized_scope": ("inspect", "*")},
                    {"current_source_revision": "b" * 40}):
        with pytest.raises(ValueError):
            inspect_local(store, p, candidate, **changes)
    unsupported = prepare(store, p)
    with pytest.raises(ValueError, match="bounded"):
        inspect_local(store, p, unsupported, authorized_scope=("inspect", "fixture"))
    assert recover(store, p, candidate) is None
    assert read_inspection(store, p, candidate) is None
    assert recover(store, p, unsupported) is None
    assert inspect_local(store, p, candidate)["receipt"]["project_id"] == p


def test_local_inspection_preserves_unresolved_claim(local):
    store, p, _, _, _, _, _ = local
    other = prepare(store, p)
    claim(store, p, other)
    candidate = inspection(store, p)
    with pytest.raises(ValueError, match="reconciliation"):
        inspect_local(store, p, candidate)
    assert recover(store, p, other)["disposition"] is None
    assert recover(store, p, candidate) is None
    assert read_inspection(store, p, candidate) is None


def test_local_inspection_rollback_after_claim(local, monkeypatch):
    from memory_server import action_governor

    store, p, _, _, _, _, _ = local
    candidate = inspection(store, p)
    def fail(_conn):
        raise RuntimeError("Synthetic receipt persistence failure")

    with monkeypatch.context() as patch:
        patch.setattr(action_governor, "_inspection_schema", fail)
        with pytest.raises(RuntimeError, match="Synthetic"):
            inspect_local(store, p, candidate)
    assert recover(store, p, candidate) is None
    assert read_inspection(store, p, candidate) is None
    assert inspect_local(store, p, candidate)["execution"] == "local_inspection_observed"


@pytest.mark.parametrize("target", ["payload", "report"])
def test_local_inspection_receipt_corruption(local, target):
    store, p, _, _, _, _, _ = local
    candidate = inspection(store, p)
    inspect_local(store, p, candidate)
    conn = store.db.conn
    with conn:
        if target == "payload":
            conn.execute("UPDATE cognitive_local_inspections SET payload=? "
                         "WHERE project_id=?", ("{}", p))
        else:
            conn.execute("UPDATE cognitive_action_claims SET report_digest=? "
                         "WHERE project_id=?", ("0" * 64, p))
    with pytest.raises(ValueError, match="integrity"):
        read_inspection(store, p, candidate)
