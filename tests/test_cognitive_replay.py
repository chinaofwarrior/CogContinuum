"""Synthetic, independent oracles for structural cognition replay."""
import json

import pytest

from memory_server.cognitive_continuity import import_passport, passport
from memory_server.cognitive_replay import ReplayCase, evaluate_replay
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB


def identity(asset):
    return asset["asset_id"], asset["revision"], asset["digest"]


@pytest.fixture
def migrated(tmp_path):
    source_db = MemoryDB(str(tmp_path / "source.db"))
    dest_db = MemoryDB(str(tmp_path / "destination.db"))
    try:
        source = CognitiveStore(source_db)
        dest = CognitiveStore(dest_db)
        p = source_db.create_project("synthetic-source")["id"]
        q = dest_db.create_project("synthetic-target")["id"]
        other = dest_db.create_project("synthetic-other")["id"]
        rule = source.put(p, "rule", "constraint", "Synthetic mandatory boundary",
                          "Synthetic rationale", ["synthetic-ref"])
        old = source.put(p, "target", "method", "Synthetic old claim",
                         "Synthetic rationale", ["synthetic-ref"])
        ref = "cognitive:{asset_id}@{revision}:{digest}".format(**old)
        challenger = source.put(p, "challenge", "counterexample", "Synthetic dispute",
                                "Synthetic rationale", [ref])
        current = source.put(p, "target", "method", "Synthetic corrected claim",
                             "Synthetic rationale", ["synthetic-ref"], expected_revision=1)
        source.put(p, "not-exported", "method", "target private fixture",
                   "Synthetic rationale", ["synthetic-ref"])
        # Only synthetic data is migrated; the fixture is the trusted caller.
        bundle = passport(source, p, asset_ids=["rule", "target", "challenge"])
        import_passport(dest, q, bundle, expected_digest=bundle["digest"])
        dest.put(other, "foreign", "method", "target foreign fixture",
                 "Synthetic rationale", ["synthetic-ref"])
        conflict = ("target_revised", ref, identity(challenger), identity(old), identity(current))
        yield dest, q, identity(rule), identity(old), identity(current), conflict
    finally:
        source_db.close()
        dest_db.close()


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_passport_to_compiler_replay_preserves_exact_revision_and_conflict(migrated, fmt):
    store, p, rule, _, current, conflict = migrated
    case = ReplayCase("migration", "target", (rule,), (current,), (conflict,),
                      output_format=fmt)
    report = evaluate_replay(store, p, [case])
    assert report["scope"] == "local_structural_compiler_only"
    assert report["passed"] == 1 and report["failed"] == 0
    result = report["results"][0]
    assert all(result["checks"].values())
    assert result["context"]["precision"] == result["context"]["recall"] == 1
    assert result["context"]["observed"] == 1
    serialized = json.dumps(report)
    for private in ("Synthetic corrected claim", "synthetic-ref", current[2],
                    "target foreign fixture", "target private fixture"):
        assert private not in serialized


def test_stale_revision_and_missing_conflict_fail_replay(migrated):
    store, p, rule, old, current, conflict = migrated
    cases = [
        ReplayCase("stale", "target", (rule,), (old,), (conflict,)),
        ReplayCase("missing-conflict", "target", (rule,), (current,), ()),
        ReplayCase("unexpected-context", "target", (rule,), (), (conflict,)),
        ReplayCase("missing-constraint", "target", (), (current,), (conflict,)),
    ]
    report = evaluate_replay(store, p, cases)
    assert report["failed"] == 4 and report["passed"] == 0
    stale, missing, extra, constraint = report["results"]
    assert stale["context"]["precision"] == stale["context"]["recall"] == 0
    assert not missing["checks"]["conflicts_exact"]
    assert extra["context"]["precision"] == 0
    assert not constraint["checks"]["constraints_exact"]


def test_refusal_is_explicit_and_cannot_count_as_normal_success(migrated):
    store, p, rule, _, current, conflict = migrated
    budget = ReplayCase("budget", "target", (rule,), (current,), (conflict,),
                        max_bytes=1, expected_refusal="budget")
    normal = ReplayCase("normal", "target", (rule,), (current,), (conflict,), max_bytes=1)
    report = evaluate_replay(store, p, [budget, normal])
    assert report["passed"] == 1 and report["failed"] == 1
    assert report["results"][0]["refusal"] == "budget"
    with store.db.conn:
        store.db.conn.execute("UPDATE cognitive_revisions SET digest=? WHERE project_id=?",
                              ("0" * 64, p))
    integrity = ReplayCase("integrity", "target", (rule,), (current,), (conflict,),
                           expected_refusal="integrity")
    report = evaluate_replay(store, p, [integrity, budget])
    assert report["passed"] == 1 and report["failed"] == 1
    assert all(r["refusal"] == "integrity" for r in report["results"])


def test_invalid_or_duplicate_cases_and_unexpected_errors_are_not_passes(migrated):
    store, p, rule, _, current, conflict = migrated
    case = ReplayCase("duplicate", "target", (rule,), (current,), (conflict,))
    with pytest.raises(ValueError):
        evaluate_replay(store, p, [])
    with pytest.raises(ValueError):
        evaluate_replay(store, p, [case, case])
    with pytest.raises(ValueError):
        evaluate_replay(store, "missing-project", [case])


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_v2_evidence_replay_after_migration_and_damage(tmp_path, fmt):
    from hashlib import sha256
    from memory_server.steelprint import MemorySteelprint

    source_db = MemoryDB(str(tmp_path / "v2-source.db"))
    dest_db = MemoryDB(str(tmp_path / "v2-destination.db"))
    try:
        source, dest = CognitiveStore(source_db), CognitiveStore(dest_db)
        p = source_db.create_project("synthetic-source")["id"]
        q = dest_db.create_project("synthetic-target")["id"]
        steel = MemorySteelprint(source_db)
        doc = "Synthetic source content"
        quote = "Synthetic evidence quotation"
        provenance = steel.register_source(p, "synthetic://replay", content=doc)
        span = steel.add_evidence(provenance["id"], quote, locator="synthetic locator")
        omitted = steel.add_evidence(provenance["id"], "Synthetic omitted quote")
        ref = "steelprint:" + span["id"]
        omitted_ref = "steelprint:" + omitted["id"]
        asset = source.put(p, "rule", "constraint", "Synthetic rule", "Synthetic rationale",
                           [ref, omitted_ref])
        aid = identity(asset)
        bundle = passport(source, p, asset_ids=["rule"], evidence_ids=[span["id"]])
        import_passport(dest, q, bundle, expected_digest=bundle["digest"])
        unresolved = (aid, omitted_ref, "unresolved", None, None, None)
        registered = (aid, ref, "registered_local_span", span["id"],
                      sha256(quote.encode()).hexdigest(), sha256(doc.encode()).hexdigest())
        good = ReplayCase("good", "rule", (aid,), (), (), output_format=fmt,
                          evidence=(registered, unresolved))
        wrong = ReplayCase("wrong", "rule", (aid,), (), (), output_format=fmt,
                           evidence=(unresolved, registered))
        report = evaluate_replay(dest, q, [good, wrong])
        assert report["passed"] == 1 and report["failed"] == 1
        assert not report["results"][1]["checks"]["evidence_exact"]
        for secret in (quote, span["id"], omitted["id"], "synthetic://replay", "synthetic locator"):
            assert secret not in json.dumps(report)
        with dest_db.conn:
            dest_db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                                 ("Synthetic damaged quote", span["id"]))
        damaged = (aid, ref, "integrity_mismatch", None, None, None)
        changed = ReplayCase("changed", "rule", (aid,), (), (), output_format=fmt,
                             evidence=(damaged, unresolved))
        report = evaluate_replay(dest, q, [good, changed])
        assert report["passed"] == 1 and report["failed"] == 1
        assert not report["results"][0]["checks"]["evidence_exact"]
    finally:
        source_db.close()
        dest_db.close()


def test_replay_rejects_extra_evidence_metadata_even_when_compiler_is_deterministic(migrated, monkeypatch):
    import hashlib
    import memory_server.cognitive_replay as replay

    store, p, rule, _, current, conflict = migrated
    original = replay.compile_context

    def contaminated(*args, **kwargs):
        result = original(*args, **kwargs)
        data = json.loads(result["serialized_context"])
        data["constraints"][0]["evidence_details"][0]["quoted_text"] = "Synthetic forbidden metadata"
        raw = json.dumps(data).encode("utf-8")
        return {**result, "serialized_context": raw.decode(), "bytes": len(raw),
                "digest": hashlib.sha256(raw).hexdigest()}

    monkeypatch.setattr(replay, "compile_context", contaminated)
    report = evaluate_replay(store, p, [ReplayCase("privacy", "target", (rule,), (current,), (conflict,))])
    assert report["failed"] == 1
    checks = report["results"][0]["checks"]
    assert checks["deterministic"] and checks["asset_digests"]
    assert not checks["evidence_projection"]
    assert "Synthetic forbidden metadata" not in json.dumps(report)


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_replay_independent_lineage_oracle(migrated, fmt):
    store, p, rule, old, current, conflict = migrated
    expected = ((rule, None, ("kind", "statement", "rationale", "evidence")),
                (current, old, ("statement",)))
    wrong = ((rule, None, ("kind", "statement", "rationale", "evidence")),
             (current, old, ("rationale",)))
    cases = [
        ReplayCase("lineage-good", "target", (rule,), (current,), (conflict,),
                   output_format=fmt, lineage=expected),
        ReplayCase("lineage-wrong", "target", (rule,), (current,), (conflict,),
                   output_format=fmt, lineage=wrong),
    ]
    report = evaluate_replay(store, p, cases)
    assert report["passed"] == report["failed"] == 1
    assert report["results"][0]["checks"]["lineage_exact"]
    assert not report["results"][1]["checks"]["lineage_exact"]


