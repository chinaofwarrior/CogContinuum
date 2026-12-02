"""Synthetic cases for the explicit cognitive conflict review protocol."""
import pytest

from memory_server.cognitive_continuity import import_passport, passport
from memory_server.cognitive_store import CognitiveIntegrityError, CognitiveStore
from memory_server.db import MemoryDB


@pytest.fixture
def projects(tmp_path):
    db = MemoryDB(str(tmp_path / "conflicts.db"))
    one = db.create_project("synthetic-one")["id"]
    two = db.create_project("synthetic-two")["id"]
    try:
        yield CognitiveStore(db), one, two
    finally:
        db.close()


def put(store, project, key, statement, *, kind="method", refs=None, rev=0):
    return store.put(project, key, kind, statement, "Synthetic rationale",
                     refs or ["synthetic-evidence"], expected_revision=rev)


def reference(asset):
    return "cognitive:{asset_id}@{revision}:{digest}".format(**asset)


def test_unmatched_counterexample_is_visible_for_selected_target(projects):
    store, p, _ = projects
    target = put(store, p, "target", "Transaction rollback")
    ref = reference(target)
    challenger = put(store, p, "challenge", "Counterexample fixture",
                     kind="counterexample", refs=[ref, ref])
    result = store.recall(p, "target", 1)
    assert [a["asset_id"] for a in result["context"]] == ["target"]
    assert result["conflicts"] == [{
        "challenger": challenger, "target": target, "current_target": target,
        "status": "declared_challenge", "reference": ref,
    }]
    assert store.recall(p, "unmatched")["conflicts"] == []
    assert "semantic contradiction" in result["conflict_status"]
    assert result["context"][0]["revision_lineage"]["parent"] is None


def test_revision_keeps_old_challenge_and_exposes_lineage(projects):
    store, p, _ = projects
    old = put(store, p, "target", "Original claim")
    put(store, p, "challenge", "Synthetic dispute", kind="counterexample",
        refs=[reference(old)])
    new = put(store, p, "target", "Corrected claim", rev=1)
    result = store.recall(p, "target", 1)
    assert result["context"][0]["statement"] == "Corrected claim"
    assert result["context"][0]["revision_lineage"] == {
        "parent": old, "changed_fields": ["statement"],
    }
    notice = result["conflicts"][0]
    assert notice["target"] == old
    assert notice["current_target"] == new
    assert notice["status"] == "target_revised"
    assert len(passport(store, p, asset_ids=["target"])["payload"]["assets"]) == 2
    put(store, p, "challenge", "Revised dispute", kind="counterexample",
        refs=[reference(new)], rev=1)
    assert store.recall(p, "target")["conflicts"][0]["status"] == "declared_challenge"


def test_constraint_is_never_removed_by_a_challenge(projects):
    store, p, _ = projects
    target = put(store, p, "boundary", "Synthetic boundary", kind="constraint")
    put(store, p, "challenge", "Disagreement", kind="counterexample",
        refs=[reference(target)])
    result = store.recall(p, "unrelated", 0)
    assert [a["asset_id"] for a in result["constraints"]] == ["boundary"]
    assert result["context"] == []
    assert result["conflicts"][0]["status"] == "declared_challenge"


def test_foreign_missing_wrong_digest_and_self_links_are_unresolved(projects):
    store, p, q = projects
    foreign = put(store, q, "foreign", "Unrelated project claim")
    local = put(store, p, "foreign", "Different local claim")
    challenger = put(store, p, "challenge", "Local counterexample", kind="counterexample")
    refs = [reference(foreign), "cognitive:missing@1:" + "0" * 64,
            reference(challenger), reference(local)[:-64] + "0" * 64,
            "cognitive:malformed"]
    put(store, p, "challenge", "Local counterexample", kind="counterexample",
        refs=refs, rev=1)
    notices = store.recall(p, "challenge", 1)["conflicts"]
    assert len(notices) == len(refs)
    assert all(set(n) == {"challenger", "reference", "status"} and
               n["status"] == "unresolved" for n in notices)
    assert store.recall(q, "foreign")["conflicts"] == []
    assert store.recall(p, "foreign", 1)["conflicts"] == []


def test_passport_reconstructs_links_without_granting_foreign_access(projects):
    store, p, q = projects
    target = put(store, p, "target", "Synthetic claim")
    put(store, p, "challenge", "Dispute", kind="counterexample", refs=[reference(target)])
    first = passport(store, p, asset_ids=["challenge"])
    import_passport(store, q, first, expected_digest=first["digest"])
    assert store.recall(q, "challenge")["conflicts"][0]["status"] == "unresolved"
    second = passport(store, p, asset_ids=["target"])
    import_passport(store, q, second, expected_digest=second["digest"])
    assert store.recall(q, "target")["conflicts"] == store.recall(p, "target")["conflicts"]
    with store.db.conn:
        store.db.conn.execute("UPDATE cognitive_revisions SET digest=? WHERE project_id=? AND asset_id=?",
                              ("0" * 64, q, "target"))
    with pytest.raises(CognitiveIntegrityError):
        store.recall(q, "challenge")
    assert store.recall(p, "target")["conflicts"][0]["status"] == "declared_challenge"
