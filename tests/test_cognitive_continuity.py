import pytest
from memory_server.cognitive_continuity import charter, digest, validate_passport

def test_charter_authority():
    assert any(x["id"] == "authority" for x in charter())

def test_passport_tamper():
    p = {"schema":"cogcontinuum/passport/1","assets":[]}
    b = {"payload":p,"digest":digest(p)}
    assert validate_passport(b)["valid"]
    p["assets"].append({})
    with pytest.raises(ValueError):
        validate_passport(b)


from memory_server.cognitive_continuity import import_passport, passport
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB


@pytest.fixture
def projects(tmp_path):
    db = MemoryDB(str(tmp_path / "passport.db"))
    source = db.create_project("synthetic-source")["id"]
    target = db.create_project("synthetic-target")["id"]
    try:
        yield CognitiveStore(db), source, target
    finally:
        db.close()


def _put(store, project, key, statement="Synthetic example", rev=0):
    return store.put(project, key, "method", statement, "Synthetic rationale",
                     ["synthetic-reference"], expected_revision=rev)


def _import(store, target, bundle):
    return import_passport(store, target, bundle, expected_digest=bundle["digest"])


def test_selected_history_and_idempotent_import(projects):
    store, source, target = projects
    _put(store, source, "selected")
    _put(store, source, "selected", "Second revision", 1)
    _put(store, source, "private-unselected")
    _put(store, target, "target-only")
    bundle = passport(store, source, asset_ids=["selected"])
    assert [a["asset_id"] for a in bundle["payload"]["assets"]] == ["selected"] * 2
    assert _import(store, target, bundle)["inserted"] == 2
    assert _import(store, target, bundle)["unchanged"] == 2
    assert passport(store, target, asset_ids=["selected"]) == bundle
    assert passport(store, target, asset_ids=["target-only"])["payload"]["assets"]
    with pytest.raises(ValueError):
        passport(store, target, asset_ids=["private-unselected"])


def test_import_append_and_no_downgrade(projects):
    store, source, target = projects
    _put(store, source, "method")
    first = passport(store, source, asset_ids=["method"])
    _import(store, target, first)
    _put(store, source, "method", "Revised", 1)
    second = passport(store, source, asset_ids=["method"])
    assert _import(store, target, second)["inserted"] == 1
    assert _import(store, target, first)["inserted"] == 0
    assert passport(store, target, asset_ids=["method"]) == second


def test_import_rolls_back_on_late_conflict(projects):
    store, source, target = projects
    _put(store, source, "a-new")
    _put(store, source, "z-conflict")
    _put(store, target, "z-conflict", "Different history")
    original = passport(store, target, asset_ids=["z-conflict"])
    bundle = passport(store, source, asset_ids=["a-new", "z-conflict"])
    with pytest.raises(ValueError, match="revision conflict"):
        _import(store, target, bundle)
    with pytest.raises(ValueError):
        passport(store, target, asset_ids=["a-new"])
    assert passport(store, target, asset_ids=["z-conflict"]) == original


def test_explicit_scope_and_digest_required(projects):
    store, source, target = projects
    _put(store, source, "a")
    with pytest.raises(TypeError):
        passport(store, source)
    for selection in ([], ["a", "a"], ["missing"], "a"):
        with pytest.raises(ValueError):
            passport(store, source, asset_ids=selection)
    bundle = passport(store, source, asset_ids=["a"])
    with pytest.raises(ValueError, match="confirmed digest"):
        import_passport(store, target, bundle, expected_digest="0" * 64)
    with pytest.raises(ValueError, match="Unknown"):
        _import(store, "nonexistent-project", bundle)
    with pytest.raises(ValueError):
        passport(store, target, asset_ids=["a"])


@pytest.mark.parametrize("mutation", [
    {"kind": "unsupported"}, {"statement": ""}, {"evidence": []},
    {"evidence": [42]}, {"unexpected": "field"}, {"rationale": None},
])
def test_self_consistent_hash_does_not_bypass_schema(projects, mutation):
    store, source, target = projects
    _put(store, source, "a")
    bundle = passport(store, source, asset_ids=["a"])
    a = bundle["payload"]["assets"][0]
    a["payload"].update(mutation)
    a["digest"] = digest([a["asset_id"], a["revision"], a["payload"]])
    bundle["digest"] = digest(bundle["payload"])
    with pytest.raises(ValueError):
        _import(store, target, bundle)
    with pytest.raises(ValueError):
        passport(store, target, asset_ids=["a"])


def test_passport_must_not_commit_outer_transaction(projects):
    store, source, target = projects
    _put(store, source, "a")
    bundle = passport(store, source, asset_ids=["a"])
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            _import(store, target, bundle)
        assert conn.in_transaction
    finally:
        conn.rollback()
