"""Acceptance regressions with synthetic host-reviewed evidence identities."""
import hashlib

import pytest

from memory_server.acceptance import (
    STAGES, EVIDENCE_KINDS, prepare_acceptance_receipt, record_acceptance,
    read_acceptance, read_acceptance_history,
)
from memory_server.action_governor import (
    compile_action_context, prepare_action, execute_local_inspection,
)
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB
from memory_server.responsibility import ResponsibilityLedger


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture
def local(tmp_path):
    db = MemoryDB(str(tmp_path / "acceptance.db"))
    p = db.create_project("synthetic-acceptance")["id"]
    q = db.create_project("synthetic-other")["id"]
    store = CognitiveStore(db)
    asset = store.put(p, "method", "method", "Fixture method",
                      "Fixture rationale", ["fixture-evidence"])
    ledger = ResponsibilityLedger(store)
    fields = dict(task_id="fixture", goal="Fixture goal", next_action="Inspect",
                  blockers=[], source_revision="a"*40,
                  cognitive_refs=["cognitive:{asset_id}@{revision}:{digest}".format(**asset)])
    record = ledger.commit(p, expected_digest=None, **fields)
    try:
        yield store, p, q, ledger, fields, record, asset
    finally:
        db.close()


def candidate(store, p, rank=0, previous=None, **changes):
    fields = dict(stage=STAGES[rank], evidence_kind=EVIDENCE_KINDS[rank],
                  artifact_digest=digest("fixture-" + str(rank)),
                  producer_id="synthetic-producer", reviewer_id="synthetic-reviewer",
                  previous_digest=previous)
    return prepare_acceptance_receipt(p, compile_action_context(store, p),
                                      **(fields | changes))


def admit(store, p, item, **changes):
    host = dict(authorized_project_id=p, authorized_reviewer_id="synthetic-reviewer",
                reviewed_digest=item["digest"],
                verified_artifact_digest=item["receipt"]["artifact_digest"],
                current_source_revision="a"*40)
    return record_acceptance(store, item["receipt"], **(host | changes))


def current(store, p, revision="a"*40):
    return read_acceptance(store, authorized_project_id=p,
                           current_source_revision=revision)


def test_four_stages_and_restart(local):
    store, p, q, *_ = local
    assert current(store, p)["stage"] is None
    previous = None
    for rank, stage in enumerate(STAGES):
        item = candidate(store, p, rank, previous)
        admitted = admit(store, p, item)
        assert admitted["evidence_status"] == "host_attested"
        previous = item["digest"]
        assert current(store, p)["stage"] == stage
        assert len(current(store, p)["receipts"]) == rank + 1
    with pytest.raises(ValueError, match="order"):
        admit(store, p, item)
    assert read_acceptance_history(store, authorized_project_id=q,
                                   context_digest=item["receipt"]["context_digest"])["receipts"] == []
    reopened = MemoryDB(store.db.db_path)
    try:
        assert current(CognitiveStore(reopened), p) == current(store, p)
    finally:
        reopened.close()


def test_stage_skip_replay_and_reused_artifact(local):
    store, p, *_ = local
    with pytest.raises(ValueError, match="order"):
        admit(store, p, candidate(store, p, 2, "0"*64))
    first = candidate(store, p)
    admit(store, p, first)
    with pytest.raises(ValueError, match="order"):
        admit(store, p, first)
    with pytest.raises(ValueError, match="order"):
        admit(store, p, candidate(store, p, 1, "0"*64))
    with pytest.raises(ValueError, match="already used"):
        admit(store, p, candidate(store, p, 1, first["digest"],
                                  artifact_digest=first["receipt"]["artifact_digest"]))
    assert current(store, p)["stage"] == STAGES[0]


@pytest.mark.parametrize("change", ["project", "reviewer", "receipt", "artifact", "source"])
def test_authority_mismatch(local, change):
    store, p, q, *_ = local
    item = candidate(store, p)
    changes = dict(project={"authorized_project_id": q},
                   reviewer={"authorized_reviewer_id": "other"},
                   receipt={"reviewed_digest": "0"*64},
                   artifact={"verified_artifact_digest": "0"*64},
                   source={"current_source_revision": "b"*40})[change]
    with pytest.raises(ValueError):
        admit(store, p, item, **changes)
    assert current(store, p)["stage"] is None


def test_self_review_and_wrong_evidence_kind(local):
    store, p, *_ = local
    with pytest.raises(ValueError, match="separate reviewer"):
        candidate(store, p, reviewer_id="synthetic-producer")
    with pytest.raises(ValueError, match="evidence kind"):
        candidate(store, p, evidence_kind="local_inspection")


def test_revision_invalidation_and_history(local):
    store, p, _, ledger, fields, record, _ = local
    first = candidate(store, p)
    admit(store, p, first)
    next_item = candidate(store, p, 1, first["digest"])
    ledger.commit(p, expected_digest=record["digest"],
                  **(fields | {"source_revision": "b"*40}))
    with pytest.raises(ValueError):
        current(store, p)
    with pytest.raises(ValueError):
        admit(store, p, next_item, current_source_revision="b"*40)
    assert current(store, p, "b"*40)["stage"] is None
    historical = read_acceptance_history(
        store, authorized_project_id=p,
        context_digest=first["receipt"]["context_digest"])
    assert historical["freshness"] == "not_checked"
    assert historical["receipts"] == [first]


def test_constraint_invalidation(local):
    store, p, *_ = local
    admit(store, p, candidate(store, p))
    store.put(p, "constraint", "constraint", "New constraint",
              "Fixture rationale", ["fixture-evidence"])
    with pytest.raises(ValueError):
        current(store, p)


def test_history_corruption_blocks_promotion(local):
    store, p, *_ = local
    first = candidate(store, p)
    admit(store, p, first)
    with store.db.conn:
        store.db.conn.execute("UPDATE cognitive_acceptance_receipts SET payload=?",
                              ("{}",))
    with pytest.raises(ValueError, match="integrity"):
        current(store, p)
    with pytest.raises(ValueError, match="integrity"):
        admit(store, p, candidate(store, p, 1, first["digest"]))


def test_local_inspection_is_not_acceptance(local):
    store, p, *_ = local
    item = prepare_action(p, compile_action_context(store, p), operation="inspect",
                          resource="responsibility", arguments={})
    result = execute_local_inspection(
        store, item["proposal"], reviewed_digest=item["digest"],
        authorized_project_id=p, authorized_scope=("inspect", "responsibility"),
        current_source_revision="a"*40, owner_id="fixture")
    assert result["execution"] == "local_inspection_observed"
    assert current(store, p)["stage"] is None
