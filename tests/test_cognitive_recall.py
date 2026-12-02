"""Synthetic regressions for production CognitiveStore recall."""
import pytest
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB
from memory_server.steelprint import MemorySteelprint


@pytest.fixture
def context(tmp_path):
    db = MemoryDB(str(tmp_path / "recall.db"))
    one = db.create_project("synthetic-one")["id"]
    two = db.create_project("synthetic-two")["id"]
    try:
        yield CognitiveStore(db), MemorySteelprint(db), one, two
    finally:
        db.close()


def put(store, project, key, statement, *, rationale="Synthetic rationale",
        kind="method", evidence=None, revision=0):
    return store.put(project, key, kind, statement, rationale,
                     evidence or ["synthetic-reference"], expected_revision=revision)


def ids(result):
    return [item["asset_id"] for item in result["context"]]


def test_no_irrelevant_padding_and_required_constraints(context):
    store, _, project, other = context
    put(store, project, "irrelevant", "Orchard fruit")
    put(store, project, "required", "Keep boundaries", kind="constraint")
    put(store, project, "target", "SQLite transaction rollback")
    put(store, other, "foreign", "SQLite transaction rollback")
    recall = store.recall(project, "SQLite rollback", 10)
    assert ids(recall) == ["target"]
    assert [a["asset_id"] for a in recall["constraints"]] == ["required"]
    assert ids(store.recall(project, "unrelated", 10)) == []
    assert ids(store.recall(project, "", 10)) == []
    assert ids(store.recall(project, "SQLite", 0)) == []
    assert len(store.recall(project, "", 0)["constraints"]) == 1


def test_bilingual_query_and_latest_revision(context):
    store, _, project, _ = context
    put(store, project, "old", "事务回滚策略")
    put(store, project, "old", "只讨论果园", revision=1)
    put(store, project, "new", "SQLite事务回滚与完整性验证")
    put(store, project, "weak", "独立测试", rationale="事务回滚")
    result = store.recall(project, "事务回滚", 10)
    assert ids(result) == ["new", "weak"]
    assert ids(store.recall(project, "ＳＱＬＩＴＥ", 10)) == ["new"]


def test_exact_identity_and_no_metadata_matching(context):
    store, _, project, _ = context
    saved = put(store, project, "unique-id", "Fruit", evidence=["opaque-ref"])
    put(store, project, "aaa", "unique id")
    assert ids(store.recall(project, "unique-id", 1)) == ["unique-id"]
    for query in (saved["digest"], "opaque-ref", "statement", "method"):
        assert ids(store.recall(project, query)) == []


def test_evidence_resolution_is_project_scoped_and_not_truth(context):
    store, steel, project, other = context
    local = steel.register_source(project, "synthetic://local", content="example")
    foreign = steel.register_source(other, "synthetic://foreign", content="other")
    span = steel.add_evidence(local["id"], "Synthetic quote")
    secret = steel.add_evidence(foreign["id"], "Unrelated private fixture")
    refs = ["steelprint:" + span["id"], secret["id"], "missing"]
    put(store, project, "target", "Recall example", evidence=refs)
    result = store.recall(project, "Recall")
    details = result["context"][0]["evidence_details"]
    assert details[0]["status"] == "registered_local_span"
    assert details[0]["quoted_text"] == "Synthetic quote"
    assert details[1] == {"reference": secret["id"], "status": "unresolved"}
    assert details[2] == {"reference": "missing", "status": "unresolved"}
    assert "entailment are not verified" in result["evidence_status"]
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                              ("Modified", span["id"]))
    details = store.recall(project, "Recall")["context"][0]["evidence_details"]
    assert details[0] == {"reference": refs[0], "status": "integrity_mismatch"}
