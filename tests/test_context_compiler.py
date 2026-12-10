"""Synthetic regressions for the local cognitive context compiler."""
import hashlib
import json
import os
import subprocess
import sys

import pytest

from memory_server.context_compiler import ContextBudgetError, compile_context
from memory_server.cognitive_store import CognitiveIntegrityError, CognitiveStore, canonical
from memory_server.db import MemoryDB
from memory_server.steelprint import MemorySteelprint


@pytest.fixture
def projects(tmp_path):
    db = MemoryDB(str(tmp_path / "compiler.db"))
    p = db.create_project("synthetic-one")["id"]
    q = db.create_project("synthetic-two")["id"]
    try:
        yield CognitiveStore(db), p, q
    finally:
        db.close()


def put(store, p, key, text, kind="method", refs=None):
    return store.put(p, key, kind, text, "Synthetic rationale",
                     refs or ["synthetic-reference"])


def decode(result):
    raw = result["serialized_context"].encode("utf-8")
    assert len(raw) == result["bytes"]
    assert hashlib.sha256(raw).hexdigest() == result["digest"]
    data = json.loads(raw)
    if result["format"] == "chat_messages":
        assert len(data) == 1
        assert data[0]["role"] == "user"
        data = json.loads(data[0]["content"])
    return data


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_deterministic_unicode_and_exact_budget(projects, fmt):
    store, p, _ = projects
    put(store, p, "rule", "不可省略的约束", "constraint")
    put(store, p, "method", "事务回滚")
    full = compile_context(store, p, "事务回滚", output_format=fmt)
    data = decode(full)
    assert data["charter"] and data["constraints"][0]["statement"] == "不可省略的约束"
    assert data["context"][0]["statement"] == "事务回滚"
    assert full == compile_context(store, p, "事务回滚", output_format=fmt,
                                   max_bytes=full["bytes"])
    short = compile_context(store, p, "事务回滚", output_format=fmt,
                            max_bytes=full["bytes"] - 1)
    assert decode(short)["context"] == []
    assert short["omitted_due_to_budget"] == 1
    with pytest.raises(ContextBudgetError):
        compile_context(store, p, "事务回滚", output_format=fmt,
                        max_bytes=short["bytes"] - 1)


def test_skip_oversized_optional_without_partial_claim(projects):
    store, p, _ = projects
    put(store, p, "alpha", "rollback " * 2000)
    put(store, p, "beta", "rollback")
    result = compile_context(store, p, "rollback", max_bytes=4000)
    assert [a["asset_id"] for a in decode(result)["context"]] == ["beta"]
    assert result["omitted_due_to_budget"] == 1


def test_required_conflicts_and_evidence_minimization(projects):
    store, p, q = projects
    steel = MemorySteelprint(store.db)
    source = steel.register_source(p, "synthetic://private-uri", content="example")
    span = steel.add_evidence(source["id"], "synthetic-quote-never-compiled")
    target = put(store, p, "rule", "Boundary", "constraint", [span["id"]])
    link = "cognitive:{asset_id}@{revision}:{digest}".format(**target)
    put(store, p, "challenge", "Synthetic challenge", "counterexample", [link])
    put(store, q, "foreign", "synthetic-foreign-content")
    result = compile_context(store, p, "foreign", candidate_limit=0)
    payload = decode(result)
    assert payload["context"] == []
    assert payload["conflicts"][0]["status"] == "declared_challenge"
    assert payload["constraints"][0]["evidence_details"][0]["status"] == "registered_local_span"
    assert "synthetic-quote-never-compiled" not in result["serialized_context"]
    assert "synthetic://private-uri" not in result["serialized_context"]
    assert "synthetic-foreign-content" not in result["serialized_context"]
    with pytest.raises(ContextBudgetError):
        compile_context(store, p, "foreign", candidate_limit=0, max_bytes=result["bytes"] - 1)


def test_invalid_parameters_and_corruption_fail_closed(projects):
    store, p, _ = projects
    put(store, p, "rule", "Boundary", "constraint")
    for kwargs in ({"max_bytes": True}, {"max_bytes": 0}, {"max_bytes": 1048577},
                   {"candidate_limit": -1}, {"candidate_limit": 101},
                   {"output_format": "system"}):
        with pytest.raises(ValueError):
            compile_context(store, p, "task", **kwargs)
    with pytest.raises(ValueError):
        compile_context(store, "missing", "task")
    with store.db.conn:
        store.db.conn.execute("UPDATE cognitive_revisions SET digest=? WHERE project_id=?",
                              ("0" * 64, p))
    with pytest.raises(CognitiveIntegrityError):
        compile_context(store, p, "task")


