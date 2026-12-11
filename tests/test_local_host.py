"""Synthetic host integration; no network, private data or live model calls."""
import hashlib
import json

import pytest

from memory_server.acceptance import (
    STAGES, EVIDENCE_KINDS, prepare_acceptance_receipt, record_acceptance,
    read_acceptance,
)
from memory_server.action_governor import (
    claim_action, compile_action_context, execute_local_inspection,
    prepare_action, read_local_inspection,
)
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB
from memory_server.local_host import prepare_local_turn, propose_local_turn
from memory_server.responsibility import ResponsibilityLedger


@pytest.fixture
def local(tmp_path):
    db = MemoryDB(str(tmp_path / "host.db"))
    store = CognitiveStore(db)
    p = db.create_project("synthetic-host")["id"]
    q = db.create_project("synthetic-peer")["id"]
    ledger = ResponsibilityLedger(store)
    def establish(project, goal):
        asset = store.put(project, "method", "method", "Fixture method",
                          "Fixture rationale", ["fixture-evidence"])
        fields = dict(task_id="fixture", goal=goal, next_action="Inspect",
                      blockers=[], source_revision="a"*40,
                      cognitive_refs=["cognitive:{asset_id}@{revision}:{digest}".format(**asset)])
        return fields, ledger.commit(project, expected_digest=None, **fields)
    fields, record = establish(p, "Fixture goal")
    establish(q, "Peer goal")
    try:
        yield store, p, q, ledger, fields, record
    finally:
        db.close()


def prepare(store, p):
    return prepare_local_turn(store, authorized_project_id=p,
                              current_source_revision="a"*40)


def propose(store, p, turn, adapter):
    return propose_local_turn(
        store, authorized_project_id=p, current_source_revision="a"*40,
        approved_wire_digest=turn["wire_digest"], adapter=adapter)


def authority(p, item):
    return dict(reviewed_digest=item["digest"], authorized_project_id=p,
                authorized_scope=("inspect", "responsibility"),
                current_source_revision="a"*40, owner_id="synthetic-host")


def accept_first(store, p):
    context = compile_action_context(store, p)
    item = prepare_acceptance_receipt(
        p, context, stage=STAGES[0], evidence_kind=EVIDENCE_KINDS[0],
        artifact_digest="b"*64, producer_id="synthetic-producer",
        reviewer_id="synthetic-reviewer", previous_digest=None)
    record_acceptance(store, item["receipt"], authorized_project_id=p,
                      authorized_reviewer_id="synthetic-reviewer",
                      reviewed_digest=item["digest"],
                      verified_artifact_digest="b"*64,
                      current_source_revision="a"*40)


def test_host_to_governor_and_restart(local):
    store, p, q, *_ = local
    accept_first(store, p)
    turn = prepare(store, p)
    assert turn["status"] == "ready"
    assert turn["acceptance_stage"] == STAGES[0]
    assert turn["wire_digest"] == hashlib.sha256(turn["wire"].encode()).hexdigest()
    payload = json.loads(json.loads(turn["wire"])[0]["content"])
    assert payload["acceptance"]["evidence_status"] == "host_attested"
    assert payload["context"]["responsibility"]["goal"] == "Fixture goal"
    assert "Peer goal" not in turn["wire"]
    calls = []
    def adapter(wire):
        calls.append(wire)
        return "inspect"
    item = propose(store, p, turn, adapter)
    assert calls == [turn["wire"]]
    assert item["status"] == "proposal_only"
    assert item["execution"] == "not_performed"
    assert read_local_inspection(store, authorized_project_id=p,
                                 reviewed_digest=item["digest"]) is None
    with pytest.raises(ValueError):
        execute_local_inspection(store, item["proposal"],
                                 **(authority(p, item) | {"reviewed_digest": "0"*64}))
    observed = execute_local_inspection(store, item["proposal"], **authority(p, item))
    assert observed["execution"] == "local_inspection_observed"
    assert read_acceptance(store, authorized_project_id=p,
                           current_source_revision="a"*40)["stage"] == STAGES[0]
    reopened = MemoryDB(store.db.db_path)
    try:
        restored = CognitiveStore(reopened)
        blocked = prepare(restored, p)
        assert blocked["status"] == "inspection_already_consumed"
        assert "wire" not in blocked
        with pytest.raises(ValueError):
            propose(restored, p, turn, adapter)
        assert calls == [turn["wire"]]
        assert read_local_inspection(restored, authorized_project_id=p,
                                     reviewed_digest=item["digest"]) == observed
        assert prepare(restored, q)["status"] == "ready"
    finally:
        reopened.close()