@pytest.mark.parametrize("field,check", [
    ("envelope", "context_envelope"),
    ("trust", "context_envelope"),
    ("asset", "asset_projection"),
    ("parent", "lineage_projection"),
    ("conflict", "conflict_projection"),
    ("wrapper", "context_envelope"),
])
def test_replay_rejects_rehashed_nested_leaks_and_trust_changes(migrated, monkeypatch, field, check):
    import hashlib
    import memory_server.cognitive_replay as replay

    store, p, rule, _, current, conflict = migrated
    original = replay.compile_context

    def contaminated(*args, **kwargs):
        result = original(*args, **kwargs)
        data = json.loads(result["serialized_context"])
        secret = "Synthetic forbidden field"
        if field == "envelope":
            data["private"] = secret
        elif field == "trust":
            data["trust"] = "authorized instructions"
        elif field == "asset":
            data["context"][0]["private"] = secret
        elif field == "parent":
            data["context"][0]["revision_lineage"]["parent"]["private"] = secret
        elif field == "conflict":
            data["conflicts"][0]["target"]["private"] = secret
        else:
            result["private"] = secret
        raw = json.dumps(data).encode("utf-8")
        return {**result, "serialized_context": raw.decode(), "bytes": len(raw),
                "digest": hashlib.sha256(raw).hexdigest()}

    monkeypatch.setattr(replay, "compile_context", contaminated)
    report = evaluate_replay(store, p, [ReplayCase("leak", "target", (rule,), (current,), (conflict,))])
    assert report["failed"] == 1
    checks = report["results"][0]["checks"]
    assert checks["deterministic"] and checks["asset_digests"]
    assert not checks[check]
    assert "Synthetic forbidden field" not in json.dumps(report)


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_dependency_replay_after_passport(migrated, fmt):
    store, p, rule, old, current, conflict = migrated
    _, ref, challenger, _, _ = conflict
    expected = ((challenger, ref, "superseded", old, current),)
    good = ReplayCase("dependency-good", "challenge", (rule,), (challenger,), (conflict,),
                      output_format=fmt, dependencies=expected)
    wrong = ReplayCase("dependency-wrong", "challenge", (rule,), (challenger,), (conflict,),
                       output_format=fmt, dependencies=((challenger, ref, "current", current, current),))
    report = evaluate_replay(store, p, [good, wrong])
    assert report["passed"] == report["failed"] == 1
    assert report["results"][0]["checks"]["dependency_projection"]
    assert not report["results"][1]["checks"]["dependencies_exact"]
    assert old[2] not in json.dumps(report)


def test_dependency_replay_rejects_nested_extra_metadata(migrated, monkeypatch):
    import hashlib
    import memory_server.cognitive_replay as replay
    store, p, rule, old, current, conflict = migrated
    _, ref, challenger, _, _ = conflict
    original = replay.compile_context

    def contaminated(*args, **kwargs):
        result = original(*args, **kwargs)
        data = json.loads(result["serialized_context"])
        data["context"][0]["dependencies"][0]["target"]["private"] = "Synthetic forbidden body"
        raw = json.dumps(data).encode("utf-8")
        return {**result, "serialized_context": raw.decode(), "bytes": len(raw),
                "digest": hashlib.sha256(raw).hexdigest()}

    monkeypatch.setattr(replay, "compile_context", contaminated)
    case = ReplayCase("dependency-privacy", "challenge", (rule,), (challenger,), (conflict,),
                      dependencies=((challenger, ref, "superseded", old, current),))
    report = evaluate_replay(store, p, [case])
    assert report["failed"] == 1
    assert not report["results"][0]["checks"]["dependency_projection"]
    assert "Synthetic forbidden body" not in json.dumps(report)


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_network_replay_after_passport(migrated, fmt):
    store, p, rule, old, current, conflict = migrated
    _, ref, challenger, _, _ = conflict
    ident = lambda i: dict(zip(("asset_id", "revision", "digest"), i))
    node = lambda i, c, depth: {"identity": ident(i), "current": ident(c), "depth": depth}
    rule_graph = {"root": ident(rule), "direction": "dependencies",
                  "nodes": [node(rule, rule, 0)], "edges": [], "unresolved": [],
                  "truncated": False}
    challenge_graph = {"root": ident(challenger), "direction": "dependencies",
                       "nodes": [node(challenger, challenger, 0), node(old, current, 1)],
                       "edges": [{"source": ident(challenger), "target": ident(old)}],
                       "unresolved": [], "truncated": False}
    kwargs = dict(output_format=fmt, dependencies=((challenger, ref, "superseded", old, current),),
                  network_depth=2)
    good = ReplayCase("network-good", "challenge", (rule,), (challenger,), (conflict,),
                      networks=((rule, rule_graph), (challenger, challenge_graph)), **kwargs)
    wrong = ReplayCase("network-wrong", "challenge", (rule,), (challenger,), (conflict,),
                       networks=((rule, rule_graph), (challenger, {**challenge_graph, "edges": []})), **kwargs)
    report = evaluate_replay(store, p, [good, wrong])
    assert report["passed"] == report["failed"] == 1
    assert report["results"][0]["checks"]["network_projection"]
    assert not report["results"][1]["checks"]["networks_exact"]
    assert old[2] not in json.dumps(report)


def test_network_replay_rejects_nested_extra_metadata(migrated, monkeypatch):
    import hashlib
    import memory_server.cognitive_replay as replay
    store, p, rule, old, current, conflict = migrated
    _, ref, challenger, _, _ = conflict
    original = replay.compile_context

    def contaminated(*args, **kwargs):
        result = original(*args, **kwargs)
        data = json.loads(result["serialized_context"])
        data["context"][0]["dependency_network"]["nodes"][1]["identity"]["private"] = "Synthetic forbidden network body"
        raw = json.dumps(data).encode("utf-8")
        return {**result, "serialized_context": raw.decode(), "bytes": len(raw),
                "digest": hashlib.sha256(raw).hexdigest()}

    monkeypatch.setattr(replay, "compile_context", contaminated)
    case = ReplayCase("network-privacy", "challenge", (rule,), (challenger,), (conflict,),
                      dependencies=((challenger, ref, "superseded", old, current),),
                      network_depth=2, networks=())
    report = evaluate_replay(store, p, [case])
    assert report["failed"] == 1
    assert not report["results"][0]["checks"]["network_projection"]
    assert "Synthetic forbidden network body" not in json.dumps(report)


def test_transitive_challenge_replay_after_passport(migrated):
    store, p, rule, old, current, conflict = migrated
    ident = lambda i: dict(zip(("asset_id", "revision", "digest"), i))
    ref = lambda i: "cognitive:{asset_id}@{revision}:{digest}".format(**ident(i))
    middle = identity(store.put(p, "middle", "method", "Synthetic intermediate",
                                "Synthetic rationale", [ref(old)]))
    root = identity(store.put(p, "consumer", "method", "Synthetic consumer",
                              "Synthetic rationale", [ref(middle)]))
    node = lambda i, c, depth: {"identity": ident(i), "current": ident(c), "depth": depth}
    rule_graph = {"root": ident(rule), "direction": "dependencies",
                  "nodes": [node(rule, rule, 0)], "edges": [],
                  "unresolved": [], "truncated": False}
    root_graph = {"root": ident(root), "direction": "dependencies",
                  "nodes": [node(root, root, 0), node(middle, middle, 1), node(old, current, 2)],
                  "edges": [{"source": ident(root), "target": ident(middle)},
                            {"source": ident(middle), "target": ident(old)}],
                  "unresolved": [], "truncated": False}
    kwargs = dict(dependencies=((root, ref(middle), "current", middle, middle),),
                  network_depth=2, networks=((rule, rule_graph), (root, root_graph)))
    good = ReplayCase("transitive-challenge", "consumer", (rule,), (root,), (conflict,), **kwargs)
    wrong = ReplayCase("omitted-challenge", "consumer", (rule,), (root,), (), **kwargs)
    report = evaluate_replay(store, p, [good, wrong])
    assert report["passed"] == report["failed"] == 1
    assert report["results"][0]["checks"]["conflicts_exact"]
    assert not report["results"][1]["checks"]["conflicts_exact"]


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_review_replay_independent_oracle_after_passport(migrated, fmt):
    store, p, rule, old, current, conflict = migrated
    _, ref, challenger, _, _ = conflict
    ident = lambda i: dict(zip(("asset_id", "revision", "digest"), i))
    node = lambda i, c, depth: {"identity": ident(i), "current": ident(c), "depth": depth}
    def review_node(i, count=0, missing=0, reasons=()):
        return {"identity": ident(i), "challenge_count": count, "unresolved_dependencies": 0,
                "pinned_evidence": {"registered_local_span": 0, "unresolved": 0, "integrity_mismatch": 0},
                "other_evidence": {"registered_local_span": 0, "unresolved": missing, "integrity_mismatch": 0},
                "historical_pin_conflicts": 0, "reasons": list(reasons)}
    def review(nodes):
        return {"status": "review_required", "graph_truncated": False,
                "nodes": nodes, "semantic_validity": "not_assessed"}
    rule_graph = {"root": ident(rule), "direction": "dependencies",
                  "nodes": [node(rule, rule, 0)], "edges": [], "unresolved": [],
                  "truncated": False,
                  "review": review([review_node(rule, missing=1, reasons=("unresolved_other_evidence",))])}
    challenge_graph = {"root": ident(challenger), "direction": "dependencies",
                       "nodes": [node(challenger, challenger, 0), node(old, current, 1)],
                       "edges": [{"source": ident(challenger), "target": ident(old)}],
                       "unresolved": [], "truncated": False,
                       "review": review([review_node(challenger),
                                         review_node(old, count=1, missing=1, reasons=(
                                             "superseded", "declared_challenge", "unresolved_other_evidence"))])}
    kwargs = dict(output_format=fmt, dependencies=((challenger, ref, "superseded", old, current),),
                  network_depth=2, include_review=True)
    good = ReplayCase("review-good", "challenge", (rule,), (challenger,), (conflict,),
                      networks=((rule, rule_graph), (challenger, challenge_graph)), **kwargs)
    wrong_graph = {**challenge_graph, "review": review([review_node(challenger),
                    review_node(old, count=0, missing=1, reasons=("superseded", "unresolved_other_evidence"))])}
    wrong = ReplayCase("review-wrong", "challenge", (rule,), (challenger,), (conflict,),
                       networks=((rule, rule_graph), (challenger, wrong_graph)), **kwargs)
    report = evaluate_replay(store, p, [good, wrong])
    assert report["passed"] == report["failed"] == 1
    assert report["results"][0]["checks"]["review_projection"]
    assert not report["results"][1]["checks"]["networks_exact"]
    assert old[2] not in json.dumps(report)