def test_mcp_tool_uses_real_store_and_fails_closed(tmp_path):
    # Fresh process with no access to the user's configured data directory.
    env = {k: v for k, v in os.environ.items() if not k.startswith("MEMERY_")}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               MEMERY_DB_PATH=str(tmp_path / "mcp.db"),
               MEMERY_DATA_DIR=str(tmp_path / "data"))
    script = """
import json
from memory_server import server
p = server.db.create_project("synthetic-mcp")["id"]
server.cognitive_store.put(p, "rule", "constraint", "Required", "Reason", ["ref"])
result = server.compile_cognitive_context("synthetic-mcp", "task")
assert json.loads(result["serialized_context"])["constraints"][0]["statement"] == "Required"
assert set(server.compile_cognitive_context("synthetic-mcp", "task", max_bytes=1)) == {"error"}
assert set(server.compile_cognitive_context("missing", "task")) == {"error"}
server.db.close()
"""
    # Inherit pytest-captured stdout/stderr so a failing child exposes its
    # traceback in CI instead of only reporting CalledProcessError.
    subprocess.run([sys.executable, "-c", script], env=env, check=True,
                   text=True, timeout=60)


def test_compiler_projects_nested_lineage_and_conflict_identity_fields(projects, monkeypatch):
    store, p, _ = projects
    old = put(store, p, "rule", "Original boundary", "constraint")
    store.put(p, "rule", "constraint", "Revised boundary", "Synthetic rationale",
              ["synthetic-reference"], expected_revision=1)
    link = "cognitive:{asset_id}@{revision}:{digest}".format(**old)
    put(store, p, "challenge", "Synthetic challenge", "counterexample", [link])
    original = store.recall

    def contaminated(*args, **kwargs):
        data = original(*args, **kwargs)
        data["constraints"][0]["revision_lineage"]["private"] = "Synthetic forbidden metadata"
        data["constraints"][0]["revision_lineage"]["parent"]["private"] = "Synthetic forbidden metadata"
        data["conflicts"][0]["private"] = "Synthetic forbidden metadata"
        for key in ("challenger", "target", "current_target"):
            data["conflicts"][0][key]["private"] = "Synthetic forbidden metadata"
        return data

    baseline = compile_context(store, p, "challenge")
    monkeypatch.setattr(store, "recall", contaminated)
    actual = compile_context(store, p, "challenge")
    assert actual == baseline
    assert "Synthetic forbidden metadata" not in actual["serialized_context"]


def test_compiler_rejects_unknown_changed_field(projects, monkeypatch):
    store, p, _ = projects
    put(store, p, "rule", "Boundary", "constraint")
    original = store.recall

    def contaminated(*args, **kwargs):
        data = original(*args, **kwargs)
        data["constraints"][0]["revision_lineage"]["changed_fields"].append("private")
        return data

    monkeypatch.setattr(store, "recall", contaminated)
    with pytest.raises(ValueError, match="Invalid cognitive lineage fields"):
        compile_context(store, p, "rule")


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_opt_in_dependency_context_exact_budget_and_privacy(projects, fmt):
    store, p, q = projects
    old = put(store, p, "base", "Synthetic historical body")
    current = store.put(p, "base", "method", "Synthetic current body",
                        "Synthetic rationale", ["synthetic-reference"], expected_revision=1)
    stable = put(store, p, "stable", "Synthetic stable body")
    foreign = put(store, q, "foreign", "Synthetic foreign body")
    reference = lambda a: "cognitive:{asset_id}@{revision}:{digest}".format(**a)
    refs = [reference(old), reference(stable), reference(foreign), "cognitive:invalid"]
    put(store, p, "consumer", "Synthetic consumer", refs=refs)
    normal = decode(compile_context(store, p, "consumer", output_format=fmt))
    assert normal["schema"] == "cogcontinuum/context/1"
    assert "dependencies" not in normal["context"][0]
    result = compile_context(store, p, "consumer", output_format=fmt, include_dependencies=True)
    data = decode(result)
    assert data["schema"] == "cogcontinuum/context/2"
    assert [a["asset_id"] for a in data["context"]] == ["consumer"]
    details = data["context"][0]["dependencies"]
    assert [d["status"] for d in details] == ["superseded", "current", "unresolved", "unresolved"]
    assert details[0]["target"] == {k: old[k] for k in ("asset_id", "revision", "digest")}
    assert details[0]["current_target"] == {k: current[k] for k in ("asset_id", "revision", "digest")}
    assert details[2] == {"reference": refs[2], "status": "unresolved"}
    for body in ("Synthetic historical body", "Synthetic current body", "Synthetic stable body", "Synthetic foreign body"):
        assert body not in result["serialized_context"]
    assert result == compile_context(store, p, "consumer", output_format=fmt,
                                     include_dependencies=True, max_bytes=result["bytes"])
    smaller = compile_context(store, p, "consumer", output_format=fmt,
                              include_dependencies=True, max_bytes=result["bytes"] - 1)
    assert decode(smaller)["context"] == []
    assert smaller["omitted_due_to_budget"] == 1
    with pytest.raises(ValueError, match="boolean"):
        compile_context(store, p, "consumer", include_dependencies=1)