def test_wrong_project_or_stale_acceptance_does_not_disclose(local):
    store, p, q, *_ = local
    turn = prepare(store, p)
    calls = []
    def adapter(wire):
        calls.append(wire)
        return "inspect"
    with pytest.raises(ValueError):
        propose(store, q, turn, adapter)
    accept_first(store, p)
    with pytest.raises(ValueError):
        propose(store, p, turn, adapter)
    assert calls == []


def test_responsibility_changes_during_inference(local):
    store, p, _, ledger, fields, record = local
    turn = prepare(store, p)
    def adapter(_wire):
        ledger.commit(p, expected_digest=record["digest"],
                      **(fields | {"next_action": "Review revision"}))
        return "inspect"
    with pytest.raises(ValueError, match="changed during inference"):
        propose(store, p, turn, adapter)
    assert prepare(store, p)["wire_digest"] != turn["wire_digest"]


def test_unresolved_claim_blocks_dispatch(local):
    store, p, *_ = local
    turn = prepare(store, p)
    item = prepare_action(p, compile_action_context(store, p),
                          operation="inspect", resource="responsibility", arguments={})
    claim_action(store, item["proposal"], **authority(p, item))
    blocked = prepare(store, p)
    assert blocked["status"] == "reconciliation_required"
    assert "wire" not in blocked
    def forbidden(_wire):
        pytest.fail("Blocked host called adapter")
    with pytest.raises(ValueError):
        propose(store, p, turn, forbidden)


@pytest.mark.parametrize("answer", ["accept", '{"operation":"shell"}', {"operation":"inspect"}, None])
def test_model_cannot_expand_scope_or_accept(local, answer):
    store, p, *_ = local
    with pytest.raises(ValueError, match="Unsupported"):
        propose(store, p, prepare(store, p), lambda _wire: answer)
    assert read_acceptance(store, authorized_project_id=p,
                           current_source_revision="a"*40)["stage"] is None


@pytest.mark.parametrize("failure", [False, True])
def test_stop_and_adapter_failure_consume_disclosure(local, failure):
    store, p, q, *_ = local
    turn = prepare(store, p)
    calls = []
    def adapter(wire):
        calls.append(wire)
        if failure:
            raise RuntimeError("synthetic private transport detail")
        return "stop"
    if failure:
        with pytest.raises(RuntimeError, match="^Local host adapter failed$"):
            propose(store, p, turn, adapter)
    else:
        stopped = propose(store, p, turn, adapter)
        assert stopped["status"] == "no_proposal"
        assert stopped["acceptance_stage"] is None
    reopened = MemoryDB(store.db.db_path)
    try:
        restored = CognitiveStore(reopened)
        blocked = prepare(restored, p)
        assert blocked["status"] == "disclosure_already_consumed"
        assert "wire" not in blocked and "wire_digest" not in blocked
        with pytest.raises(ValueError):
            propose(restored, p, turn, adapter)
        assert calls == [turn["wire"]]
        assert prepare(restored, q)["status"] == "ready"
        rows = reopened.conn.execute("SELECT * FROM cognitive_host_disclosures").fetchall()
        assert [dict(row) for row in rows] == [
            {"project_id": p, "wire_digest": turn["wire_digest"]}]
    finally:
        reopened.close()
    assert read_acceptance(store, authorized_project_id=p,
                           current_source_revision="a"*40)["stage"] is None


