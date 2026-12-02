"""Synthetic regressions for fail-closed cognitive history verification."""
import json

import pytest

from memory_server.cognitive_store import CognitiveIntegrityError, CognitiveStore, canonical
from memory_server.cognitive_continuity import digest, import_passport, passport
from memory_server.db import MemoryDB


@pytest.fixture
def projects(tmp_path):
    db = MemoryDB(str(tmp_path / "integrity.db"))
    p = db.create_project("synthetic-one")["id"]
    q = db.create_project("synthetic-two")["id"]
    store = CognitiveStore(db)
    try:
        yield store, p, q
    finally:
        db.close()


def put(store, p, key, statement="Synthetic example", rev=0, kind="method"):
    return store.put(p, key, kind, statement, "Synthetic rationale",
                     ["synthetic-ref"], expected_revision=rev)


@pytest.mark.parametrize("corruption", ["payload", "digest", "schema", "gap", "invalid_json", "duplicate"])
def test_recall_rejects_corrupt_history_even_when_query_does_not_match(projects, corruption):
    store, p, q = projects
    put(store, p, "rule", kind="constraint")
    put(store, p, "rule", "Revised rule", 1, "constraint")
    put(store, q, "safe")
    conn = store.db.conn
    with conn:
        if corruption == "gap":
            conn.execute("DELETE FROM cognitive_revisions WHERE project_id=? AND revision=1", (p,))
        elif corruption == "digest":
            conn.execute("UPDATE cognitive_revisions SET digest=? WHERE project_id=? AND revision=1",
                         ("0" * 64, p))
        else:
            row = conn.execute("SELECT payload FROM cognitive_revisions WHERE project_id=? AND revision=1",
                               (p,)).fetchone()
            payload = json.loads(row["payload"])
            if corruption == "schema":
                payload["kind"] = "unknown"
                raw = canonical(payload)
                hashed = digest(["rule", 1, payload])
            elif corruption == "duplicate":
                raw = row["payload"][:-1] + ',"kind":"constraint"}'
                hashed = digest(["rule", 1, payload])
            elif corruption == "invalid_json":
                raw, hashed = "{", "0" * 64
            else:
                payload["statement"] = "Tampered fixture"
                raw, hashed = canonical(payload), "0" * 64
            conn.execute("UPDATE cognitive_revisions SET payload=?,digest=? WHERE project_id=? AND revision=1",
                         (raw, hashed, p))
    with pytest.raises(CognitiveIntegrityError, match="integrity check failed"):
        store.recall(p, "unrelated", 0)
    assert store.recall(q, "safe")["context"][0]["asset_id"] == "safe"
    with pytest.raises(CognitiveIntegrityError):
        put(store, p, "rule", "New revision", 2, "constraint")
    assert conn.execute("SELECT COUNT(*) FROM cognitive_revisions WHERE project_id=?", (p,)).fetchone()[0] == (1 if corruption == "gap" else 2)


def test_import_checks_existing_newer_tail_before_any_writes(projects):
    store, p, q = projects
    put(store, p, "shared")
    put(store, p, "a-new")
    bundle = passport(store, p, asset_ids=["shared", "a-new"])
    put(store, q, "shared")
    put(store, q, "shared", "Second revision", 1)
    conn = store.db.conn
    with conn:
        conn.execute("UPDATE cognitive_revisions SET digest=? WHERE project_id=? AND revision=2",
                     ("0" * 64, q))
    with pytest.raises(CognitiveIntegrityError):
        import_passport(store, q, bundle, expected_digest=bundle["digest"])
    assert conn.execute("SELECT COUNT(*) FROM cognitive_revisions WHERE project_id=? AND asset_id='a-new'",
                        (q,)).fetchone()[0] == 0


def test_healthy_history_recall_and_revision(projects):
    store, p, _ = projects
    put(store, p, "example")
    put(store, p, "example", "New statement", 1)
    result = store.recall(p, "example")
    assert result["context"][0]["revision"] == 2
    assert result["context"][0]["statement"] == "New statement"
