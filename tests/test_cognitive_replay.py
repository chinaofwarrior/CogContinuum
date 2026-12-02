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