def test_required_dependency_projection_cannot_be_stripped_to_fit(projects):
    store, p, _ = projects
    base = put(store, p, "base", "Synthetic dependency")
    put(store, p, "rule", "Required boundary", "constraint",
        ["cognitive:{asset_id}@{revision}:{digest}".format(**base)])
    result = compile_context(store, p, "unmatched", candidate_limit=0, include_dependencies=True)
    assert decode(result)["constraints"][0]["dependencies"][0]["status"] == "current"
    with pytest.raises(ContextBudgetError):
        compile_context(store, p, "unmatched", candidate_limit=0,
                        include_dependencies=True, max_bytes=result["bytes"] - 1)


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_network_context_preserves_transitive_historical_identity_and_budget(projects, fmt):
    store, p, q = projects
    ref = lambda a: "cognitive:{asset_id}@{revision}:{digest}".format(**a)
    base = put(store, p, "base", "Synthetic private historical basis")
    mid = put(store, p, "mid", "Synthetic private intermediate", refs=[ref(base)])
    foreign = put(store, q, "foreign", "Synthetic foreign body")
    root = put(store, p, "consumer", "Synthetic consumer", refs=[ref(mid), ref(foreign)])
    latest = store.put(p, "base", "method", "Synthetic new basis",
                       "Synthetic rationale", ["synthetic-reference"], expected_revision=1)
    v2 = decode(compile_context(store, p, "consumer", include_dependencies=True))
    assert v2["schema"] == "cogcontinuum/context/2"
    assert "dependency_network" not in v2["context"][0]
    kwargs = dict(include_dependencies=True, network_depth=2, output_format=fmt)
    result = compile_context(store, p, "consumer", **kwargs)
    data = decode(result)
    assert data["schema"] == "cogcontinuum/context/3"
    graph = data["context"][0]["dependency_network"]
    assert graph == store.dependency_network(p, ref(root), max_depth=2)
    assert [(n["identity"], n["current"], n["depth"]) for n in graph["nodes"]] == [
        (root, root, 0), (mid, mid, 1), (base, latest, 2)]
    assert graph["edges"] == [{"source": root, "target": mid}, {"source": mid, "target": base}]
    assert graph["unresolved"] == [{"source": root, "count": 1}]
    assert not graph["truncated"]
    for body in ("Synthetic private historical basis", "Synthetic private intermediate",
                 "Synthetic new basis", "Synthetic foreign body"):
        assert body not in result["serialized_context"]
    assert compile_context(store, p, "consumer", max_bytes=result["bytes"], **kwargs) == result
    short = compile_context(store, p, "consumer", max_bytes=result["bytes"] - 1, **kwargs)
    assert decode(short)["context"] == []
    shallow = decode(compile_context(store, p, "consumer", include_dependencies=True, network_depth=1))
    assert shallow["context"][0]["dependency_network"]["truncated"]
    assert len(shallow["context"][0]["dependency_network"]["nodes"]) == 2