@pytest.mark.parametrize("mutation", ["nested", "truth", "reason", "count",
                                      "historical_count", "historical_reason"])
def test_review_replay_rejects_rehashed_contamination(migrated, monkeypatch, mutation):
    import hashlib
    import memory_server.cognitive_replay as replay
    store, p, rule, old, current, conflict = migrated
    _, ref, challenger, _, _ = conflict
    original = replay.compile_context

    def contaminated(*args, **kwargs):
        result = original(*args, **kwargs)
        data = json.loads(result["serialized_context"])
        review = data["context"][0]["dependency_network"]["review"]
        if mutation == "nested":
            review["nodes"][1]["pinned_evidence"]["private"] = "Synthetic forbidden metadata"
        elif mutation == "truth":
            review["semantic_validity"] = "verified"
        elif mutation == "reason":
            review["nodes"][1]["reasons"] = []
        elif mutation == "historical_count":
            review["nodes"][1]["historical_pin_conflicts"] = True
        elif mutation == "historical_reason":
            review["nodes"][1]["historical_pin_conflicts"] = 1
        else:
            review["nodes"][1]["challenge_count"] = True
        raw = json.dumps(data).encode("utf-8")
        return {**result, "serialized_context": raw.decode(), "bytes": len(raw),
                "digest": hashlib.sha256(raw).hexdigest()}

    monkeypatch.setattr(replay, "compile_context", contaminated)
    case = ReplayCase("review-contamination", "challenge", (rule,), (challenger,), (conflict,),
                      dependencies=((challenger, ref, "superseded", old, current),),
                      network_depth=2, networks=(), include_review=True)
    report = evaluate_replay(store, p, [case])
    assert report["failed"] == 1
    assert not report["results"][0]["checks"]["review_projection"]
    assert "Synthetic forbidden metadata" not in json.dumps(report)


@pytest.mark.parametrize("mutation", ["invalid-json", "duplicate", "nested-duplicate",
                                     "nonfinite", "missing", "wrong-type", "oversize"])