def test_concurrent_disclosure_consumption(local):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    store, p, *_ = local
    turn = prepare(store, p)
    barrier = Barrier(2, timeout=10)
    calls = []
    def adapter(wire):
        calls.append(wire)
        return "stop"
    def compete(_):
        barrier.wait()
        try:
            return propose(store, p, turn, adapter)["status"]
        except ValueError:
            return "blocked"
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(compete, range(2)))
    assert sorted(results) == ["blocked", "no_proposal"]
    assert calls == [turn["wire"]]


def test_changed_wire_requires_new_review(local):
    store, p, *_ = local
    turn = prepare(store, p)
    assert propose(store, p, turn, lambda _: "stop")["status"] == "no_proposal"
    accept_first(store, p)
    fresh = prepare(store, p)
    assert fresh["status"] == "ready"
    assert fresh["wire_digest"] != turn["wire_digest"]
    calls = []
    def adapter(wire):
        calls.append(wire)
        return "stop"
    with pytest.raises(ValueError):
        propose(store, p, turn, adapter)
    assert calls == []
    assert prepare(store, p) == fresh
    assert propose(store, p, fresh, adapter)["status"] == "no_proposal"
    assert calls == [fresh["wire"]]


def test_disclosure_write_failure_prevents_adapter_call(local):
    import sqlite3

    store, p, *_ = local
    turn = prepare(store, p)
    with store.db.conn:
        store.db.conn.execute("""
            CREATE TRIGGER reject_host_disclosure BEFORE INSERT
            ON cognitive_host_disclosures
            BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END
        """)
    def forbidden(_):
        pytest.fail("Adapter called without durable authorization consumption")
    with pytest.raises(sqlite3.IntegrityError):
        propose(store, p, turn, forbidden)
    assert prepare(store, p) == turn
    assert not store.db.conn.in_transaction
    with store.db.conn:
        store.db.conn.execute("DROP TRIGGER reject_host_disclosure")
    assert propose(store, p, turn, lambda _: "stop")["status"] == "no_proposal"


def scoped_prepare(store, p, grant, destination):
    return prepare_local_turn(store, authorized_project_id=p,
                              current_source_revision="a"*40,
                              authorization_id=grant, destination_digest=destination)


def scoped_propose(store, p, turn, grant, destination, adapter):
    return propose_local_turn(
        store, authorized_project_id=p, current_source_revision="a"*40,
        approved_wire_digest=turn["wire_digest"], adapter=adapter,
        authorization_id=grant, destination_digest=destination,
        approved_disclosure_digest=turn["disclosure_digest"])


def test_scoped_disclosure_allows_independently_reviewed_destinations(local):
    store, p, *_ = local
    a = scoped_prepare(store, p, "1"*64, "a"*64)
    b = scoped_prepare(store, p, "2"*64, "b"*64)
    assert a["wire"] == b["wire"]
    assert a["disclosure_digest"] != b["disclosure_digest"]
    calls = []
    def adapter(wire):
        calls.append(wire)
        return "stop"
    assert scoped_propose(store, p, a, "1"*64, "a"*64, adapter)["status"] == "no_proposal"
    assert prepare(store, p)["status"] == "disclosure_already_consumed"
    assert scoped_propose(store, p, b, "2"*64, "b"*64, adapter)["status"] == "no_proposal"
    assert calls == [a["wire"], b["wire"]]
    reopened = MemoryDB(store.db.db_path)
    try:
        restored = CognitiveStore(reopened)
        assert scoped_prepare(restored, p, "1"*64, "b"*64)["status"] == "disclosure_already_consumed"
        assert scoped_prepare(restored, p, "2"*64, "b"*64)["status"] == "disclosure_already_consumed"
        rows = reopened.conn.execute(
            "SELECT * FROM cognitive_host_disclosure_grants WHERE project_id=? ORDER BY authorization_id",
            (p,)).fetchall()
        assert [dict(row) for row in rows] == [
            {"project_id": p, "authorization_id": "1"*64, "disclosure_digest": a["disclosure_digest"]},
            {"project_id": p, "authorization_id": "2"*64, "disclosure_digest": b["disclosure_digest"]},
        ]
    finally:
        reopened.close()