def test_network_required_and_explicit_opt_in(projects):
    store, p, _ = projects
    base = put(store, p, "base", "Synthetic private basis")
    put(store, p, "rule", "Required boundary", "constraint",
        ["cognitive:{asset_id}@{revision}:{digest}".format(**base)])
    with pytest.raises(ValueError, match="requires include_dependencies"):
        compile_context(store, p, "rule", network_depth=1)
    for depth in (-1, 17, True, "1"):
        with pytest.raises(ValueError, match="network_depth"):
            compile_context(store, p, "rule", include_dependencies=True, network_depth=depth)
    kwargs = dict(include_dependencies=True, network_depth=1, candidate_limit=0)
    result = compile_context(store, p, "unused", **kwargs)
    assert len(decode(result)["constraints"][0]["dependency_network"]["nodes"]) == 2
    with pytest.raises(ContextBudgetError):
        compile_context(store, p, "unused", max_bytes=result["bytes"] - 1, **kwargs)


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_transitive_counterexample_exact_scope_and_budget(projects, fmt):
    store, p, q = projects
    ref = lambda a: "cognitive:{asset_id}@{revision}:{digest}".format(**a)
    base = put(store, p, "base", "Synthetic historical premise")
    mid = put(store, p, "middle", "Synthetic intermediate", refs=[ref(base)])
    put(store, p, "consumer", "Synthetic consumer", refs=[ref(mid)])
    newer = store.put(p, "base", "method", "Synthetic later premise",
                      "Synthetic rationale", ["synthetic-reference"], expected_revision=1)
    challenge = put(store, p, "old-challenge", "Synthetic undisclosed old challenge",
                    "counterexample", [ref(base)])
    put(store, p, "new-challenge", "Synthetic undisclosed new challenge",
        "counterexample", [ref(newer)])
    put(store, q, "foreign-challenge", "Synthetic foreign challenge",
        "counterexample", [ref(base)])
    kwargs = dict(output_format=fmt, include_dependencies=True, network_depth=2)
    result = compile_context(store, p, "consumer", **kwargs)
    payload = decode(result)
    assert payload["conflicts"] == [
        {"status": "target_revised", "reference": ref(base),
         "challenger": challenge, "target": base, "current_target": newer}]
    assert "Synthetic undisclosed" not in result["serialized_context"]
    assert "foreign-challenge" not in result["serialized_context"]
    assert decode(compile_context(store, p, "consumer", output_format=fmt,
                                  include_dependencies=True))["conflicts"] == []
    assert decode(compile_context(store, p, "consumer", **{**kwargs, "network_depth": 1}))["conflicts"] == []
    short = decode(compile_context(store, p, "consumer", max_bytes=result["bytes"] - 1, **kwargs))
    assert short["context"] == [] and short["conflicts"] == []
    put(store, p, "rule", "Mandatory synthetic boundary", "constraint", [ref(mid)])
    required = compile_context(store, p, "unused", candidate_limit=0, **kwargs)
    assert decode(required)["conflicts"] == payload["conflicts"]
    with pytest.raises(ContextBudgetError):
        compile_context(store, p, "unused", candidate_limit=0,
                        max_bytes=required["bytes"] - 1, **kwargs)


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_review_context_transitive_missing_pin_and_budget(projects, fmt):
    store, p, q = projects
    ref = lambda a: "cognitive:{asset_id}@{revision}:{digest}".format(**a)
    pin = "steelprint:synthetic-missing@" + "a" * 64 + ":" + "b" * 64
    base = put(store, p, "base", "Synthetic private premise", refs=[pin, pin])
    middle = put(store, p, "middle", "Synthetic private intermediate", refs=[ref(base)])
    root = put(store, p, "consumer", "Synthetic consumer", refs=[ref(middle)])
    put(store, q, "foreign-challenge", "Synthetic foreign challenge",
        "counterexample", [ref(base)])
    put(store, p, "challenge", "Synthetic private counterexample", "counterexample", [ref(base)])
    kwargs = dict(include_dependencies=True, network_depth=2, output_format=fmt, include_review=True)
    result = compile_context(store, p, "consumer", **kwargs)
    payload = decode(result)
    assert payload["schema"] == "cogcontinuum/context/4"
    graph = payload["context"][0]["dependency_network"]
    assert graph == store.dependency_network(p, ref(root), max_depth=2, include_review=True)
    review = graph["review"]
    assert review["status"] == "review_required"
    assert review["semantic_validity"] == "not_assessed"
    assert review["nodes"][2]["identity"] == base
    assert review["nodes"][2]["challenge_count"] == 1
    assert review["nodes"][2]["pinned_evidence"]["unresolved"] == 1
    assert review["nodes"][2]["historical_pin_conflicts"] == 0
    assert review["nodes"][2]["reasons"] == ["declared_challenge", "unresolved_pinned_evidence"]
    for private in (pin, "Synthetic private", "foreign-challenge"):
        assert private not in result["serialized_context"]
    previous = decode(compile_context(store, p, "consumer", **{**kwargs, "include_review": False}))
    assert previous["schema"] == "cogcontinuum/context/3"
    assert "review" not in previous["context"][0]["dependency_network"]
    shallow = decode(compile_context(store, p, "consumer", **{**kwargs, "network_depth": 0}))
    assert shallow["context"][0]["dependency_network"]["review"]["status"] == "review_required"
    assert compile_context(store, p, "consumer", max_bytes=result["bytes"], **kwargs) == result
    short = decode(compile_context(store, p, "consumer", max_bytes=result["bytes"] - 1, **kwargs))
    assert short["context"] == [] and short["conflicts"] == []
    put(store, p, "rule", "Synthetic required boundary", "constraint", [ref(middle)])
    required = compile_context(store, p, "unused", candidate_limit=0, **kwargs)
    with pytest.raises(ContextBudgetError):
        compile_context(store, p, "unused", candidate_limit=0, max_bytes=required["bytes"] - 1, **kwargs)


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_context_review_preserves_historical_conflict_without_disclosure(projects, fmt):
    store, p, q = projects
    pin = "steelprint:synthetic-legacy@" + "a" * 64 + ":" + "b" * 64
    wrong = "steelprint:synthetic-legacy@" + "c" * 64 + ":" + "b" * 64
    base = put(store, p, "base", "Synthetic private premise", refs=[pin])
    ref = "cognitive:{asset_id}@{revision}:{digest}".format(**base)
    root = put(store, p, "consumer", "Synthetic consumer", refs=[ref])
    put(store, q, "foreign-pin", "Synthetic private foreign", refs=[wrong])
    kwargs = dict(include_dependencies=True, network_depth=1, include_review=True,
                  output_format=fmt)
    before = decode(compile_context(store, p, "consumer", **kwargs))
    assert before["context"][0]["dependency_network"]["review"]["nodes"][1]["historical_pin_conflicts"] == 0
    # Reconstruct a digest-valid pre-guard legacy record, not a production bypass.
    fields = dict(kind="method", statement="Synthetic private legacy",
                  rationale="Synthetic rationale", evidence=[wrong])
    digest = hashlib.sha256(canonical(["legacy", 1, fields]).encode("utf-8")).hexdigest()
    with store.db.conn:
        store.db.conn.execute("INSERT INTO cognitive_revisions VALUES (?,?,?,?,?)",
                              (p, "legacy", 1, canonical(fields), digest))
    result = compile_context(store, p, "consumer", **kwargs)
    graph = decode(result)["context"][0]["dependency_network"]
    assert graph == store.dependency_network(p, "cognitive:{asset_id}@{revision}:{digest}".format(**root),
                                             max_depth=1, include_review=True)
    node = graph["review"]["nodes"][1]
    assert node["historical_pin_conflicts"] == 1
    assert node["reasons"] == ["historical_evidence_pin_conflict", "unresolved_pinned_evidence"]
    for private in (pin, wrong, digest, "Synthetic private", "foreign-pin"):
        assert private not in result["serialized_context"]
    assert compile_context(store, p, "consumer", max_bytes=result["bytes"], **kwargs) == result


