"""Synthetic local-host responsibility regressions."""
import pytest

from memory_server.cognitive_store import CognitiveIntegrityError, CognitiveStore
from memory_server.db import MemoryDB
from memory_server.responsibility import ResponsibilityLedger


def ref(asset):
    return "cognitive:{asset_id}@{revision}:{digest}".format(**asset)


@pytest.fixture
def local(tmp_path):
    db = MemoryDB(str(tmp_path / "ledger.db"))
    p = db.create_project("synthetic-one")["id"]
    q = db.create_project("synthetic-two")["id"]
    try:
        yield db, CognitiveStore(db), p, q
    finally:
        db.close()


def put(store, project, key, kind="method", revision=0):
    return store.put(project, key, kind, "Synthetic claim", "Synthetic rationale",
                     ["synthetic-evidence"], expected_revision=revision)


def commit(ledger, p, **changes):
    fields = dict(expected_digest=None, task_id="task-a", goal="Synthetic goal",
                  next_action="Inspect fixture", blockers=[], source_revision="a" * 40,
                  cognitive_refs=[])
    return ledger.commit(p, **(fields | changes))


def test_restart_compare_and_swap_and_explicit_supersession(local, tmp_path):
    db, store, p, q = local
    ledger = ResponsibilityLedger(store)
    rule = ref(put(store, p, "rule", "constraint"))
    assert ledger.restore(p) is None
    a = commit(ledger, p, blockers=["fixture blocked"])
    assert a["sequence"] == 1 and a["constraint_refs"] == [rule]
    assert ledger.restore(q) is None
    with pytest.raises(ValueError, match="revision conflict"):
        commit(ledger, p)
    with pytest.raises(ValueError, match="supersession"):
        commit(ledger, p, expected_digest=a["digest"], task_id="task-b")
    assert ledger.restore(p) == a
    b = commit(ledger, p, expected_digest=a["digest"], task_id="task-b",
               supersession_reason="Explicitly defer task-a")
    other = MemoryDB(str(tmp_path / "ledger.db"))
    try:
        assert ResponsibilityLedger(CognitiveStore(other)).restore(p) == b
        assert b["sequence"] == 2
        with pytest.raises(ValueError, match="revision conflict"):
            commit(ResponsibilityLedger(CognitiveStore(other)), p, expected_digest=a["digest"])
    finally:
        other.close()
    assert db.conn.execute("SELECT count(*) FROM cognitive_responsibility_history").fetchone()[0] == 2


def test_exact_scope_and_changed_bindings(local):
    _, store, p, q = local
    ledger = ResponsibilityLedger(store)
    method = ref(put(store, p, "method"))
    foreign = ref(put(store, q, "foreign"))
    with pytest.raises(ValueError, match="current local"):
        commit(ledger, p, cognitive_refs=[foreign])
    a = commit(ledger, p, cognitive_refs=[method])
    put(store, p, "method", revision=1)
    put(store, p, "rule", "constraint")
    restored = ledger.restore(p)
    assert restored["digest"] == a["digest"]
    assert restored["stale_cognitive_refs"] == [method]
    assert restored["constraints_changed"] is True
    assert restored["semantic_validity"] == "not_assessed"
    with pytest.raises(ValueError, match="current local"):
        commit(ledger, p, expected_digest=a["digest"], cognitive_refs=[method])


@pytest.mark.parametrize("corrupt", [
    "UPDATE cognitive_responsibility_history SET payload='{}'",
    "DELETE FROM cognitive_responsibility_history",
    "DELETE FROM cognitive_responsibility_head",
])
def test_history_damage_fails_closed(local, corrupt):
    db, store, p, _ = local
    ledger = ResponsibilityLedger(store)
    a = commit(ledger, p)
    with db.conn:
        db.conn.execute(corrupt)
    with pytest.raises(CognitiveIntegrityError):
        ledger.restore(p)
    with pytest.raises(CognitiveIntegrityError):
        commit(ledger, p, expected_digest=a["digest"])


def test_atomic_rollback_and_outer_transaction(local):
    db, store, p, _ = local
    ledger = ResponsibilityLedger(store)
    a = commit(ledger, p)
    with db.conn:
        db.conn.execute("""CREATE TRIGGER synthetic_failure BEFORE UPDATE
            ON cognitive_responsibility_head BEGIN SELECT RAISE(ABORT, 'synthetic'); END""")
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        commit(ledger, p, expected_digest=a["digest"])
    assert ledger.restore(p) == a
    db.conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            ledger.restore(p)
        with pytest.raises(ValueError, match="own transaction"):
            commit(ledger, p, expected_digest=a["digest"])
        assert db.conn.in_transaction
    finally:
        db.conn.rollback()