def test_scoped_disclosure_rejects_changed_destination_and_authority(local):
    store, p, q, *_ = local
    turn = scoped_prepare(store, p, "1"*64, "a"*64)
    def forbidden(_):
        pytest.fail("Unapproved disclosure")
    for project, grant, destination in [(p, "1"*64, "b"*64),
                                       (p, "2"*64, "a"*64),
                                       (q, "1"*64, "a"*64)]:
        with pytest.raises(ValueError):
            scoped_propose(store, project, turn, grant, destination, forbidden)
    with pytest.raises(ValueError):
        propose_local_turn(store, authorized_project_id=p,
                           current_source_revision="a"*40,
                           approved_wire_digest=turn["wire_digest"],
                           adapter=forbidden, authorization_id="1"*64,
                           destination_digest="a"*64)
    with pytest.raises(ValueError):
        scoped_prepare(store, p, "1"*64, None)
    assert scoped_prepare(store, p, "1"*64, "a"*64) == turn
    assert scoped_propose(store, p, turn, "1"*64, "a"*64, lambda _: "stop")["status"] == "no_proposal"


def test_scoped_grant_survives_wire_change_and_legacy_history(local):
    store, p, *_ = local
    legacy = prepare(store, p)
    assert propose(store, p, legacy, lambda _: "stop")["status"] == "no_proposal"
    a = scoped_prepare(store, p, "1"*64, "a"*64)
    assert a["wire_digest"] == legacy["wire_digest"]
    assert scoped_propose(store, p, a, "1"*64, "a"*64, lambda _: "stop")["status"] == "no_proposal"
    accept_first(store, p)
    assert scoped_prepare(store, p, "1"*64, "a"*64)["status"] == "disclosure_already_consumed"
    b = scoped_prepare(store, p, "2"*64, "a"*64)
    assert b["wire_digest"] != a["wire_digest"]
    assert scoped_propose(store, p, b, "2"*64, "a"*64, lambda _: "stop")["status"] == "no_proposal"


def test_scoped_grant_transaction_rollback(local):
    import sqlite3
    store, p, *_ = local
    turn = scoped_prepare(store, p, "1"*64, "a"*64)
    with store.db.conn:
        store.db.conn.execute("""
            CREATE TRIGGER reject_legacy_marker BEFORE INSERT
            ON cognitive_host_disclosures
            BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END
        """)
    def forbidden(_):
        pytest.fail("Adapter called before durable grant")
    with pytest.raises(sqlite3.IntegrityError):
        scoped_propose(store, p, turn, "1"*64, "a"*64, forbidden)
    assert scoped_prepare(store, p, "1"*64, "a"*64) == turn
    assert not store.db.conn.in_transaction
    with store.db.conn:
        store.db.conn.execute("DROP TRIGGER reject_legacy_marker")
    assert scoped_propose(store, p, turn, "1"*64, "a"*64, lambda _: "stop")["status"] == "no_proposal"


def test_scoped_grant_concurrent_consumption(local):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    store, p, *_ = local
    turn = scoped_prepare(store, p, "1"*64, "a"*64)
    barrier = Barrier(2, timeout=10)
    calls = []
    def adapter(wire):
        calls.append(wire)
        return "stop"
    def compete(_):
        barrier.wait()
        try:
            return scoped_propose(store, p, turn, "1"*64, "a"*64, adapter)["status"]
        except ValueError:
            return "blocked"
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(compete, range(2)))
    assert sorted(results) == ["blocked", "no_proposal"]
    assert calls == [turn["wire"]]