def test_review_projection_only_accepts_structural_signals(projects, monkeypatch):
    store, p, _ = projects
    put(store, p, "root", "Synthetic root")
    kwargs = dict(include_dependencies=True, network_depth=1, include_review=True)
    baseline = compile_context(store, p, "root", **kwargs)
    original = store.recall

    def contaminated(*args, **kw):
        data = original(*args, **kw)
        review = data["context"][0]["dependency_network"]["review"]
        review["private"] = "Synthetic forbidden metadata"
        review["nodes"][0]["identity"]["private"] = "Synthetic forbidden metadata"
        review["nodes"][0]["other_evidence"]["private"] = "Synthetic forbidden metadata"
        return data

    monkeypatch.setattr(store, "recall", contaminated)
    assert compile_context(store, p, "root", **kwargs) == baseline

    def bad_status(*args, **kw):
        data = original(*args, **kw)
        data["context"][0]["dependency_network"]["review"]["status"] = "no_structural_alert"
        return data

    monkeypatch.setattr(store, "recall", bad_status)
    with pytest.raises(ValueError, match="Invalid dependency review status"):
        compile_context(store, p, "root", **kwargs)
    with pytest.raises(ValueError, match="requires network_depth"):
        compile_context(store, p, "root", include_review=True)
    with pytest.raises(ValueError, match="boolean"):
        compile_context(store, p, "root", **{**kwargs, "include_review": 1})