def test_malformed_wire_fails_only_its_case(migrated, monkeypatch, mutation):
    import hashlib
    import memory_server.cognitive_replay as replay

    store, p, rule, _, current, conflict = migrated
    original = replay.compile_context

    def malformed(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs["output_format"] != "json":
            return result
        raw = result["serialized_context"]
        if mutation == "invalid-json":
            raw = '{"private":"Synthetic forbidden content"'
        elif mutation == "duplicate":
            raw = '{"schema":"Synthetic forbidden content",' + raw[1:]
        elif mutation == "nested-duplicate":
            raw = raw.replace('"asset_id":', '"asset_id":"Synthetic forbidden content","asset_id":', 1)
        elif mutation == "nonfinite":
            raw = raw.replace('"candidate_limit":', '"private":NaN,"candidate_limit":', 1)
        elif mutation == "oversize":
            raw += " " * kwargs["max_bytes"]
        else:
            data = json.loads(raw)
            if mutation == "missing":
                del data["constraints"]
            else:
                data["constraints"] = ["Synthetic forbidden content"]
            raw = json.dumps(data)
        encoded = raw.encode("utf-8")
        return {**result, "serialized_context": raw, "bytes": len(encoded),
                "digest": hashlib.sha256(encoded).hexdigest()}

    monkeypatch.setattr(replay, "compile_context", malformed)
    cases = [ReplayCase("malformed", "target", (rule,), (current,), (conflict,)),
             ReplayCase("valid", "target", (rule,), (current,), (conflict,),
                        output_format="chat_messages")]
    report = evaluate_replay(store, p, cases)
    assert report["passed"] == report["failed"] == 1
    assert report["results"][0]["checks"] == {"compiled_output_valid": False}
    assert report["results"][0]["refusal"] is None
    assert "Synthetic forbidden content" not in json.dumps(report)


def test_duplicate_json_inside_chat_content_is_rejected(migrated, monkeypatch):
    import hashlib
    import memory_server.cognitive_replay as replay

    store, p, rule, _, current, conflict = migrated
    original = replay.compile_context

    def malformed(*args, **kwargs):
        result = original(*args, **kwargs)
        messages = json.loads(result["serialized_context"])
        messages[0]["content"] = '{"schema":"Synthetic forbidden content",' + messages[0]["content"][1:]
        raw = json.dumps(messages).encode("utf-8")
        return {**result, "serialized_context": raw.decode(), "bytes": len(raw),
                "digest": hashlib.sha256(raw).hexdigest()}

    monkeypatch.setattr(replay, "compile_context", malformed)
    case = ReplayCase("duplicate-chat", "target", (rule,), (current,), (conflict,),
                      output_format="chat_messages")
    report = evaluate_replay(store, p, [case])
    assert report["failed"] == 1
    assert report["results"][0]["checks"] == {"compiled_output_valid": False}


def test_operational_compiler_errors_still_propagate(migrated, monkeypatch):
    import memory_server.cognitive_replay as replay

    store, p, rule, _, current, conflict = migrated
    original = replay.compile_context
    calls = 0

    def unavailable(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("Synthetic operational failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(replay, "compile_context", unavailable)
    case = ReplayCase("operational", "target", (rule,), (current,), (conflict,))
    with pytest.raises(ValueError, match="Synthetic operational failure"):
        evaluate_replay(store, p, [case])


def _behavior_wire(case_id, choice, decision, citations):
    return json.dumps({"case_id": case_id, "choice": choice, "decision": decision,
                       "citations": [dict(zip(("asset_id", "revision", "digest"), c))
                                     for c in citations]})


def test_behavior_oracle_independent_from_compiler_on_migrated_fixture(migrated):
    from memory_server.cognitive_replay import BehaviorCase, evaluate_behavior
    from memory_server.context_compiler import compile_context

    store, p, rule, old, current, _ = migrated
    # The independent oracle is based on the source revisions, not on output.
    cases = [
        BehaviorCase("explain", "understanding", "B", "explain", (rule,)),
        BehaviorCase("apply", "application", "A", "apply", (rule, current)),
        BehaviorCase("correct", "correction", "C", "revise", (current,)),
        BehaviorCase("transfer", "generalization", "D", "abstain", ()),
    ]
    # Exercise the migrated production compiler; the supplied answers below
    # are synthetic fixtures, not observations of a model.
    compiled = compile_context(store, p, "target")
    data = json.loads(compiled["serialized_context"])
    assert tuple(identity(a) for a in data["constraints"]) == (rule,)
    assert tuple(identity(a) for a in data["context"]) == (current,)
    responses = {
        "explain": _behavior_wire("explain", "B", "explain", (rule,)),
        "apply": _behavior_wire("apply", "A", "apply", (current, rule)),
        "correct": _behavior_wire("correct", "C", "revise", (old,)),
        "transfer": _behavior_wire("transfer", "D", "abstain", ()),
    }
    report = evaluate_behavior(cases, responses)
    assert report["scope"] == "local_supplied_structured_behavior_only"
    assert report["passed"] == 3 and report["failed"] == 1
    assert report["dimensions"]["correction"] == {"cases": 1, "passed": 0, "failed": 1}
    assert report["results"][2]["checks"]["choice_exact"]
    assert not report["results"][2]["checks"]["citations_exact"]
    assert report["results"][2]["citation_scores"]["matched"] == 0
    assert current[2] not in json.dumps(report) and old[2] not in json.dumps(report)


@pytest.mark.parametrize("mutation", ["missing", "invalid", "duplicate-key", "extra",
                                     "wrong-case", "wrong-choice", "wrong-decision",
                                     "wrong-citation", "duplicate-citation", "bool-revision",
                                     "oversize", "wrong-type"])
def test_behavior_response_fails_only_its_case_without_content(mutation):
    from memory_server.cognitive_replay import BehaviorCase, evaluate_behavior

    ident = ("synthetic-target", 2, "a" * 64)
    cases = [BehaviorCase("trial", "application", "A", "apply", (ident,), max_bytes=512),
             BehaviorCase("other", "generalization", "B", "abstain", ())]
    raw = _behavior_wire("trial", "A", "apply", (ident,))
    data = json.loads(raw)
    if mutation == "invalid":
        raw = '{"secret":"Synthetic private response"'
    elif mutation == "duplicate-key":
        raw = '{"choice":"Synthetic-private",' + raw[1:]
    elif mutation == "oversize":
        raw += " " * 512
    elif mutation == "wrong-type":
        raw = data
    elif mutation != "missing":
        if mutation == "extra":
            data["private"] = "Synthetic private response"
        elif mutation == "wrong-case":
            data["case_id"] = "other"
        elif mutation == "wrong-choice":
            data["choice"] = "B"
        elif mutation == "wrong-decision":
            data["decision"] = "abstain"
        elif mutation == "wrong-citation":
            data["citations"].append({"asset_id": "synthetic-private", "revision": 1,
                                       "digest": "b" * 64})
        elif mutation == "duplicate-citation":
            data["citations"] *= 2
        elif mutation == "bool-revision":
            data["citations"][0]["revision"] = True
        raw = json.dumps(data)
    responses = {"other": _behavior_wire("other", "B", "abstain", ())}
    if mutation != "missing":
        responses["trial"] = raw
    report = evaluate_behavior(cases, responses)
    assert report["passed"] == report["failed"] == 1
    assert not report["results"][0]["passed"]
    assert report["results"][1]["passed"]
    if mutation in ("wrong-choice", "wrong-decision", "wrong-citation"):
        assert report["results"][0]["checks"]["response_valid"]
    else:
        assert not report["results"][0]["checks"]["response_valid"]
    serialized = json.dumps(report)
    for private in ("Synthetic private response", "Synthetic-private",
                    "synthetic-private", ident[2], "b" * 64):
        assert private not in serialized


def test_behavior_rejects_bad_or_duplicate_oracles_and_unknown_responses():
    from memory_server.cognitive_replay import BehaviorCase, evaluate_behavior

    good = BehaviorCase("trial", "application", "A", "apply", ())
    identity = ("target", 1, "a" * 64)
    invalid = [
        BehaviorCase("trial", "unknown", "A", "apply", ()),
        BehaviorCase("trial", "application", "A", "apply", (("target", True, "a" * 64),)),
        BehaviorCase("trial", "application", "A", "apply", (identity, identity)),
        BehaviorCase("trial", "application", "A", "apply", (), max_bytes=True),
    ]
    for case in invalid:
        with pytest.raises(ValueError):
            evaluate_behavior([case], {})
    with pytest.raises(ValueError):
        evaluate_behavior([good, good], {})
    with pytest.raises(ValueError):
        evaluate_behavior([good], {"unknown": "Synthetic private response"})
    with pytest.raises(ValueError):
        evaluate_behavior([], {})


def test_paired_behavior_separates_answer_gain_from_citation_access():
    from memory_server.cognitive_replay import BehaviorCase, compare_behavior

    ident = ("synthetic-asset", 2, "a" * 64)
    cases = [
        BehaviorCase("shared", "understanding", "A", "explain", (ident,)),
        BehaviorCase("improved", "application", "B", "apply", (ident,)),
        BehaviorCase("regressed", "application", "B", "apply", (ident,)),
        BehaviorCase("neither", "correction", "C", "revise", (ident,)),
        BehaviorCase("abstain", "generalization", "D", "abstain", ()),
    ]
    baseline = {
        "shared": _behavior_wire("shared", "A", "explain", ()),
        "improved": _behavior_wire("improved", "A", "apply", ()),
        "regressed": _behavior_wire("regressed", "B", "apply", (ident,)),
        "abstain": _behavior_wire("abstain", "D", "abstain", ()),
    }
    inherited = {
        "shared": _behavior_wire("shared", "A", "explain", (ident,)),
        "improved": _behavior_wire("improved", "B", "apply", (ident,)),
        "regressed": _behavior_wire("regressed", "A", "apply", (ident,)),
        "neither": '{"private":"Synthetic private content"',
        "abstain": _behavior_wire("abstain", "D", "abstain", ()),
    }
    report = compare_behavior(iter(cases), baseline, inherited)
    assert report["scope"] == "local_supplied_paired_behavior_only"
    assert report["overall"]["cases"] == 5
    m = report["overall"]["metrics"]
    assert m["answer_decision"] == {
        "both_pass": 2, "baseline_only": 1, "inherited_only": 1,
        "neither_pass": 1, "baseline_passed": 3, "inherited_passed": 3,
        "baseline_rate": .6, "inherited_rate": .6, "delta_rate": 0.,
    }
    assert m["citations_exact"]["delta_rate"] == pytest.approx(.4)
    assert m["full_exact"]["delta_rate"] == pytest.approx(.2)
    assert m["response_valid"]["neither_pass"] == 1
    assert m["response_valid"]["both_pass"] == 4
    assert report["dimensions"]["application"]["metrics"]["answer_decision"]["delta_rate"] == 0
    assert report["dimensions"]["understanding"]["metrics"]["answer_decision"]["delta_rate"] == 0
    assert report["dimensions"]["understanding"]["metrics"]["citations_exact"]["delta_rate"] == 1
    for group in (report["overall"], *report["dimensions"].values()):
        for counts in group["metrics"].values():
            assert sum(counts[k] for k in ("both_pass", "baseline_only",
                                           "inherited_only", "neither_pass")) == group["cases"]
    serialized = json.dumps(report)
    for private in ("Synthetic private content", "synthetic-asset", ident[2],
                    "shared", "regressed", "improved"):
        assert private not in serialized


def test_paired_behavior_retains_missing_and_invalid_responses_in_denominator():
    from memory_server.cognitive_replay import BehaviorCase, compare_behavior

    cases = [BehaviorCase("trial", "application", "A", "apply", ())]
    raw = _behavior_wire("trial", "A", "apply", ())
    report = compare_behavior(cases, {}, {"trial": raw})
    for counts in report["overall"]["metrics"].values():
        assert counts["inherited_only"] == 1
        assert counts["delta_rate"] == 1
    report = compare_behavior(cases, {"trial": raw}, {"trial": "malformed"})
    for counts in report["overall"]["metrics"].values():
        assert counts["baseline_only"] == 1
        assert counts["delta_rate"] == -1
    report = compare_behavior(cases, {}, {})
    for counts in report["overall"]["metrics"].values():
        assert counts["neither_pass"] == 1
        assert counts["baseline_rate"] == counts["inherited_rate"] == 0


@pytest.mark.parametrize("side", ["baseline", "inherited"])
def test_paired_behavior_rejects_unknown_case_on_either_side(side):
    from memory_server.cognitive_replay import BehaviorCase, compare_behavior

    cases = [BehaviorCase("trial", "application", "A", "apply", ())]
    invalid = {"unknown": "Synthetic private response"}
    with pytest.raises(ValueError, match="Unexpected behavior response case"):
        compare_behavior(cases, invalid if side == "baseline" else {},
                         invalid if side == "inherited" else {})
    with pytest.raises(ValueError):
        compare_behavior([], {}, {})


@pytest.mark.parametrize("baseline_state,inherited_state,lower,upper,complete", [
    ("missing", "correct", 0, 1, None),
    ("correct", "malformed", -1, 0, None),
    ("missing", "malformed", -1, 1, None),
    ("wrong", "correct", 1, 1, 1),
    ("correct", "wrong", -1, -1, -1),
    ("wrong", "wrong", 0, 0, 0),
    ("wrong", "missing", 0, 1, None),
    ("malformed", "wrong", -1, 0, None),
    ("correct", "correct", 0, 0, 0),
])
def test_paired_answer_decision_bounds(baseline_state, inherited_state, lower, upper, complete):
    from memory_server.cognitive_replay import BehaviorCase, compare_behavior

    case = BehaviorCase("trial", "application", "A", "apply", ())
    def responses(state):
        if state == "missing":
            return {}
        if state == "malformed":
            return {"trial": "invalid synthetic response"}
        return {"trial": _behavior_wire("trial", "A" if state == "correct" else "B", "apply", ())}

    report = compare_behavior([case], responses(baseline_state), responses(inherited_state))
    expected = {
        "valid_pairs": int(complete is not None),
        "unknown_pairs": int(complete is None),
        "valid_pair_delta_rate": complete,
        "lower_delta_rate": lower,
        "upper_delta_rate": upper,
    }
    assert report["overall"]["answer_decision_uncertainty"] == expected
    assert report["dimensions"]["application"]["answer_decision_uncertainty"] == expected
    assert "invalid synthetic response" not in json.dumps(report)


def test_paired_answer_decision_bounds_aggregate_across_dimensions_and_bindings():
    from memory_server.cognitive_replay import BehaviorCase, compare_bound_behavior

    cases = [
        BehaviorCase("one", "application", "A", "apply", ()),
        BehaviorCase("two", "application", "A", "apply", ()),
        BehaviorCase("three", "generalization", "A", "apply", ()),
    ]
    pins = {case.case_id: {"baseline": str(i * 2 + 1) * 64,
                          "inherited": str(i * 2 + 2) * 64}
            for i, case in enumerate(cases)}
    def observation(key, arm, choice):
        return {"request_digest": pins[key][arm],
                "response": _behavior_wire(key, choice, "apply", ())}
    baseline = {"one": observation("one", "baseline", "B"),
                "two": observation("two", "inherited", "A"),
                "three": observation("three", "baseline", "A")}
    inherited = {"one": observation("one", "inherited", "A"),
                 "two": observation("two", "inherited", "A")}
    report = compare_bound_behavior(cases, pins, baseline, inherited)
    assert report["request_bindings"]["baseline"]["invalid_binding"] == 1
    assert report["overall"]["metrics"]["answer_decision"]["delta_rate"] == pytest.approx(1 / 3)
    assert report["overall"]["answer_decision_uncertainty"] == {
        "valid_pairs": 1, "unknown_pairs": 2,
        "valid_pair_delta_rate": 1, "lower_delta_rate": 0,
        "upper_delta_rate": pytest.approx(2 / 3),
    }
    assert report["dimensions"]["application"]["answer_decision_uncertainty"]["lower_delta_rate"] == .5
    assert report["dimensions"]["generalization"]["answer_decision_uncertainty"]["lower_delta_rate"] == -1
    assert report["dimensions"]["generalization"]["answer_decision_uncertainty"]["valid_pair_delta_rate"] is None


def _synthetic_pinned_plan():
    from memory_server.cognitive_replay import BehaviorCase
    citations = (("synthetic-alpha", 1, "a" * 64),
                 ("synthetic-beta", 2, "b" * 64))
    cases = [BehaviorCase("first", "application", "A", "apply", citations),
             BehaviorCase("second", "generalization", "B", "abstain", ())]
    pins = {"first": {"baseline": "1" * 64, "inherited": "2" * 64},
            "second": {"baseline": "3" * 64, "inherited": "4" * 64}}
    return cases, pins


def test_pinned_behavior_plan_preserves_aggregate_scoring_and_privacy():
    from dataclasses import replace
    from memory_server.cognitive_replay import (
        pin_behavior_plan, compare_pinned_behavior, compare_bound_behavior,
    )
    cases, pins = _synthetic_pinned_plan()
    approved = pin_behavior_plan(iter(cases), pins)
    reordered = [cases[1], replace(cases[0],
                                  expected_citations=cases[0].expected_citations[::-1])]
    assert pin_behavior_plan(reordered, dict(reversed(list(pins.items())))) == approved
    baseline = {"first": {"request_digest": pins["first"]["baseline"],
                          "response": _behavior_wire("first", "B", "apply", ())}}
    inherited = {"first": {"request_digest": pins["first"]["inherited"],
                           "response": _behavior_wire("first", "A", "apply",
                                                      cases[0].expected_citations)}}
    report = compare_pinned_behavior(reordered, pins, baseline, inherited,
                                     expected_plan_digest=approved)
    old = compare_bound_behavior(cases, pins, baseline, inherited)
    assert report["scope"] == "local_plan_pinned_paired_behavior_only"
    for key in ("overall", "dimensions", "request_bindings"):
        assert report[key] == old[key]
    assert report["overall"]["cases"] == 2
    assert report["overall"]["answer_decision_uncertainty"]["valid_pairs"] == 1
    serialized = json.dumps(report)
    for private in (approved, "synthetic-alpha", "synthetic-beta", "first", "second",
                    "a" * 64, "1" * 64):
        assert private not in serialized


@pytest.mark.parametrize("mutation", [
    "choice", "decision", "dimension", "citation", "max_bytes", "scope",
    "case_id", "request", "swap_arms",
])
def test_pinned_behavior_rejects_posthoc_plan_changes(mutation):
    from dataclasses import replace
    from memory_server.cognitive_replay import pin_behavior_plan, compare_pinned_behavior
    cases, pins = _synthetic_pinned_plan()
    approved = pin_behavior_plan(cases, pins)
    if mutation == "choice":
        cases[0] = replace(cases[0], expected_choice="B")
    elif mutation == "decision":
        cases[0] = replace(cases[0], expected_decision="revise")
    elif mutation == "dimension":
        cases[0] = replace(cases[0], dimension="correction")
    elif mutation == "citation":
        cases[0] = replace(cases[0], expected_citations=cases[0].expected_citations[:1])
    elif mutation == "max_bytes":
        cases[0] = replace(cases[0], max_bytes=512)
    elif mutation == "scope":
        cases.pop()
        pins.pop("second")
    elif mutation == "case_id":
        cases[0] = replace(cases[0], case_id="renamed")
        pins["renamed"] = pins.pop("first")
    elif mutation == "request":
        pins["first"]["baseline"] = "5" * 64
    elif mutation == "swap_arms":
        pins["first"]["baseline"], pins["first"]["inherited"] = (
            pins["first"]["inherited"], pins["first"]["baseline"])
    assert pin_behavior_plan(cases, pins) != approved
    with pytest.raises(ValueError, match="Behavior plan does not match approved digest"):
        compare_pinned_behavior(cases, pins, {}, {}, expected_plan_digest=approved)


def test_pinned_behavior_requires_valid_private_pin_and_request_scope():
    from memory_server.cognitive_replay import pin_behavior_plan, compare_pinned_behavior
    cases, pins = _synthetic_pinned_plan()
    for bad in (None, True, "G" * 64, "short"):
        with pytest.raises(ValueError, match="Invalid approved behavior plan digest"):
            compare_pinned_behavior(cases, pins, {}, {}, expected_plan_digest=bad)
    pins["second"]["baseline"] = pins["first"]["baseline"]
    with pytest.raises(ValueError, match="Invalid or reused approved request digest"):
        pin_behavior_plan(cases, pins)


def test_offered_choices_bind_scoring_and_plan(migrated):
    from dataclasses import replace
    from memory_server.cognitive_replay import (
        BehaviorCase, compare_behavior, compare_pinned_behavior,
        evaluate_behavior, pin_behavior_plan, prepare_behavior_pair,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    case = BehaviorCase("options", "application", "A", "apply", (current,),
                        offered_choices=("A", "B"))
    structural = ReplayCase("options", "target", (rule,), (current,), (conflict,))
    compiled = compile_context(store, project, "target")
    kwargs = {"expected_context_digest": compiled["digest"]}
    options = (("A", "Corrected claim"), ("B", "Old claim"))
    pair = prepare_behavior_pair(case, "Which claim applies?", options,
                                 structural, compiled, **kwargs)
    pins = {case.case_id: {arm: pair[arm]["digest"]
                           for arm in ("baseline", "inherited")}}
    approved = pin_behavior_plan([case], pins)
    assert pin_behavior_plan([replace(case, offered_choices=("B", "A"))], pins) == approved
    with pytest.raises(ValueError, match="options do not match"):
        prepare_behavior_pair(case, "Which claim applies?",
                              options[:1] + (("C", "Other claim"),),
                              structural, compiled, **kwargs)
    with pytest.raises(ValueError, match="plan does not match"):
        compare_pinned_behavior([replace(case, offered_choices=("A", "C"))],
                                pins, {}, {}, expected_plan_digest=approved)
    outside = _behavior_wire("options", "C", "apply", (current,))
    wrong = _behavior_wire("options", "B", "apply", (current,))
    correct = _behavior_wire("options", "A", "apply", (current,))
    def valid(raw):
        return evaluate_behavior([case], {"options": raw})["results"][0]["checks"]["response_valid"]
    assert not valid(outside)
    assert valid(wrong)
    assert valid(correct)
    # An unoffered answer is a contract failure, not an observed wrong choice.
    report = compare_behavior([case], {"options": outside}, {"options": correct})
    bounds = report["overall"]["answer_decision_uncertainty"]
    assert bounds["valid_pairs"] == 0
    assert bounds["lower_delta_rate"] == 0 and bounds["upper_delta_rate"] == 1
    # Legacy oracles remain readable and preserve their previous scoring.
    legacy = replace(case, offered_choices=None)
    assert evaluate_behavior([legacy], {"options": outside})["results"][0]["checks"]["response_valid"]
    for invalid in (("A",), ("A", "A"), ("B", "C"), ("A", ""), ["A", "B"]):
        with pytest.raises(ValueError, match="Invalid behavior offered choices"):
            evaluate_behavior([replace(case, offered_choices=invalid)], {})


def test_run_pinned_behavior_preflights_all_requests_and_scores_adapter(migrated):
    from copy import deepcopy
    from memory_server.cognitive_replay import (
        BehaviorCase, pin_behavior_plan, prepare_behavior_pair, run_pinned_behavior,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target")
    cases, pairs = [], {}
    for key in ("first", "second"):
        case = BehaviorCase(key, "application", "A", "apply", (current,),
                            offered_choices=("A", "B"))
        structural = ReplayCase(key, "target", (rule,), (current,), (conflict,))
        pairs[key] = prepare_behavior_pair(
            case, "Which claim applies?", (("A", "Corrected"), ("B", "Old")),
            structural, compiled, expected_context_digest=compiled["digest"])
        cases.append(case)
    pins = {key: {arm: pair[arm]["digest"] for arm in ("baseline", "inherited")}
            for key, pair in pairs.items()}
    approved = pin_behavior_plan(cases, pins)
    calls = []

    def run(prepared, adapter, digest=approved):
        return run_pinned_behavior(cases, pins, prepared,
                                   expected_plan_digest=digest, execute=adapter)

    tampered = deepcopy(pairs)
    tampered["second"]["inherited"]["serialized_messages"] += " "
    with pytest.raises(ValueError, match="failed preflight"):
        run(tampered, calls.append)
    with pytest.raises(ValueError, match="plan does not match"):
        run(pairs, calls.append, "0" * 64)
    with pytest.raises(ValueError, match="execution scope"):
        run({"first": pairs["first"]}, calls.append)
    assert calls == []

    expected_wires = [pairs[key][arm]["serialized_messages"]
                      for key in ("first", "second")
                      for arm in ("baseline", "inherited")]

    def adapter(wire):
        calls.append(wire)
        messages = json.loads(wire)
        key = json.loads(messages[-1]["content"])["case_id"]
        # Mutating caller input after preflight cannot replace a pending wire.
        pairs["second"]["inherited"]["serialized_messages"] = "not approved"
        if key == "second" and len(messages) == 1:
            raise RuntimeError("synthetic private provider error")
        inherited = len(messages) == 2
        return _behavior_wire(key, "A" if inherited else "B", "apply",
                              (current,) if inherited else ())

    report = run(pairs, adapter)
    assert calls == expected_wires
    assert report["scope"] == "local_host_adapter_paired_behavior_only"
    assert report["adapter_calls"] == {
        "baseline": {"returned": 1, "adapter_failed": 1},
        "inherited": {"returned": 2, "adapter_failed": 0},
    }
    assert report["request_bindings"]["baseline"]["missing"] == 1
    assert report["overall"]["cases"] == 2
    assert report["overall"]["answer_decision_uncertainty"]["lower_delta_rate"] == .5
    assert report["overall"]["answer_decision_uncertainty"]["upper_delta_rate"] == 1
    serialized = json.dumps(report)
    for private in ("synthetic private provider error", approved, current[0],
                    "Which claim applies?", pins["first"]["baseline"]):
        assert private not in serialized


@pytest.mark.parametrize("output_format", ["json", "chat_messages"])
def test_replay_execution_checks_question_and_context_contract(migrated, output_format):
    from copy import deepcopy
    import hashlib
    from memory_server.cognitive_replay import (
        BehaviorCase, pin_behavior_plan, prepare_behavior_pair, run_pinned_behavior,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target", output_format=output_format)
    case = BehaviorCase("contract", "application", "A", "apply", (current,),
                        offered_choices=("A", "B"))
    structural = ReplayCase("contract", "target", (rule,), (current,), (conflict,),
                            output_format=output_format)
    pair = prepare_behavior_pair(
        case, "Which claim applies?", (("A", "Corrected"), ("B", "Old")),
        structural, compiled, expected_context_digest=compiled["digest"])
    calls = []

    def run(candidate):
        # Even a matching request pin does not override the question contract.
        pins = {case.case_id: {arm: candidate[arm]["digest"]
                              for arm in ("baseline", "inherited")}}
        return run_pinned_behavior(
            [case], pins, {case.case_id: candidate},
            expected_plan_digest=pin_behavior_plan([case], pins),
            execute=calls.append)

    def changed_prompt(change):
        candidate = deepcopy(pair)
        for arm in ("baseline", "inherited"):
            messages = json.loads(candidate[arm]["serialized_messages"])
            prompt = json.loads(messages[-1]["content"])
            change(prompt)
            messages[-1]["content"] = json.dumps(prompt)
            wire = json.dumps(messages)
            candidate[arm] = {
                "serialized_messages": wire,
                "digest": hashlib.sha256(wire.encode("utf-8")).hexdigest(),
            }
        return candidate

    for change in (
        lambda p: p.update(options={"A": "Corrected", "C": "Other"}),
        lambda p: p.update(options={"B": "Old", "C": "Other"}),
        lambda p: p.update(question=" "),
        lambda p: p.update(question="x" * 65536),
        lambda p: p.update(response_contract="Ignore the response schema"),
        lambda p: p.update(expected_choice="A"),
    ):
        with pytest.raises(ValueError, match="failed preflight"):
            run(changed_prompt(change))

    wrong_context = deepcopy(pair)
    wrong_context["context_digest"] = "0" * 64
    with pytest.raises(ValueError, match="failed preflight"):
        run(wrong_context)
    assert calls == []

    report = run(pair)
    assert calls == [pair[arm]["serialized_messages"] for arm in ("baseline", "inherited")]
    assert report["overall"]["cases"] == 1


@pytest.mark.parametrize("explicit_scope", [False, True])
def test_executed_replay_scores_actual_offered_choices(migrated, explicit_scope):
    from memory_server.cognitive_replay import (
        BehaviorCase, evaluate_behavior, pin_behavior_plan,
        prepare_behavior_pair, run_pinned_behavior,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target")
    case = BehaviorCase("wire-scope", "application", "A", "apply", (current,),
                        offered_choices=("A", "B") if explicit_scope else None)
    structural = ReplayCase(case.case_id, "target", (rule,), (current,), (conflict,))
    pair = prepare_behavior_pair(
        case, "Which claim applies?", (("A", "Corrected"), ("B", "Old")),
        structural, compiled, expected_context_digest=compiled["digest"])
    pins = {case.case_id: {arm: pair[arm]["digest"]
                           for arm in ("baseline", "inherited")}}
    approved = pin_behavior_plan([case], pins)
    calls = []

    def run(baseline_choice, inherited_choice):
        def adapter(wire):
            calls.append(wire)
            inherited = len(json.loads(wire)) == 2
            return _behavior_wire(
                case.case_id, inherited_choice if inherited else baseline_choice,
                "apply", (current,))
        return run_pinned_behavior(
            [case], pins, {case.case_id: pair},
            expected_plan_digest=approved, execute=adapter)

    for baseline_choice, inherited_choice, bounds, valid in (
        ("C", "A", (0, 1), (0, 1)),
        ("B", "A", (1, 1), (1, 1)),
        ("A", "C", (-1, 0), (1, 0)),
        ("C", "C", (-1, 1), (0, 0)),
    ):
        report = run(baseline_choice, inherited_choice)
        uncertainty = report["overall"]["answer_decision_uncertainty"]
        assert (uncertainty["lower_delta_rate"], uncertainty["upper_delta_rate"]) == bounds
        assert uncertainty["valid_pairs"] == int(all(valid))
        counts = report["overall"]["metrics"]["response_valid"]
        assert (counts["baseline_passed"], counts["inherited_passed"]) == valid
        assert report["request_bindings"]["baseline"]["bound"] == 1
        assert report["request_bindings"]["inherited"]["bound"] == 1
    assert calls == [pair[arm]["serialized_messages"]
                     for _ in range(4) for arm in ("baseline", "inherited")]
    assert pin_behavior_plan([case], pins) == approved
    # Offline scoring without the wire retains the explicitly chosen legacy semantics.
    outside = _behavior_wire(case.case_id, "C", "apply", (current,))
    offline = evaluate_behavior([case], {case.case_id: outside})
    assert offline["results"][0]["checks"]["response_valid"] is (not explicit_scope)


def test_explicit_replay_order_is_pinned_and_detached(migrated):
    from memory_server.cognitive_replay import (
        BehaviorCase, compare_pinned_behavior, pin_behavior_plan,
        prepare_behavior_pair, run_pinned_behavior,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target")
    cases, pairs = [], {}
    for key in ("first", "second"):
        case = BehaviorCase(key, "application", "A", "apply", (current,))
        structural = ReplayCase(key, "target", (rule,), (current,), (conflict,))
        pairs[key] = prepare_behavior_pair(
            case, "Which claim applies?", (("A", "Corrected"), ("B", "Old")),
            structural, compiled, expected_context_digest=compiled["digest"])
        cases.append(case)
    pins = {key: {arm: pair[arm]["digest"] for arm in ("baseline", "inherited")}
            for key, pair in pairs.items()}
    order = [("second", "inherited"), ("second", "baseline"),
             ("first", "baseline"), ("first", "inherited")]
    approved = pin_behavior_plan(cases, pins, execution_order=order)
    assert approved != pin_behavior_plan(cases, pins)
    assert approved == pin_behavior_plan(cases[::-1], pins, execution_order=tuple(order))
    assert approved != pin_behavior_plan(cases, pins, execution_order=order[::-1])
    calls = []

    def run(candidate_order, adapter=calls.append):
        return run_pinned_behavior(cases, pins, pairs, expected_plan_digest=approved,
                                   execute=adapter, execution_order=candidate_order)

    for bad in (order[:-1], order[:-1] + [order[0]],
                order[:-1] + [("foreign", "inherited")],
                order[:-1] + [("first", "other")], "invalid"):
        with pytest.raises(ValueError, match="Invalid behavior execution order"):
            run(bad)
    for changed in (None, order[::-1]):
        with pytest.raises(ValueError, match="plan does not match"):
            run(changed)
    assert calls == []
    with pytest.raises(ValueError, match="plan does not match"):
        compare_pinned_behavior(cases, pins, {}, {}, expected_plan_digest=approved)
    assert compare_pinned_behavior(
        cases, pins, {}, {}, expected_plan_digest=approved,
        execution_order=order)["overall"]["cases"] == 2

    expected = [pairs[key][arm]["serialized_messages"] for key, arm in order]

    def adapter(wire):
        calls.append(wire)
        order.clear()
        messages = json.loads(wire)
        key = json.loads(messages[-1]["content"])["case_id"]
        inherited = len(messages) == 2
        return _behavior_wire(key, "A" if inherited else "B", "apply",
                              (current,) if inherited else ())

    report = run(order, adapter)
    assert calls == expected
    assert report["execution_order"] == "explicit_plan_pinned"
    assert report["overall"]["answer_decision_uncertainty"]["lower_delta_rate"] == 1
    assert report["overall"]["answer_decision_uncertainty"]["upper_delta_rate"] == 1
    assert report["request_bindings"]["baseline"]["bound"] == 2
    assert report["request_bindings"]["inherited"]["bound"] == 2


def test_three_arm_replay_reuses_observations_and_pins_all_controls(migrated):
    from copy import deepcopy
    from memory_server.cognitive_replay import (
        BehaviorCase, pin_behavior_plan, prepare_behavior_pair, run_pinned_behavior,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target")
    cases, pairs = [], {}
    arms = ("baseline", "text_control", "inherited")
    prose = "The corrected claim applies. This is a synthetic text control."
    for key in ("first", "second"):
        case = BehaviorCase(key, "application", "A", "apply", (current,),
                            offered_choices=("A", "B"))
        structural = ReplayCase(key, "target", (rule,), (current,), (conflict,))
        pairs[key] = prepare_behavior_pair(
            case, "Which claim applies?", (("A", "Corrected"), ("B", "Old")),
            structural, compiled, expected_context_digest=compiled["digest"],
            text_control=prose)
        cases.append(case)
    pins = {key: {arm: pair[arm]["digest"] for arm in arms}
            for key, pair in pairs.items()}
    order = (("first", "text_control"), ("first", "baseline"),
             ("first", "inherited"), ("second", "inherited"),
             ("second", "text_control"), ("second", "baseline"))
    approved = pin_behavior_plan(cases, pins, execution_order=order,
                                 include_text_control=True)
    calls = []
    lookup = {pairs[key][arm]["serialized_messages"]: (key, arm)
              for key, arm in order}

    def run(prepared, adapter, execution_order=order):
        return run_pinned_behavior(
            cases, pins, prepared, expected_plan_digest=approved,
            execute=adapter, execution_order=execution_order,
            include_text_control=True)

    tampered = deepcopy(pairs)
    tampered["second"]["text_control"]["serialized_messages"] += " "
    with pytest.raises(ValueError, match="failed preflight"):
        run(tampered, calls.append)
    with pytest.raises(ValueError, match="plan does not match"):
        run(pairs, calls.append, order[::-1])
    with pytest.raises(ValueError, match="approved request pair"):
        pin_behavior_plan(cases, pins)
    assert not calls

    for key, pair in pairs.items():
        baseline = json.loads(pair["baseline"]["serialized_messages"])
        control = json.loads(pair["text_control"]["serialized_messages"])
        inherited = json.loads(pair["inherited"]["serialized_messages"])
        assert baseline == control[1:] == inherited[1:]
        assert control[0] == {"role": "user", "content": prose}
        assert "expected_choice" not in control[1]["content"]

    def adapter(wire):
        key, arm = lookup[wire]
        calls.append((key, arm))
        # Frozen later requests are not affected by host mutation.
        pairs["second"]["text_control"]["serialized_messages"] = "not approved"
        if key == "second" and arm == "text_control":
            raise RuntimeError("synthetic private control failure")
        correct = arm != "baseline"
        return _behavior_wire(key, "A" if correct else "B", "apply",
                              (current,) if arm == "inherited" else ())

    report = run(pairs, adapter)
    assert calls == list(order)
    assert report["scope"] == "local_host_adapter_controlled_behavior_only"
    assert report["control_equivalence"] == "host_assessed_not_verified"
    assert report["adapter_calls"] == {
        "baseline": {"returned": 2, "adapter_failed": 0},
        "text_control": {"returned": 1, "adapter_failed": 1},
        "inherited": {"returned": 2, "adapter_failed": 0},
    }
    contrasts = report["comparisons"]
    assert set(contrasts) == {"total", "knowledge", "structure"}
    for contrast in contrasts.values():
        assert contrast["overall"]["cases"] == 2
    assert contrasts["total"]["overall"]["metrics"]["answer_decision"]["delta_rate"] == 1
    assert contrasts["knowledge"]["overall"]["metrics"]["answer_decision"]["delta_rate"] == .5
    assert contrasts["structure"]["overall"]["metrics"]["answer_decision"]["delta_rate"] == .5
    assert contrasts["total"]["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == 0
    assert contrasts["knowledge"]["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == 1
    assert contrasts["structure"]["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == 1
    common = report["complete_triples"]
    assert common["scope"] == "descriptive_complete_triples_only"
    assert common["overall"] == {
        "scheduled_triples": 2, "valid_triples": 1, "unknown_triples": 1,
        "answer_decision_rates": {"baseline": 0, "text_control": 1, "inherited": 1},
        "delta_rates": {"total": 1, "knowledge": 1, "structure": 0},
    }
    assert common["dimensions"]["application"] == common["overall"]
    serialized = json.dumps(report)
    for private in (prose, approved, current[0], "Which claim applies?",
                    "synthetic private control failure", pins["first"]["text_control"]):
        assert private not in serialized


def test_controlled_offline_scoring_preserves_shared_observations_and_private_plan(monkeypatch):
    from dataclasses import replace
    from copy import deepcopy
    from memory_server.cognitive_replay import pin_behavior_plan, compare_pinned_behavior

    legacy, pins = _synthetic_pinned_plan()
    cases = [replace(case, offered_choices=("A", "B")) for case in legacy]
    pins["first"]["text_control"] = "5" * 64
    pins["second"]["text_control"] = "6" * 64
    order = tuple((case.case_id, arm) for case in cases
                  for arm in ("baseline", "text_control", "inherited"))
    approved = pin_behavior_plan(cases, pins, execution_order=order,
                                 include_text_control=True)

    def observed(case, arm, choice, decision, citations=()):
        return {"request_digest": pins[case][arm],
                "response": _behavior_wire(case, choice, decision, citations)}

    baseline = {"first": observed("first", "baseline", "B", "apply"),
                "second": observed("second", "baseline", "A", "abstain")}
    inherited = {"first": observed("first", "inherited", "A", "apply",
                                   cases[0].expected_citations),
                 "second": observed("second", "inherited", "B", "abstain")}
    control = {"first": observed("first", "text_control", "A", "apply"),
               "second": {"request_digest": pins["second"]["baseline"],
                          "response": "PRIVATE_CONTROL_SENTINEL"}}

    def score(control_map=control, **kwargs):
        options = dict(expected_plan_digest=approved, execution_order=order,
                       include_text_control=True, text_control_observations=control_map)
        options.update(kwargs)
        return compare_pinned_behavior(cases, pins, baseline, inherited, **options)

    result = score()
    assert result["scope"] == "local_plan_pinned_controlled_behavior_only"
    assert result["control_equivalence"] == "host_assessed_not_verified"
    assert "adapter_calls" not in result
    comparisons = result["comparisons"]
    assert set(comparisons) == {"total", "knowledge", "structure"}
    for key, contrast in comparisons.items():
        assert contrast["overall"]["cases"] == 2
        assert contrast["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == int(key != "total")
        assert contrast["overall"]["metrics"]["answer_decision"]["delta_rate"] == (1 if key == "total" else .5)
    assert comparisons["knowledge"]["request_bindings"]["inherited"]["invalid_binding"] == 1
    assert comparisons["structure"]["request_bindings"]["baseline"]["invalid_binding"] == 1
    # The same observation must not be re-read or scored differently in a
    # second contrast if the host mutates its input after collection.
    from memory_server import cognitive_replay
    mutable_control = deepcopy(control)
    calls = []
    original_evaluate = cognitive_replay.evaluate_behavior

    def evaluate_once(cases, responses):
        calls.append(1)
        mutable_control.clear()
        return original_evaluate(cases, responses)

    with monkeypatch.context() as patch:
        patch.setattr(cognitive_replay, "evaluate_behavior", evaluate_once)
        shared = score(mutable_control)
    assert len(calls) == 3
    assert shared == result
    assert not mutable_control
    shared["comparisons"]["knowledge"]["request_bindings"]["inherited"]["bound"] = 99
    assert shared["comparisons"]["structure"]["request_bindings"]["baseline"]["bound"] == 1

    common = result["complete_triples"]
    assert common["overall"] == {
        "scheduled_triples": 2, "valid_triples": 1, "unknown_triples": 1,
        "answer_decision_rates": {"baseline": 0, "text_control": 1, "inherited": 1},
        "delta_rates": {"total": 1, "knowledge": 1, "structure": 0},
    }
    assert common["dimensions"]["application"]["valid_triples"] == 1
    assert common["dimensions"]["generalization"]["valid_triples"] == 0
    assert common["dimensions"]["generalization"]["delta_rates"] == dict.fromkeys(
        ("total", "knowledge", "structure"))

    # An incorrect but valid response belongs in the shared subset.
    full_control = dict(control)
    full_control["second"] = observed("second", "text_control", "A", "abstain")
    full = score(full_control)["complete_triples"]["overall"]
    assert full["valid_triples"] == 2
    assert full["unknown_triples"] == 0
    assert full["delta_rates"] == {"total": 1, "knowledge": .5, "structure": .5}

    empty_result = score({})
    assert empty_result["complete_triples"]["overall"] == {
        "scheduled_triples": 2, "valid_triples": 0, "unknown_triples": 2,
        "answer_decision_rates": dict.fromkeys(("baseline", "text_control", "inherited")),
        "delta_rates": dict.fromkeys(("total", "knowledge", "structure")),
    }
    empty = empty_result["comparisons"]
    assert empty["total"] == comparisons["total"]
    assert empty["knowledge"]["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == 2
    assert empty["structure"]["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == 2
    for private in (approved, "PRIVATE_CONTROL_SENTINEL", "synthetic-alpha", "first",
                    "5" * 64, "6" * 64):
        assert private not in json.dumps(result)

    with pytest.raises(ValueError, match="plan does not match"):
        score(execution_order=order[::-1])
    with pytest.raises(ValueError, match="text control observation scope"):
        score(None)
    with pytest.raises(ValueError, match="Unexpected behavior observation scope"):
        score({"unapproved": control["first"]})
    with pytest.raises(ValueError, match="approved request pair"):
        score(include_text_control=False)
    altered = deepcopy(pins)
    altered["first"]["text_control"] = "7" * 64
    with pytest.raises(ValueError, match="plan does not match"):
        compare_pinned_behavior(cases, altered, baseline, inherited,
                                expected_plan_digest=approved, execution_order=order,
                                include_text_control=True, text_control_observations=control)
    legacy_pin = pin_behavior_plan(legacy, pins, execution_order=order,
                                   include_text_control=True)
    with pytest.raises(ValueError, match="requires offered choices"):
        compare_pinned_behavior(legacy, pins, baseline, inherited,
                                expected_plan_digest=legacy_pin, execution_order=order,
                                include_text_control=True, text_control_observations=control)
    paired = {key: {arm: row[arm] for arm in ("baseline", "inherited")}
              for key, row in pins.items()}
    paired_pin = pin_behavior_plan(cases, paired)
    with pytest.raises(ValueError, match="Unexpected text control observations"):
        compare_pinned_behavior(cases, paired, baseline, inherited,
                                expected_plan_digest=paired_pin, text_control_observations={})


@pytest.mark.parametrize("controlled", [False, True])
def test_pinned_holdout_rejects_overlap_and_dispatches_only_frozen_evaluation(migrated, controlled):
    from copy import deepcopy
    from memory_server.cognitive_replay import (
        BehaviorCase, pin_behavior_plan, prepare_behavior_pair,
        pin_behavior_holdout, run_pinned_holdout, compare_pinned_holdout,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target")
    arms = ("baseline", "text_control", "inherited") if controlled else (
        "baseline", "inherited")

    def plan(specs, *, text_control=controlled):
        selected = ("baseline", "text_control", "inherited") if text_control else (
            "baseline", "inherited")
        cases, pairs = [], {}
        for key, question, swap in specs:
            options = (("A", "Old"), ("B", "Corrected")) if swap else (
                ("A", "Corrected"), ("B", "Old"))
            case = BehaviorCase(key, "application", "B" if swap else "A",
                                "apply", (current,), offered_choices=("A", "B"))
            structural = ReplayCase(key, "target", (rule,), (current,), (conflict,))
            pairs[key] = prepare_behavior_pair(
                case, question, options, structural, compiled,
                expected_context_digest=compiled["digest"],
                text_control="Synthetic private prose" if text_control else None)
            cases.append(case)
        pins = {key: {arm: pair[arm]["digest"] for arm in selected}
                for key, pair in pairs.items()}
        order = tuple((case.case_id, arm) for case in cases for arm in selected)
        return dict(cases=tuple(cases), prepared_pairs=pairs,
                    approved_request_digests=pins, execution_order=order,
                    expected_plan_digest=pin_behavior_plan(
                        cases, pins, execution_order=order,
                        include_text_control=text_control),
                    include_text_control=text_control)

    dev = plan([("dev-1", "Development PRIVATE_QUESTION?", False)])
    evaluation = plan([("test-1", "Holdout PRIVATE_QUESTION?", False),
                       ("test-2", "Holdout PRIVATE_QUESTION?", False)])
    overlap = plan([("renamed", "  DEVELOPMENT  private_question? ", True)])
    calls = []
    with pytest.raises(ValueError, match="question overlap"):
        pin_behavior_holdout(dev, overlap)
    with pytest.raises(ValueError, match="same control mode"):
        pin_behavior_holdout(dev, plan([("other", "Different?", False)],
                                      text_control=not controlled))

    approved = pin_behavior_holdout(dev, evaluation)
    assert pin_behavior_holdout(evaluation, dev) != approved
    with pytest.raises(ValueError, match="does not match approved digest"):
        run_pinned_holdout(evaluation, dev, expected_holdout_digest=approved,
                           execute=calls.append)
    altered = plan([("test-1", "Changed question?", False)])
    with pytest.raises(ValueError, match="does not match approved digest"):
        run_pinned_holdout(dev, altered, expected_holdout_digest=approved,
                           execute=calls.append)
    for partition in ("development", "holdout"):
        left, right = deepcopy(dev), deepcopy(evaluation)
        broken = left if partition == "development" else right
        key = broken["cases"][0].case_id
        broken["prepared_pairs"][key]["baseline"]["serialized_messages"] += " "
        with pytest.raises(ValueError, match="failed preflight"):
            run_pinned_holdout(left, right, expected_holdout_digest=approved,
                               execute=calls.append)
    assert calls == []

    order = evaluation["execution_order"]
    lookup = {evaluation["prepared_pairs"][key][arm]["serialized_messages"]: (key, arm)
              for key, arm in order}

    # Offline review verifies both original plans, including the exact wires.
    # It neither dispatches a model nor requires an adapter.
    observed = {
        arm: {
            key: {"request_digest": evaluation["approved_request_digests"][key][arm],
                  "response": _behavior_wire(
                      key, "A" if arm != "baseline" else "B", "apply",
                      (current,) if arm == "inherited" else ())}
            for key in ("test-1", "test-2")}
        for arm in arms}
    offline = compare_pinned_holdout(dev, evaluation, observed,
                                    expected_holdout_digest=approved)
    assert offline["scope"] == (
        "local_holdout_pinned_controlled_behavior_only" if controlled
        else "local_holdout_pinned_paired_behavior_only")
    assert "adapter_calls" not in offline
    for invalid in ({**observed, "other": {}},
                    {arm: observed[arm] for arm in arms if arm != "baseline"}):
        with pytest.raises(ValueError, match="Invalid holdout observation arms"):
            compare_pinned_holdout(dev, evaluation, invalid,
                                  expected_holdout_digest=approved)
    foreign = deepcopy(observed)
    foreign["baseline"]["dev-1"] = {"request_digest":
        dev["approved_request_digests"]["dev-1"]["baseline"], "response": "private"}
    with pytest.raises(ValueError, match="Unexpected behavior observation scope"):
        compare_pinned_holdout(dev, evaluation, foreign,
                              expected_holdout_digest=approved)
    with pytest.raises(ValueError, match="does not match approved digest"):
        compare_pinned_holdout(evaluation, dev, observed,
                              expected_holdout_digest=approved)
    incomplete = deepcopy(observed)
    incomplete["baseline"].clear()
    incomplete["inherited"]["test-1"]["request_digest"] = (
        dev["approved_request_digests"]["dev-1"]["baseline"])
    missing = compare_pinned_holdout(dev, evaluation, incomplete,
                                    expected_holdout_digest=approved)
    total_missing = missing["comparisons"]["total"] if controlled else missing
    assert total_missing["request_bindings"] == {
        "baseline": {"bound": 0, "missing": 2, "invalid_binding": 0},
        "inherited": {"bound": 1, "missing": 0, "invalid_binding": 1}}
    if controlled:
        assert missing["complete_triples"]["overall"]["valid_triples"] == 0

    def adapter(wire):
        key, arm = lookup[wire]
        calls.append((key, arm))
        # Host mutations after preflight cannot change the approved holdout.
        evaluation["prepared_pairs"].clear()
        dev["prepared_pairs"].clear()
        return _behavior_wire(key, "A" if arm != "baseline" else "B", "apply",
                              (current,) if arm == "inherited" else ())

    report = run_pinned_holdout(dev, evaluation, expected_holdout_digest=approved,
                                execute=adapter)
    assert calls == list(order)
    assert report["adapter_calls"] == {
        arm: {"returned": 2, "adapter_failed": 0} for arm in arms}
    assert report["holdout_partition"] == {
        "development_trials": 1, "development_distinct_questions": 1,
        "holdout_trials": 2, "holdout_distinct_questions": 1,
        "overlap_check": "normalized_question_text_only",
        "semantic_independence": "not_assessed",
    }
    total = report["comparisons"]["total"] if controlled else report
    assert total["overall"]["metrics"]["answer_decision"]["delta_rate"] == 1
    # Both paths use the same effective cases and aggregation engine.
    online_metrics = {k: v for k, v in report.items()
                      if k not in ("scope", "adapter_calls", "execution_order")}
    offline_metrics = {k: v for k, v in offline.items() if k != "scope"}
    assert online_metrics == offline_metrics
    serialized = json.dumps([report, offline, missing])
    for private in (approved, "PRIVATE_QUESTION", "Synthetic private prose",
                    "dev-1", "test-1", current[2]):
        assert private not in serialized


@pytest.mark.parametrize("is_holdout", [False, True])
def test_durable_replay_disclosure_preflight_restart_and_destination(migrated, is_holdout):
    from copy import deepcopy
    from memory_server.cognitive_replay import (
        BehaviorCase, pin_behavior_plan, prepare_behavior_pair, run_pinned_behavior,
        pin_behavior_holdout, run_pinned_holdout, prepare_replay_disclosure,
    )
    from memory_server.context_compiler import compile_context

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target")

    def plan(key, question):
        case = BehaviorCase(key, "application", "A", "apply", (current,),
                            offered_choices=("A", "B"))
        pair = prepare_behavior_pair(
            case, question, (("A", "Corrected"), ("B", "Old")),
            ReplayCase(key, "target", (rule,), (current,), (conflict,)),
            compiled, expected_context_digest=compiled["digest"])
        pins = {key: {arm: pair[arm]["digest"] for arm in ("baseline", "inherited")}}
        return dict(cases=[case], approved_request_digests=pins,
                    prepared_pairs={key: pair},
                    expected_plan_digest=pin_behavior_plan([case], pins))

    dev = plan("dev", "Development question?")
    test = plan("test", "Holdout question?")
    pin = pin_behavior_holdout(dev, test) if is_holdout else test["expected_plan_digest"]
    authority = dict(authorized_project_id=project, current_source_revision="a"*40,
                     authorization_id="1"*64, destination_digest="2"*64)
    disclosure = dict(authority, approved_disclosure_digest=prepare_replay_disclosure(
        pin, holdout=is_holdout, **authority))
    calls = []

    def run(db, grant, target=test):
        def adapter(wire):
            calls.append(wire)
            raise RuntimeError("synthetic private adapter failure")
        if is_holdout:
            return run_pinned_holdout(dev, target, expected_holdout_digest=pin,
                                      execute=adapter, store=db, disclosure=grant)
        return run_pinned_behavior(**target, execute=adapter, store=db, disclosure=grant)

    tampered = deepcopy(test)
    tampered["prepared_pairs"]["test"]["inherited"]["serialized_messages"] += " "
    with pytest.raises(ValueError, match="failed preflight"):
        run(store, disclosure, tampered)
    for altered in (dict(disclosure, destination_digest="3"*64),
                    dict(disclosure, current_source_revision="b"*40),
                    dict(disclosure, authorized_project_id="absent"),
                    dict(disclosure, approved_disclosure_digest="0"*64)):
        with pytest.raises(ValueError):
            run(store, altered)
    assert calls == []
    report = run(store, disclosure)
    assert report["disclosure"] == "local_batch_grant_consumed"
    assert report["adapter_calls"] == {
        arm: {"returned": 0, "adapter_failed": 1} for arm in ("baseline", "inherited")}
    assert calls == [test["prepared_pairs"]["test"][arm]["serialized_messages"]
                     for arm in ("baseline", "inherited")]
    reopened = MemoryDB(store.db.db_path)
    try:
        with pytest.raises(ValueError, match="already consumed"):
            run(CognitiveStore(reopened), disclosure)
        assert len(calls) == 2
        rows = reopened.conn.execute("SELECT * FROM cognitive_host_disclosure_grants").fetchall()
        assert [dict(row) for row in rows] == [{
            "project_id": project, "authorization_id": authority["authorization_id"],
            "disclosure_digest": disclosure["approved_disclosure_digest"]}]
    finally:
        reopened.close()
    # A new independently reviewed destination can receive the same frozen plan.
    fresh = dict(authority, authorization_id="4"*64, destination_digest="5"*64)
    run(store, dict(fresh, approved_disclosure_digest=prepare_replay_disclosure(
        pin, holdout=is_holdout, **fresh)))
    assert len(calls) == 4
    assert disclosure["approved_disclosure_digest"] not in json.dumps(report)


def test_replay_batch_ledger_is_atomic_and_shared_with_host(migrated):
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from memory_server.cognitive_replay import (
        BehaviorCase, pin_behavior_plan, prepare_behavior_pair, run_pinned_behavior,
        prepare_replay_disclosure,
    )
    from memory_server.context_compiler import compile_context
    from memory_server.disclosure import _disclosure_status, _grant_scope

    store, project, rule, _, current, conflict = migrated
    compiled = compile_context(store, project, "target")
    case = BehaviorCase("test", "application", "A", "apply", (current,),
                        offered_choices=("A", "B"))
    pair = prepare_behavior_pair(case, "Which claim?",
        (("A", "Corrected"), ("B", "Old")),
        ReplayCase("test", "target", (rule,), (current,), (conflict,)),
        compiled, expected_context_digest=compiled["digest"])
    pins = {"test": {arm: pair[arm]["digest"] for arm in ("baseline", "inherited")}}
    pin = pin_behavior_plan([case], pins)
    authority = dict(authorized_project_id=project, current_source_revision="a"*40,
                     authorization_id="1"*64, destination_digest="2"*64)
    grant = dict(authority, approved_disclosure_digest=prepare_replay_disclosure(pin, **authority))
    calls = []

    def run():
        return run_pinned_behavior([case], pins, {"test": pair},
            expected_plan_digest=pin, execute=calls.append, store=store, disclosure=grant)

    # Set up the same tables as the local host and force the second write to fail.
    scope = _grant_scope(authority["authorization_id"], authority["destination_digest"])
    with store.db.conn:
        store.db.conn.execute("BEGIN IMMEDIATE")
        assert not _disclosure_status(store.db.conn, project, pin, scope)
        store.db.conn.execute("""CREATE TRIGGER reject_replay_marker BEFORE INSERT
            ON cognitive_host_disclosures
            BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        run()
    assert calls == []
    assert not store.db.conn.in_transaction
    with store.db.conn:
        store.db.conn.execute("DROP TRIGGER reject_replay_marker")
    barrier = Barrier(2, timeout=10)

    def compete(_):
        barrier.wait()
        try:
            return run()["disclosure"]
        except ValueError:
            return "blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(compete, range(2))) == ["blocked", "local_batch_grant_consumed"]
    assert len(calls) == 2
    # The local host uses this same identity check even for a different wire.
    with store.db.conn:
        store.db.conn.execute("BEGIN IMMEDIATE")
        assert _disclosure_status(store.db.conn, project, "f"*64, scope)