def _local_commit(store, p, refs=()):
    from memory_server.responsibility import ResponsibilityLedger
    return ResponsibilityLedger(store).commit(
        p, expected_digest=None, task_id="synthetic-task",
        goal="Synthetic private goal", next_action="Synthetic next action",
        blockers=["Synthetic blocker"], source_revision="a" * 40,
        cognitive_refs=sorted(refs))


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_responsibility_context_mandatory_exact_bindings(projects, fmt):
    store, p, q = projects
    asset = put(store, p, "bound", "Unmatched required premise")
    rule = put(store, p, "rule", "Required constraint", "constraint")
    ref = lambda a: "cognitive:{asset_id}@{revision}:{digest}".format(**a)
    record = _local_commit(store, p, [ref(asset), ref(rule)])
    put(store, p, "optional", "keyword optional")
    put(store, p, "challenge", "Unmatched challenge", "counterexample", [ref(asset)])
    _local_commit(store, q)
    result = compile_context(store, p, "keyword", candidate_limit=0,
                             output_format=fmt, include_responsibility=True)
    data = decode(result)
    assert data["schema"] == "cogcontinuum/context/7"
    assert data["responsibility"] == record
    assert [a["asset_id"] for a in data["context"]] == ["bound"]
    assert [a["asset_id"] for a in data["constraints"]] == ["rule"]
    assert data["conflicts"][0]["status"] == "declared_challenge"
    assert data["omitted_due_to_budget"] == 0
    assert compile_context(store, p, "keyword", candidate_limit=0, output_format=fmt,
                           include_responsibility=True, max_bytes=result["bytes"]) == result
    with pytest.raises(ContextBudgetError):
        compile_context(store, p, "keyword", candidate_limit=0, output_format=fmt,
                        include_responsibility=True, max_bytes=result["bytes"] - 1)
    regular = decode(compile_context(store, p, "keyword", candidate_limit=0))
    assert "responsibility" not in regular and regular["context"] == []


@pytest.mark.parametrize("change", ["revision", "constraint", "damage"])
def test_responsibility_context_rejects_changed_or_damaged_state(projects, change):
    store, p, q = projects
    asset = put(store, p, "bound", "Original premise")
    _local_commit(store, p, ["cognitive:{asset_id}@{revision}:{digest}".format(**asset)])
    if change == "revision":
        store.put(p, "bound", "method", "Revised premise", "Synthetic rationale",
                  ["synthetic-reference"], expected_revision=1)
    elif change == "constraint":
        put(store, p, "rule", "New constraint", "constraint")
    else:
        with store.db.conn:
            store.db.conn.execute("UPDATE cognitive_responsibility_head SET digest=? WHERE project_id=?",
                                  ("0" * 64, p))
    with pytest.raises(CognitiveIntegrityError if change == "damage" else ValueError):
        compile_context(store, p, "task", include_responsibility=True)
    with pytest.raises(ValueError, match="No active responsibility"):
        compile_context(store, q, "task", include_responsibility=True)
    assert "responsibility" not in decode(compile_context(store, p, "task"))


def test_responsibility_context_uses_one_verified_snapshot(projects, monkeypatch):
    from memory_server import cognitive_store, responsibility
    store, p, _ = projects
    _local_commit(store, p)
    snapshots = []
    original = cognitive_store._verified_history
    verify = responsibility._verify

    def history(conn, project_id, *args, **kwargs):
        assert conn.in_transaction
        snapshots.append(kwargs["revision_index"])
        return original(conn, project_id, *args, **kwargs)

    def ledger(conn, project_id, index):
        assert conn.in_transaction and len(snapshots) == 1 and index is snapshots[0]
        return verify(conn, project_id, index)

    monkeypatch.setattr(cognitive_store, "_verified_history", history)
    monkeypatch.setattr(responsibility, "_verify", ledger)
    result = compile_context(store, p, "task", include_responsibility=True)
    assert decode(result)["responsibility"]["sequence"] == 1
    assert len(snapshots) == 1 and not store.db.conn.in_transaction
    with pytest.raises(ValueError, match="boolean"):
        compile_context(store, p, "task", include_responsibility=1)
    with pytest.raises(ValueError, match="detached historical"):
        compile_context(store, p, "task", include_responsibility=True, historical_digests=["a"*64],
                        disclose_history=True)
