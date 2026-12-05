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
from memory_server.cognitive_store import CognitiveStore, canonical
import hashlib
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


def _evidence_fixture(store, project):
    from memory_server.steelprint import MemorySteelprint
    steel = MemorySteelprint(store.db)
    source = steel.register_source(project, "synthetic://manual", content="Synthetic manual")
    evidence = steel.add_evidence(source["id"], "Synthetic rule", locator="section 1")
    store.put(project, "with-evidence", "method", "Synthetic rule", "Synthetic rationale",
              ["steelprint:" + evidence["id"]])
    return steel, source, evidence


def test_explicit_evidence_roundtrip_into_separate_database(projects, tmp_path):
    store, source, _ = projects
    steel, provenance, evidence = _evidence_fixture(store, source)
    hidden = steel.add_evidence(provenance["id"], "Synthetic unselected quote")
    v1 = passport(store, source, asset_ids=["with-evidence"])
    assert "evidence" not in v1["payload"]
    bundle = passport(store, source, asset_ids=["with-evidence"], evidence_ids=[evidence["id"]])
    assert hidden["id"] not in str(bundle)
    assert "Synthetic unselected quote" not in str(bundle)
    dest = MemoryDB(str(tmp_path / "destination.db"))
    try:
        pid = dest.create_project("destination")["id"]
        target = CognitiveStore(dest)
        assert _import(target, pid, bundle)["evidence_inserted"] == 1
        assert _import(target, pid, bundle)["evidence_inserted"] == 0
        assert passport(target, pid, asset_ids=["with-evidence"], evidence_ids=[evidence["id"]]) == bundle
        recalled = target.recall(pid, "Synthetic rule")
        assert "registered_local_span" in str(recalled)
        assert "Synthetic rule" in str(recalled)
        row = dest.conn.execute("SELECT trust_score FROM provenance_sources WHERE id=?",
                                (provenance["id"],)).fetchone()
        assert row[0] == 0.0
    finally:
        dest.close()



@pytest.mark.parametrize("defect", ["bad_source_digest", "blank_quote", "binary_locator"])
def test_recall_rejects_nonportable_registered_evidence(projects, defect):
    store, source, target = projects
    _, provenance, evidence = _evidence_fixture(store, source)
    ref = "steelprint:" + evidence["id"]
    bundle = passport(store, source, asset_ids=["with-evidence"])
    asset = bundle["payload"]["assets"][0]
    exact = _exact_ref(asset)
    assert store.recall_revision(source, exact)["asset"]["evidence_details"][0]["status"] == "registered_local_span"
    with store.db.conn:
        if defect == "bad_source_digest":
            store.db.conn.execute("UPDATE provenance_sources SET content_hash=? WHERE id=?",
                                  ("not-a-digest", provenance["id"]))
        elif defect == "blank_quote":
            blank = "   "
            store.db.conn.execute("UPDATE evidence_spans SET quoted_text=?,content_hash=? WHERE id=?",
                                  (blank, hashlib.sha256(blank.encode("utf-8")).hexdigest(), evidence["id"]))
        else:
            store.db.conn.execute("UPDATE evidence_spans SET locator=? WHERE id=?",
                                  (b"synthetic binary locator", evidence["id"]))
    expected = {"reference": ref, "status": "integrity_mismatch"}
    assert store.recall_revision(source, exact)["asset"]["evidence_details"] == [expected]
    assert store.recall(source, "with-evidence")["context"][0]["evidence_details"] == [expected]
    with pytest.raises(ValueError):
        passport(store, source, asset_ids=["with-evidence"], evidence_ids=[evidence["id"]])
    assert passport(store, source, asset_ids=["with-evidence"]) == bundle
    _import(store, target, bundle)
    assert store.recall_revision(target, exact)["asset"]["evidence_details"] == [
        {"reference": ref, "status": "unresolved"}]
    assert not store.db.conn.in_transaction


def test_evidence_scope_and_atomic_collision(projects):
    store, source, target = projects
    steel, provenance, evidence = _evidence_fixture(store, source)
    hidden = steel.add_evidence(provenance["id"], "Unselected")
    for keys in ([hidden["id"]], [evidence["id"], evidence["id"]], []):
        with pytest.raises(ValueError):
            passport(store, source, asset_ids=["with-evidence"], evidence_ids=keys)
    bundle = passport(store, source, asset_ids=["with-evidence"], evidence_ids=[evidence["id"]])
    with pytest.raises(ValueError, match="source identity conflict"):
        _import(store, target, bundle)
    with pytest.raises(ValueError, match="not found"):
        passport(store, target, asset_ids=["with-evidence"])
    store.put(target, "foreign-reference", "method", "Rule", "Rationale",
              [evidence["id"]])
    with pytest.raises(ValueError, match="unavailable"):
        passport(store, target, asset_ids=["foreign-reference"], evidence_ids=[evidence["id"]])


def test_evidence_validation_rejects_changed_quote_even_with_envelope_rehashed(projects):
    store, source, target = projects
    _, _, evidence = _evidence_fixture(store, source)
    bundle = passport(store, source, asset_ids=["with-evidence"], evidence_ids=[evidence["id"]])
    bundle["payload"]["evidence"][0]["quoted_text"] = "Changed synthetic quote"
    bundle["digest"] = digest(bundle["payload"])
    with pytest.raises(ValueError, match="evidence integrity"):
        _import(store, target, bundle)
    with pytest.raises(ValueError, match="not found"):
        passport(store, target, asset_ids=["with-evidence"])
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                              ("Damaged", evidence["id"]))
    with pytest.raises(ValueError, match="evidence integrity"):
        passport(store, source, asset_ids=["with-evidence"], evidence_ids=[evidence["id"]])


@pytest.mark.parametrize("operation", ["recall", "put"])
def test_cognitive_operation_never_commits_caller_transaction(projects, operation):
    store, source, _ = projects
    _put(store, source, "existing")
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        conn.execute("DELETE FROM cognitive_revisions WHERE project_id=?", (source,))
        with pytest.raises(ValueError, match="own transaction"):
            if operation == "recall":
                store.recall(source, "existing")
            else:
                _put(store, source, "new")
        assert conn.in_transaction
    finally:
        conn.rollback()
    assert passport(store, source, asset_ids=["existing"])["payload"]["assets"]


@pytest.mark.parametrize("with_evidence", [False, True])
def test_export_rejects_noncanonical_history_even_if_digest_matches(projects, with_evidence):
    from memory_server.cognitive_store import CognitiveIntegrityError

    store, source, target = projects
    _, _, span = _evidence_fixture(store, source)
    kwargs = {"evidence_ids": [span["id"]]} if with_evidence else {}
    bundle = passport(store, source, asset_ids=["with-evidence"], **kwargs)
    with store.db.conn:
        store.db.conn.execute(
            "UPDATE cognitive_revisions SET payload=' ' || payload WHERE project_id=?",
            (source,),
        )
    with pytest.raises(CognitiveIntegrityError):
        store.recall(source, "rule")
    with pytest.raises(CognitiveIntegrityError):
        passport(store, source, asset_ids=["with-evidence"], **kwargs)
    assert not store.db.conn.in_transaction
    # A previously valid export can still be imported into an independent project
    # when it contains only cognition (same-database evidence IDs cannot move).
    if not with_evidence:
        assert _import(store, target, bundle)["inserted"] == 1


def test_recall_keeps_revision_and_evidence_reads_in_one_transaction(projects, monkeypatch):
    import memory_server.cognitive_store as cognitive

    store, source, _ = projects
    _evidence_fixture(store, source)
    original_history = cognitive._verified_history
    original_evidence = cognitive._resolve_evidence
    observed = []

    def history(conn, *args, **kwargs):
        assert conn is store.db.conn and conn.in_transaction
        observed.append("history")
        return original_history(conn, *args, **kwargs)

    def evidence(conn, *args, **kwargs):
        assert conn is store.db.conn and conn.in_transaction
        observed.append("evidence")
        return original_evidence(conn, *args, **kwargs)

    monkeypatch.setattr(cognitive, "_verified_history", history)
    monkeypatch.setattr(cognitive, "_resolve_evidence", evidence)
    result = store.recall(source, "rule")
    assert result["context"][0]["evidence_details"][0]["status"] == "registered_local_span"
    assert observed == ["history", "evidence"]
    assert not store.db.conn.in_transaction

    def failed_evidence(conn, *args, **kwargs):
        assert conn.in_transaction
        raise RuntimeError("Synthetic read failure")

    monkeypatch.setattr(cognitive, "_resolve_evidence", failed_evidence)
    with pytest.raises(RuntimeError, match="Synthetic read failure"):
        store.recall(source, "rule")
    assert not store.db.conn.in_transaction


def _legacy_pin_revision(store, project, key, statement, evidence, revision=1):
    """Model pre-guard, internally hash-consistent history for regression tests."""
    fields = dict(kind="method", statement=statement, rationale="Synthetic", evidence=evidence)
    sha = hashlib.sha256(canonical([key, revision, fields]).encode("utf-8")).hexdigest()
    with store.db.conn:
        store.db.conn.execute("INSERT INTO cognitive_revisions VALUES (?,?,?,?,?)",
                              (project, key, revision, canonical(fields), sha))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("changed_digest", ["span", "source"])
def test_pending_pins_conflict_even_without_local_evidence(projects, reverse, changed_digest):
    store, source, target = projects
    pin_a = "steelprint:synthetic-span@" + "a" * 64 + ":" + "b" * 64
    pin_b = "steelprint:synthetic-span@" + (
        "c" * 64 + ":" + "b" * 64 if changed_digest == "span"
        else "a" * 64 + ":" + "c" * 64)
    store.put(source, "first", "method", "First", "Synthetic", [pin_a])
    _legacy_pin_revision(store, source, "second", "Second", [pin_b])
    bundles = [passport(store, source, asset_ids=[key]) for key in ("first", "second")]
    if reverse:
        bundles.reverse()
    first, second = bundles
    assert _import(store, target, first)["inserted"] == 1
    # Matching pin from a separate asset is allowed even without the span.
    same = first["payload"]["assets"][0]["payload"]["evidence"]
    _legacy_pin_revision(store, source, "matching", "Matching", same)
    assert _import(store, target, passport(store, source, asset_ids=["matching"]))["inserted"] == 1
    _put(store, source, "aaa-extra")
    rejected_key = second["payload"]["assets"][0]["asset_id"]
    mixed = passport(store, source, asset_ids=["aaa-extra", rejected_key])
    with pytest.raises(ValueError, match="conflicting reviewed evidence pins"):
        _import(store, target, mixed)
    for key in ("aaa-extra", rejected_key):
        with pytest.raises(ValueError, match="not found"):
            passport(store, target, asset_ids=[key])
    assert _import(store, target, first)["unchanged"] == 1
    assert not store.db.conn.in_transaction


def test_pending_pins_conflict_in_one_history_and_are_project_local(projects):
    store, source, target = projects
    pin_a = "steelprint:synthetic-span@" + "a" * 64 + ":" + "b" * 64
    pin_b = "steelprint:synthetic-span@" + "a" * 64 + ":" + "c" * 64
    store.put(source, "history", "method", "First", "Synthetic", [pin_a])
    _legacy_pin_revision(store, source, "history", "Second", [pin_b], revision=2)
    with pytest.raises(ValueError, match="conflicting reviewed evidence pins"):
        _import(store, target, passport(store, source, asset_ids=["history"]))
    with pytest.raises(ValueError, match="not found"):
        passport(store, target, asset_ids=["history"])
    # A conflicting history in a different project is not a target conflict.
    _legacy_pin_revision(store, source, "independent", "Independent", [pin_a])
    bundle = passport(store, source, asset_ids=["independent"])
    assert _import(store, target, bundle)["inserted"] == 1
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("changed_digest", ["span", "source", None])
def test_reviewed_revision_respects_all_historical_pins(projects, changed_digest):
    store, project, foreign = projects
    _, source, span = _evidence_fixture(store, project)
    target = _put(store, project, "target")
    ref = "steelprint:" + span["id"]
    challenge = store.put(
        project, "challenge", "counterexample", "Synthetic counterexample",
        "Synthetic rationale", ["cognitive:{asset_id}@{revision}:{digest}".format(**target), ref],
    )
    pair = (span["content_hash"], source["content_hash"])
    altered = (
        "0" * 64 if changed_digest == "span" else pair[0],
        "0" * 64 if changed_digest == "source" else pair[1],
    )
    pin = ref + "@" + ":".join(altered)
    if changed_digest:
        _legacy_pin_revision(store, project, "historical", "Historical", [pin])
    else:
        store.put(project, "historical", "method", "Historical", "Synthetic", [pin])
    _put(store, project, "historical", "Superseded", 1)
    # A contradictory pin in another project must not influence this decision.
    store.put(foreign, "foreign", "method", "Foreign", "Synthetic",
              [ref + "@" + "f" * 64 + ":" + "e" * 64])
    # An unrelated inconsistent pin is not part of the selected review.
    store.put(project, "unrelated", "method", "Unrelated", "Synthetic",
              ["steelprint:unrelated@" + "a" * 64 + ":" + "b" * 64])
    # Seed a pre-guard revision; the current writer correctly rejects this pair.
    _legacy_pin_revision(store, project, "unrelated", "Other",
                         ["steelprint:unrelated@" + "c" * 64 + ":" + "b" * 64], revision=2)
    before = passport(store, project, asset_ids=["target"])
    kwargs = dict(
        statement="Revised synthetic target", rationale="Reviewed synthetic evidence",
        reviewed_evidence=[dict(reference=ref, span_digest=pair[0], source_digest=pair[1])],
    )
    if changed_digest:
        with pytest.raises(ValueError, match="Conflicting historical reviewed evidence pins"):
            store.revise_from_counterexample(project, target, challenge, **kwargs)
        assert passport(store, project, asset_ids=["target"]) == before
    else:
        new = store.revise_from_counterexample(project, target, challenge, **kwargs)
        assert new["revision"] == 2
        bundle = passport(store, project, asset_ids=["target"])
        assert bundle["payload"]["assets"][0] == before["payload"]["assets"][0]
        assert ref + "@" + ":".join(pair) in bundle["payload"]["assets"][1]["payload"]["evidence"]
    assert not store.db.conn.in_transaction


def _exact_ref(identity):
    return "cognitive:{asset_id}@{revision}:{digest}".format(**identity)


def test_counterexample_review_preflight_is_read_only_and_writer_compatible(projects):
    store, project, foreign = projects
    steel, source, span = _evidence_fixture(store, project)
    _, _, foreign_span = _evidence_fixture(store, foreign)
    target = _put(store, project, "target")
    ref = "steelprint:" + span["id"]
    challenge = store.put(
        project, "challenge", "counterexample", "Synthetic counterexample",
        "Synthetic rationale",
        [_exact_ref(target), ref, span["id"],
         "steelprint:" + foreign_span["id"], "steelprint:missing-span"],
    )
    before = passport(store, project, asset_ids=["target", "challenge"])
    report = store.prepare_counterexample_review(
        project, _exact_ref(target), _exact_ref(challenge))
    assert report == {
        "target": target, "challenger": challenge,
        "status": "review_available", "semantic_validity": "not_assessed",
        "eligible_evidence": [dict(reference=span["id"],
                                  span_digest=span["content_hash"],
                                  source_digest=source["content_hash"])],
    }
    assert foreign_span["id"] not in str(report)
    assert "Synthetic" not in str(report)
    assert source["uri"] not in str(report)
    assert passport(store, project, asset_ids=["target", "challenge"]) == before
    assert not store.db.conn.in_transaction
    assert store.prepare_counterexample_review(
        foreign, _exact_ref(target), _exact_ref(challenge)) is None
    assert store.prepare_counterexample_review(
        project, _exact_ref(target), _exact_ref(target)) is None
    assert store.prepare_counterexample_review(
        project, _exact_ref(target), "invalid") is None
    # The host still explicitly supplies the replacement, and chooses evidence.
    revised = store.revise_from_counterexample(
        project, report["target"], report["challenger"],
        statement="Explicit synthetic correction", rationale="Synthetic review",
        reviewed_evidence=report["eligible_evidence"])
    assert revised["revision"] == 2
    assert store.prepare_counterexample_review(
        project, _exact_ref(target), _exact_ref(challenge)) is None
    with pytest.raises(ValueError, match="Reviewed revision conflict"):
        store.revise_from_counterexample(
            project, report["target"], report["challenger"],
            statement="Stale synthetic correction", rationale="Synthetic review",
            reviewed_evidence=report["eligible_evidence"])


@pytest.mark.parametrize("defect", ["historical_pin", "damaged_quote", "invalid_source_digest"])
def test_counterexample_preflight_excludes_unusable_evidence(projects, defect):
    store, project, _ = projects
    _, source, span = _evidence_fixture(store, project)
    target = _put(store, project, "target")
    ref = "steelprint:" + span["id"]
    challenge = store.put(
        project, "challenge", "counterexample", "Synthetic counterexample",
        "Synthetic rationale", [_exact_ref(target), ref])
    if defect == "historical_pin":
        _legacy_pin_revision(store, project, "history", "Synthetic history",
                             [ref + "@" + "0" * 64 + ":" + source["content_hash"]])
        _put(store, project, "history", "Superseded synthetic history", 1)
    elif defect == "damaged_quote":
        with store.db.conn:
            store.db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                                  ("Changed synthetic quote", span["id"]))
    else:
        with store.db.conn:
            store.db.conn.execute("UPDATE provenance_sources SET content_hash=? WHERE id=?",
                                  ("not-a-digest", source["id"]))
    before = passport(store, project, asset_ids=["target", "challenge"])
    report = store.prepare_counterexample_review(
        project, _exact_ref(target), _exact_ref(challenge))
    assert report["status"] == "no_eligible_evidence"
    assert report["eligible_evidence"] == []
    assert report["semantic_validity"] == "not_assessed"
    assert passport(store, project, asset_ids=["target", "challenge"]) == before
    assert not store.db.conn.in_transaction


def test_counterexample_preflight_constraint_stale_and_outer_transaction(projects):
    store, project, _ = projects
    _, _, span = _evidence_fixture(store, project)
    target = store.put(project, "constraint", "constraint", "Synthetic constraint",
                       "Synthetic rationale", ["synthetic-reference"])
    challenge = store.put(
        project, "challenge", "counterexample", "Synthetic counterexample",
        "Synthetic rationale", [_exact_ref(target), "steelprint:" + span["id"]])
    report = store.prepare_counterexample_review(
        project, _exact_ref(target), _exact_ref(challenge))
    assert report["status"] == "constraint_requires_separate_revision"
    assert report["eligible_evidence"] == []
    _put(store, project, "challenge", "Superseded challenge", 1)
    assert store.prepare_counterexample_review(
        project, _exact_ref(target), _exact_ref(challenge)) is None
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            store.prepare_counterexample_review(
                project, _exact_ref(target), _exact_ref(challenge))
        assert conn.in_transaction
    finally:
        conn.rollback()


@pytest.mark.parametrize("changed_digest", ["span", "source"])
def test_local_pinned_declarations_preserve_restorable_history(projects, changed_digest):
    store, project, foreign = projects
    first = "steelprint:synthetic-span@" + "a" * 64 + ":" + "b" * 64
    second = "steelprint:synthetic-span@" + (
        "c" * 64 + ":" + "b" * 64 if changed_digest == "span"
        else "a" * 64 + ":" + "c" * 64)
    # Reject incompatible pins inside one payload, even without local evidence.
    with pytest.raises(ValueError, match="Conflicting historical reviewed evidence pins"):
        store.put(project, "initial", "method", "Synthetic", "Synthetic", [first, second])
    store.put(project, "history", "method", "Synthetic", "Synthetic", [first])
    _put(store, project, "history", "Superseded", 1)
    before = passport(store, project, asset_ids=["history"])
    # Both new assets and updates must respect superseded historical pins.
    for key, expected in [("initial", 0), ("history", 2)]:
        with pytest.raises(ValueError, match="Conflicting historical reviewed evidence pins"):
            store.put(project, key, "method", "Synthetic", "Synthetic", [second],
                      expected_revision=expected)
        assert not store.db.conn.in_transaction
    assert passport(store, project, asset_ids=["history"]) == before
    with pytest.raises(ValueError, match="not found"):
        passport(store, project, asset_ids=["initial"])
    # Matching exact declarations and plain opaque references retain their meaning.
    store.put(project, "matching", "method", "Synthetic", "Synthetic", [first, first])
    _put(store, project, "plain")
    # The same span ID in an independent project does not constrain this project.
    store.put(foreign, "foreign", "method", "Synthetic", "Synthetic", [second])


def test_local_declaration_does_not_rewrite_legacy_conflicting_history(projects):
    store, project, _ = projects
    first = "steelprint:synthetic-span@" + "a" * 64 + ":" + "b" * 64
    second = "steelprint:synthetic-span@" + "c" * 64 + ":" + "b" * 64
    store.put(project, "first", "method", "Synthetic", "Synthetic", [first])
    _legacy_pin_revision(store, project, "legacy", "Synthetic", [second])
    before = passport(store, project, asset_ids=["first", "legacy"])
    with pytest.raises(ValueError, match="Conflicting historical reviewed evidence pins"):
        store.put(project, "matching", "method", "Synthetic", "Synthetic", [first])
    assert passport(store, project, asset_ids=["first", "legacy"]) == before
    # Unrelated work and diagnostic export are not blocked by a legacy conflict.
    _put(store, project, "unrelated")
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("defect", ["span", "source", "damaged_quote", "binary_quote"])
def test_local_pin_matches_registered_evidence(projects, defect):
    store, project, foreign = projects
    _, source, span = _evidence_fixture(store, project)
    ref = "steelprint:" + span["id"]
    pair = (span["content_hash"], source["content_hash"])
    if defect == "span":
        pair = ("0" * 64, pair[1])
    elif defect == "source":
        pair = (pair[0], "0" * 64)
    else:
        with store.db.conn:
            store.db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                                  (b"corrupt" if defect == "binary_quote" else "corrupt",
                                   span["id"]))
        recalled = store.recall(project, "Synthetic rule")
        assert recalled["context"][0]["evidence_details"][0]["status"] == "integrity_mismatch"
    pin = ref + "@" + ":".join(pair)
    before = passport(store, project, asset_ids=["with-evidence"])
    with pytest.raises(ValueError, match="Declared pin conflicts with local evidence"):
        store.put(project, "with-evidence", "method", "New", "Synthetic", [pin],
                  expected_revision=1)
    assert passport(store, project, asset_ids=["with-evidence"]) == before
    assert not store.db.conn.in_transaction
    # A foreign span is intentionally indistinguishable from a missing span.
    store.put(foreign, "pending", "method", "Synthetic", "Synthetic", [pin])
    if defect in ("span", "source"):
        correct = ref + "@" + span["content_hash"] + ":" + source["content_hash"]
        store.put(project, "with-evidence", "method", "New", "Synthetic", [correct],
                  expected_revision=1)


def test_local_pin_validation_uses_persisted_snapshot(projects, monkeypatch):
    store, project, _ = projects
    first = "steelprint:synthetic-span@" + "a" * 64 + ":" + "b" * 64
    second = "steelprint:synthetic-span@" + "c" * 64 + ":" + "b" * 64
    store.put(project, "first", "method", "Synthetic", "Synthetic", [first])
    refs = [second]
    original_init = store._init

    def mutate_caller_list():
        original_init()
        refs[:] = ["synthetic-reference"]

    monkeypatch.setattr(store, "_init", mutate_caller_list)
    with pytest.raises(ValueError, match="Conflicting historical reviewed evidence pins"):
        store.put(project, "second", "method", "Synthetic", "Synthetic", refs)
    assert not store.db.conn.in_transaction
    with pytest.raises(ValueError, match="not found"):
        passport(store, project, asset_ids=["second"])


@pytest.mark.parametrize("mutation", ["clear", "replace", "edit", "identity"])
def test_reviewed_revision_freezes_authorization_inputs(projects, monkeypatch, mutation):
    store, project, _ = projects
    _, source, span = _evidence_fixture(store, project)
    target = _put(store, project, "target")
    ref = "steelprint:" + span["id"]
    challenge = store.put(
        project, "challenge", "counterexample", "Synthetic challenge",
        "Synthetic rationale", [_exact_ref(target), ref])
    valid = dict(reference=ref, span_digest=span["content_hash"],
                 source_digest=source["content_hash"])
    reviewed = [dict(valid)]
    if mutation != "identity":
        reviewed[0]["span_digest"] = "0" * 64
    before = passport(store, project, asset_ids=["target"])
    original_init = store._init

    def mutate_caller_inputs():
        original_init()
        if mutation == "clear":
            reviewed.clear()
        elif mutation == "replace":
            reviewed[:] = [valid]
        elif mutation == "edit":
            reviewed[0].update(valid)
        else:
            target["digest"] = "0" * 64
            challenge.clear()

    monkeypatch.setattr(store, "_init", mutate_caller_inputs)
    kwargs = dict(statement="Revised synthetic target", rationale="Synthetic review",
                  reviewed_evidence=reviewed)
    if mutation == "identity":
        new = store.revise_from_counterexample(project, target, challenge, **kwargs)
        assert new["revision"] == 2
        after = passport(store, project, asset_ids=["target"])
        assert after["payload"]["assets"][0] == before["payload"]["assets"][0]
        assert ref + "@" + valid["span_digest"] + ":" + valid["source_digest"] in (
            after["payload"]["assets"][1]["payload"]["evidence"])
    else:
        with pytest.raises(ValueError, match="Reviewed evidence changed or unavailable"):
            store.revise_from_counterexample(project, target, challenge, **kwargs)
        assert passport(store, project, asset_ids=["target"]) == before
    assert not store.db.conn.in_transaction

def test_joint_review_shared_evidence_and_impact(projects):
    store, project, foreign = projects
    _, source, span = _evidence_fixture(store, project)
    _, _, foreign_span = _evidence_fixture(store, foreign)
    premise = _put(store, project, "premise")
    target = store.put(project, "target", "method", "Synthetic target",
                       "Synthetic rationale", [_exact_ref(premise)])
    dependent = store.put(project, "dependent", "method", "Synthetic dependent",
                          "Synthetic rationale", [_exact_ref(target)])
    first = store.put(project, "first", "counterexample", "Synthetic first",
                      "Synthetic rationale", [_exact_ref(target), span["id"]])
    second = store.put(project, "second", "counterexample", "Synthetic second",
                       "Synthetic rationale", [_exact_ref(target), "steelprint:" + span["id"],
                                              "steelprint:" + foreign_span["id"]])
    pairs = [(_exact_ref(target), _exact_ref(first)),
             (_exact_ref(target), _exact_ref(second))]
    ids = ["premise", "target", "dependent", "first", "second"]
    before = passport(store, project, asset_ids=ids)
    report = store.prepare_joint_review(project, pairs)
    assert report == store.prepare_joint_review(project, list(reversed(pairs)))
    assert report["reviews"] == [
        store.prepare_counterexample_review(project, *pair) for pair in pairs]
    assert len(report["impacts"]) == 1
    impact = report["impacts"][0]
    assert impact["target"] == target
    assert premise in [n["identity"] for n in impact["dependencies"]["nodes"]]
    assert dependent in [n["identity"] for n in impact["dependents"]["nodes"]]
    assert report["shared_spans"] == [{
        "span_id": span["id"],
        "uses": [{"target": target, "challenger": first},
                 {"target": target, "challenger": second}]}]
    assert report["semantic_validity"] == "not_assessed"
    assert not report["graph_truncated"]
    assert "Synthetic" not in str(report)
    assert foreign_span["id"] not in str(report)
    assert source["uri"] not in str(report)
    assert store.prepare_joint_review(project, pairs, max_depth=0)["graph_truncated"]
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


def test_joint_review_rejects_invalid_pairs_and_preserves_transaction(projects):
    store, project, foreign = projects
    target = _put(store, project, "target")
    challenge = store.put(project, "challenge", "counterexample", "Synthetic challenge",
                          "Synthetic rationale", [_exact_ref(target)])
    pair = (_exact_ref(target), _exact_ref(challenge))
    other = _put(store, foreign, "other")
    assert store.prepare_joint_review(project, [pair])["reviews"][0]["status"] == (
        "no_eligible_evidence")
    assert store.prepare_joint_review(project, [pair, (pair[0], _exact_ref(other))]) is None
    for pairs in ([], [pair, pair], [("bad", pair[1])], [pair] * 17):
        with pytest.raises(ValueError, match="review pairs"):
            store.prepare_joint_review(project, pairs)
    with pytest.raises(ValueError, match="network bound"):
        store.prepare_joint_review(project, [pair], max_nodes=True)
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            store.prepare_joint_review(project, [pair])
        assert conn.in_transaction
    finally:
        conn.rollback()
    _put(store, project, "challenge", "Superseded synthetic challenge", 1)
    assert store.prepare_joint_review(project, [pair]) is None
    assert not conn.in_transaction


def test_joint_review_multiple_targets_and_constraint_boundary(projects):
    store, project, _ = projects
    _, _, span = _evidence_fixture(store, project)
    target = _put(store, project, "target")
    constraint = store.put(project, "constraint", "constraint", "Synthetic constraint",
                           "Synthetic rationale", ["synthetic-reference"])
    challenge = store.put(project, "challenge", "counterexample", "Synthetic challenge",
                          "Synthetic rationale", [_exact_ref(target), _exact_ref(constraint),
                                                 "steelprint:" + span["id"]])
    report = store.prepare_joint_review(project, [
        (_exact_ref(target), _exact_ref(challenge)),
        (_exact_ref(constraint), _exact_ref(challenge))])
    assert len(report["impacts"]) == 2
    statuses = {item["target"]["asset_id"]: item["status"] for item in report["reviews"]}
    assert statuses == {"target": "review_available",
                        "constraint": "constraint_requires_separate_revision"}
    assert not report["shared_spans"]
    groups = {g["target"]["asset_id"]: g["sources"] for g in report["evidence_groups"]}
    assert groups["constraint"] == []
    assert groups["target"][0]["challenge_uses"] == [
        {"challenger": challenge, "span_ids": [span["id"]]}]
    assert not store.db.conn.in_transaction


def _joint_revision_fixture(store, project):
    _, _, span = _evidence_fixture(store, project)
    first = _put(store, project, "joint-first")
    second = _put(store, project, "joint-second")
    challenge = store.put(
        project, "joint-challenge", "counterexample", "Synthetic joint challenge",
        "Synthetic rationale", [_exact_ref(first), _exact_ref(second),
                                "steelprint:" + span["id"]])
    report = store.prepare_joint_review(project, [
        (_exact_ref(first), _exact_ref(challenge)),
        (_exact_ref(second), _exact_ref(challenge))])
    return [dict(target=item["target"], challenger=item["challenger"],
                 statement="Revised " + item["target"]["asset_id"],
                 rationale="Explicit synthetic review",
                 reviewed_evidence=item["eligible_evidence"])
            for item in report["reviews"]]


def test_atomic_joint_revision_round_trip(projects):
    store, project, _ = projects
    reviews = _joint_revision_fixture(store, project)
    ids = [item["target"]["asset_id"] for item in reviews]
    before = [passport(store, project, asset_ids=[key]) for key in ids]
    identities = store.revise_joint_counterexamples(project, reviews)
    assert [i["asset_id"] for i in identities] == ids
    for index, (identity, review) in enumerate(zip(identities, reviews)):
        assert identity["revision"] == 2
        after = passport(store, project, asset_ids=[identity["asset_id"]])
        assert after["payload"]["assets"][0] == before[index]["payload"]["assets"][0]
        recalled = store.recall_revision(project, _exact_ref(identity))
        assert recalled["asset"]["statement"] == review["statement"]
        evidence = review["reviewed_evidence"][0]
        ref = evidence["reference"]
        assert _exact_ref(review["challenger"]) in recalled["asset"]["evidence"]
        assert ref + "@" + evidence["span_digest"] + ":" + evidence["source_digest"] in (
            recalled["asset"]["evidence"])
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("failure", ["digest", "stale", "duplicate", "foreign"])
def test_atomic_joint_revision_rejects_entire_batch(projects, failure):
    store, project, foreign = projects
    reviews = _joint_revision_fixture(store, project)
    if failure == "digest":
        reviews[1]["reviewed_evidence"][0]["span_digest"] = "0" * 64
    elif failure == "stale":
        _put(store, project, reviews[1]["target"]["asset_id"], "Synthetic successor", 1)
    elif failure == "duplicate":
        reviews[1] = dict(reviews[0])
    else:
        reviews[1]["target"] = _put(store, foreign, "foreign-target")
    ids = ["joint-first", "joint-second", "joint-challenge"]
    before = passport(store, project, asset_ids=ids)
    with pytest.raises(ValueError):
        store.revise_joint_counterexamples(project, reviews)
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


def test_atomic_joint_revision_rolls_back_insert_failure(projects):
    store, project, _ = projects
    reviews = _joint_revision_fixture(store, project)
    ids = ["joint-first", "joint-second"]
    before = passport(store, project, asset_ids=ids)
    conn = store.db.conn
    # The first INSERT succeeds; a simulated storage failure on the second
    # must roll the entire transaction back, not just the failing row.
    import sqlite3
    conn.execute("""CREATE TEMP TRIGGER joint_revision_failure
                    BEFORE INSERT ON cognitive_revisions
                    WHEN NEW.asset_id = 'joint-second' AND NEW.revision = 2
                    BEGIN SELECT RAISE(ABORT, 'synthetic insert failure'); END""")
    try:
        with pytest.raises(sqlite3.IntegrityError, match="synthetic insert failure"):
            store.revise_joint_counterexamples(project, reviews)
        assert not conn.in_transaction
        assert passport(store, project, asset_ids=ids) == before
    finally:
        conn.execute("DROP TRIGGER joint_revision_failure")


def test_atomic_joint_revision_preserves_host_transaction(projects):
    store, project, _ = projects
    reviews = _joint_revision_fixture(store, project)
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            store.revise_joint_counterexamples(project, reviews)
        assert conn.in_transaction
    finally:
        conn.rollback()
    assert [i["revision"] for i in store.revise_joint_counterexamples(project, reviews)] == [2, 2]


def test_post_revision_impact_after_atomic_review(projects):
    store, project, foreign = projects
    reviews = _joint_revision_fixture(store, project)
    first, second = [item["target"] for item in reviews]
    intermediate = store.put(project, "intermediate", "method", "Synthetic intermediate",
                             "Synthetic rationale", [_exact_ref(first)])
    leaf = store.put(project, "leaf", "method", "Synthetic leaf",
                     "Synthetic rationale", [_exact_ref(intermediate), _exact_ref(second)])
    # The leaf still depends on the historical intermediate, not its successor.
    _put(store, project, "intermediate", "Independent replacement", 1)
    _put(store, foreign, "foreign-only")
    successors = store.revise_joint_counterexamples(project, reviews)
    refs = [_exact_ref(item) for item in successors]
    ids = ["joint-first", "joint-second", "joint-challenge", "intermediate", "leaf"]
    before = passport(store, project, asset_ids=ids)
    report = store.review_revision_impact(project, refs)
    assert report == store.review_revision_impact(project, list(reversed(refs)))
    assert report["status"] == "review_required"
    assert report["semantic_validity"] == "not_assessed"
    assert not report["graph_truncated"]
    affected = {item["identity"]["asset_id"]: item for item in report["affected_current"]}
    assert affected["leaf"]["identity"] == leaf
    assert set(i["asset_id"] for i in affected["leaf"]["changed_premises"]) == {
        first["asset_id"], second["asset_id"]}
    assert "intermediate" not in affected
    assert "foreign-only" not in affected
    first_impact = next(i for i in report["impacts"] if i["previous"] == first)
    assert intermediate in [n["identity"] for n in first_impact["dependents"]["nodes"]]
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


def test_post_revision_impact_bounds_and_unresolved_links(projects):
    store, project, _ = projects
    prior = _put(store, project, "root")
    missing = "cognitive:missing@1:" + "0" * 64
    dependent = store.put(project, "dependent", "method", "Synthetic dependent",
                          "Synthetic rationale", [_exact_ref(prior), missing])
    successor = _put(store, project, "root", "Revised root", 1)
    ref = _exact_ref(successor)
    report = store.review_revision_impact(project, [ref])
    graph = report["impacts"][0]["dependents"]
    review = next(n for n in graph["review"]["nodes"] if n["identity"] == dependent)
    assert review["unresolved_dependencies"] == 1
    assert "unresolved_dependency" in review["reasons"]
    bounded = store.review_revision_impact(project, [ref], max_depth=0)
    assert bounded["graph_truncated"]
    assert bounded["status"] == "review_required"
    assert not bounded["affected_current"]


def test_post_revision_impact_exact_scope_and_transaction(projects):
    store, project, foreign = projects
    prior = _put(store, project, "root")
    successor = _put(store, project, "root", "Revised root", 1)
    ref = _exact_ref(successor)
    report = store.review_revision_impact(project, [ref])
    assert report["status"] == "no_current_dependents_found"
    assert store.review_revision_impact(project, [_exact_ref(prior)]) is None
    assert store.review_revision_impact(foreign, [ref]) is None
    first_only = _put(store, project, "first-only")
    assert store.review_revision_impact(project, [ref, _exact_ref(first_only)]) is None
    for invalid in ([], [ref, ref], ["invalid"], ref):
        with pytest.raises(ValueError):
            store.review_revision_impact(project, invalid)
    with pytest.raises(ValueError):
        store.review_revision_impact(project, [ref], max_nodes=True)
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            store.review_revision_impact(project, [ref])
        assert conn.in_transaction
    finally:
        conn.rollback()
    _put(store, project, "root", "Third revision", 2)
    assert store.review_revision_impact(project, [ref]) is None


def _multi_challenge_fixture(store, project):
    reviews = _joint_revision_fixture(store, project)
    first, second = reviews
    span_ref = first["reviewed_evidence"][0]["reference"]
    other = store.put(project, "joint-other-challenge", "counterexample",
                      "Synthetic second challenge", "Synthetic rationale",
                      [_exact_ref(first["target"]), span_ref])
    report = store.prepare_joint_review(project, [
        (_exact_ref(first["target"]), _exact_ref(first["challenger"])),
        (_exact_ref(first["target"]), _exact_ref(other))])
    combined = {k: first[k] for k in ("target", "statement", "rationale")}
    combined["challenges"] = [
        {"challenger": review["challenger"],
         "reviewed_evidence": review["eligible_evidence"]}
        for review in report["reviews"]
    ]
    return second, combined


def test_multi_challenge_revision_binds_all_and_round_trips(projects):
    store, project, foreign = projects
    single, combined = _multi_challenge_fixture(store, project)
    ids = ["joint-first", "joint-second", "joint-challenge", "joint-other-challenge"]
    before = passport(store, project, asset_ids=ids)
    _import(store, foreign, before)
    # Evidence must be registered locally before authorizing a new revision;
    # importing a Passport is not authorization to execute a fresh revision.
    combined["challenges"].reverse()
    identities = store.revise_joint_counterexamples(project, [single, combined])
    assert [i["asset_id"] for i in identities] == ["joint-second", "joint-first"]
    assert all(i["revision"] == 2 for i in identities)
    recalled = store.recall_revision(project, _exact_ref(identities[1]))["asset"]
    expected = {_exact_ref(c["challenger"]) for c in combined["challenges"]}
    for c in combined["challenges"]:
        for e in c["reviewed_evidence"]:
            expected.add(e["reference"] + "@" + e["span_digest"] + ":" + e["source_digest"])
    assert len(expected) == 3  # Two distinct challengers, one shared pinned span.
    assert recalled["evidence"] == sorted(expected)
    assert recalled["statement"] == combined["statement"]
    after = passport(store, project, asset_ids=ids)
    assert _import(store, foreign, after)["inserted"] == 2
    assert passport(store, foreign, asset_ids=ids) == after
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("failure", ["digest", "stale", "duplicate", "unrelated", "foreign", "empty"])
def test_multi_challenge_revision_rejects_whole_batch(projects, failure):
    store, project, foreign = projects
    single, combined = _multi_challenge_fixture(store, project)
    challenges = combined["challenges"]
    if failure == "digest":
        challenges[1]["reviewed_evidence"][0]["source_digest"] = "0" * 64
    elif failure == "stale":
        _put(store, project, challenges[1]["challenger"]["asset_id"], "Superseded", 1)
    elif failure == "duplicate":
        challenges[1] = dict(challenges[0])
    elif failure == "unrelated":
        other = store.put(project, "unrelated", "counterexample",
                          "Synthetic unrelated", "Synthetic rationale",
                          [_exact_ref(single["target"]),
                           challenges[1]["reviewed_evidence"][0]["reference"]])
        challenges[1]["challenger"] = other
    elif failure == "foreign":
        challenges[1]["challenger"] = _put(store, foreign, "foreign-challenger")
    else:
        challenges[1]["reviewed_evidence"] = []
    ids = ["joint-first", "joint-second", "joint-challenge", "joint-other-challenge"]
    before = passport(store, project, asset_ids=ids)
    with pytest.raises(ValueError):
        store.revise_joint_counterexamples(project, [single, combined])
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


def test_cumulative_revision_impact_preserves_each_historical_premise(projects):
    store, project, foreign = projects
    first = _put(store, project, "root")
    intermediate = store.put(project, "old-link", "method", "Synthetic intermediate",
                             "Synthetic rationale", [_exact_ref(first)])
    second = _put(store, project, "root", "Second root", 1)
    leaf = store.put(project, "leaf", "method", "Synthetic leaf",
                     "Synthetic rationale", [_exact_ref(intermediate), _exact_ref(second)])
    old_only = store.put(project, "old-only", "method", "Synthetic older dependent",
                         "Synthetic rationale", [_exact_ref(first)])
    _put(store, project, "old-link", "Independent replacement", 1)
    third = _put(store, project, "root", "Third root", 2)
    other_first = _put(store, project, "other-root")
    other_second = _put(store, project, "other-root", "Other revised", 1)
    ids = ["root", "old-link", "leaf", "old-only", "other-root"]
    before = passport(store, project, asset_ids=ids)
    refs = [_exact_ref(third), _exact_ref(other_second)]
    baselines = [_exact_ref(first), _exact_ref(other_first)]
    default = store.review_revision_impact(project, refs)
    assert old_only not in [a["identity"] for a in default["affected_current"]]
    report = store.review_revision_impact(project, refs, baseline_refs=baselines)
    assert report == store.review_revision_impact(
        project, refs[::-1], baseline_refs=baselines[::-1])
    assert report == store.review_revision_impact(
        project, refs, baseline_refs=baselines[::-1])
    affected = {a["identity"]["asset_id"]: a for a in report["affected_current"]}
    assert affected["leaf"] == {"identity": leaf, "changed_premises": [first, second]}
    assert affected["old-only"] == {"identity": old_only, "changed_premises": [first]}
    assert "old-link" not in affected
    assert len(report["impacts"]) == 3
    assert report["status"] == "review_required"
    assert report["semantic_validity"] == "not_assessed"
    assert not report["graph_truncated"]
    bounded = store.review_revision_impact(
        project, refs, baseline_refs=baselines, max_depth=0)
    assert bounded["graph_truncated"] and bounded["status"] == "review_required"
    assert not bounded["affected_current"]
    assert passport(store, project, asset_ids=ids) == before
    assert store.review_revision_impact(foreign, refs, baseline_refs=baselines) is None
    assert not store.db.conn.in_transaction


def test_cumulative_revision_impact_exact_baselines_and_total_root_bound(projects):
    store, project, foreign = projects
    first = _put(store, project, "root")
    second = _put(store, project, "root", "Second root", 1)
    third = _put(store, project, "root", "Third root", 2)
    ref = _exact_ref(third)
    baseline = _exact_ref(first)
    foreign_ref = _exact_ref(_put(store, foreign, "foreign-only"))
    other = _put(store, project, "other-root")
    other_next = _put(store, project, "other-root", "Other revised", 1)
    for invalid in ([], baseline, [baseline, baseline], ["invalid"]):
        with pytest.raises(ValueError):
            store.review_revision_impact(project, [ref], baseline_refs=invalid)
    for invalid in (foreign_ref, ref, _exact_ref(other), baseline[:-64] + "0" * 64):
        assert store.review_revision_impact(project, [ref], baseline_refs=[invalid]) is None
    assert store.review_revision_impact(
        project, [ref, _exact_ref(other_next)],
        baseline_refs=[baseline, _exact_ref(second)]) is None
    assert store.review_revision_impact(
        project, [ref], baseline_refs=[_exact_ref(second)]) == (
            store.review_revision_impact(project, [ref]))
    current = third
    for rev in range(3, 18):
        current = _put(store, project, "root", f"Root revision {rev + 1}", rev)
    with pytest.raises(ValueError, match="historical impact roots"):
        store.review_revision_impact(project, [_exact_ref(current)], baseline_refs=[baseline])
    assert not store.db.conn.in_transaction
    # Sixteen roots are allowed; adding even one other root is rejected.
    report = store.review_revision_impact(
        project, [_exact_ref(current)], baseline_refs=[_exact_ref(second)])
    assert len(report["impacts"]) == 16
    with pytest.raises(ValueError, match="historical impact roots"):
        store.review_revision_impact(
            project, [_exact_ref(current), _exact_ref(other_next)],
            baseline_refs=[_exact_ref(second), _exact_ref(other)])
    assert not store.db.conn.in_transaction


def test_joint_review_groups_distinct_spans_by_source_content(projects):
    store, project, foreign = projects
    steel, source, span = _evidence_fixture(store, project)
    duplicate_source = steel.register_source(project, "synthetic://copy",
                                             content="Synthetic manual")
    assert duplicate_source["id"] != source["id"]
    second_span = steel.add_evidence(duplicate_source["id"], "Synthetic second rule",
                                     locator="section 2")
    independent = steel.register_source(project, "synthetic://other", content="Other synthetic manual")
    third_span = steel.add_evidence(independent["id"], "Synthetic third rule")
    _, _, foreign_span = _evidence_fixture(store, foreign)
    target = store.put(project, "target", "method", "Synthetic target",
                       "Synthetic rationale", [span["id"], "steelprint:" + span["id"]])
    first = store.put(project, "first", "counterexample", "Synthetic first",
                      "Synthetic rationale", [_exact_ref(target), second_span["id"],
                                              foreign_span["id"]])
    second = store.put(project, "second", "counterexample", "Synthetic second",
                       "Synthetic rationale", [_exact_ref(target), span["id"], third_span["id"]])
    pairs = [(_exact_ref(target), _exact_ref(first)),
             (_exact_ref(target), _exact_ref(second))]
    ids = ["target", "first", "second"]
    before = passport(store, project, asset_ids=ids)
    report = store.prepare_joint_review(project, pairs)
    assert report == store.prepare_joint_review(project, pairs[::-1])
    assert not report["shared_spans"]
    assert len(report["evidence_groups"]) == 1
    group = report["evidence_groups"][0]
    assert group["target"] == target
    sources = {entry["source_digest"]: entry for entry in group["sources"]}
    manual = hashlib.sha256(b"Synthetic manual").hexdigest()
    other = hashlib.sha256(b"Other synthetic manual").hexdigest()
    assert sources == {
        manual: {"source_digest": manual, "target_span_ids": [span["id"]],
                 "challenge_uses": [
                     {"challenger": first, "span_ids": [second_span["id"]]},
                     {"challenger": second, "span_ids": [span["id"]]}]},
        other: {"source_digest": other, "target_span_ids": [],
                "challenge_uses": [{"challenger": second, "span_ids": [third_span["id"]]}]},
    }
    assert foreign_span["id"] not in str(report)
    assert "Synthetic" not in str(report)
    assert "synthetic://" not in str(report)
    assert report["semantic_validity"] == "not_assessed"
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction

    # Damage one quote: the group must retain only independently verified spans.
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                              ("Damaged synthetic quote", second_span["id"]))
    report = store.prepare_joint_review(project, pairs)
    sources = {entry["source_digest"]: entry
               for entry in report["evidence_groups"][0]["sources"]}
    assert sources[manual]["challenge_uses"] == [
        {"challenger": second, "span_ids": [span["id"]]}]
    assert report["reviews"][0]["status"] == "no_eligible_evidence"
    assert passport(store, project, asset_ids=ids) == before


def test_joint_and_post_revision_reverse_review_share_evidence_alerts(projects):
    store, project, foreign = projects
    _, _, span = _evidence_fixture(store, project)
    root = _put(store, project, "root")
    challenge = store.put(project, "challenge", "counterexample", "Synthetic challenge",
                          "Synthetic rationale", [_exact_ref(root), span["id"]])
    missing = "cognitive:missing@1:" + "0" * 64
    pin_a = "steelprint:synthetic-span@" + "a" * 64 + ":" + "b" * 64
    pin_b = "steelprint:synthetic-span@" + "c" * 64 + ":" + "b" * 64
    dependent = store.put(project, "dependent", "method", "Synthetic dependent",
                          "Synthetic rationale", [_exact_ref(root), missing, missing,
                                                  pin_a, "synthetic-span"])
    # A foreign pin with the same ID must not influence local review.
    store.put(foreign, "foreign-pin", "method", "Synthetic foreign",
              "Synthetic rationale", [pin_b])
    pair = (_exact_ref(root), _exact_ref(challenge))
    def dependent_review(graph):
        return next(n for n in graph["review"]["nodes"] if n["identity"] == dependent)
    report = store.prepare_joint_review(project, [pair])
    node = dependent_review(report["impacts"][0]["dependents"])
    assert node["unresolved_dependencies"] == 1
    assert node["historical_pin_conflicts"] == 0
    # Legacy inconsistent pin survives only in a superseded revision.
    _legacy_pin_revision(store, project, "legacy", "Synthetic legacy", [pin_b])
    _put(store, project, "legacy", "Synthetic replacement", 1)
    ids = ["root", "challenge", "dependent", "legacy"]
    before = passport(store, project, asset_ids=ids)
    report = store.prepare_joint_review(project, [pair])
    reverse = report["impacts"][0]["dependents"]
    node = dependent_review(reverse)
    assert reverse["review"]["status"] == "review_required"
    assert node["historical_pin_conflicts"] == 1
    assert "historical_evidence_pin_conflict" in node["reasons"]
    assert node["unresolved_dependencies"] == 1
    assert "synthetic-span" not in str(reverse)
    assert "foreign-pin" not in str(reverse)
    forward = store.dependency_network(project, _exact_ref(dependent), include_review=True)
    assert dependent_review(forward) == node
    assert passport(store, project, asset_ids=ids) == before
    successor = _put(store, project, "root", "Synthetic revised root", 1)
    after = store.review_revision_impact(project, [_exact_ref(successor)])
    assert dependent_review(after["impacts"][0]["dependents"]) == node
    assert not store.db.conn.in_transaction


def test_graph_review_detects_local_quote_disagreeing_with_historical_pin(projects):
    store, project, _ = projects
    _, _, span = _evidence_fixture(store, project)
    wrong = "steelprint:" + span["id"] + "@" + "0" * 64 + ":" + "1" * 64
    _legacy_pin_revision(store, project, "legacy", "Synthetic legacy", [wrong])
    root = store.put(project, "root", "method", "Synthetic root",
                     "Synthetic rationale", [span["id"]])
    graph = store.dependency_network(project, _exact_ref(root), include_review=True)
    node = graph["review"]["nodes"][0]
    assert node["other_evidence"]["registered_local_span"] == 1
    assert node["historical_pin_conflicts"] == 1
    assert node["reasons"] == ["historical_evidence_pin_conflict"]
    assert graph["review"]["status"] == "review_required"
    assert graph["review"]["semantic_validity"] == "not_assessed"


def _logic_statement(premises, conclusion):
    return "logic:" + canonical({"if": premises, "then": conclusion})


def _logic_pair(store, project, name, target_statement, challenge_statement, evidence_id):
    target = _put(store, project, name, target_statement)
    challenger = store.put(project, name + "-challenge", "counterexample",
                           challenge_statement, "Synthetic rationale",
                           [_exact_ref(target), evidence_id])
    return target, challenger, (_exact_ref(target), _exact_ref(challenger))


def test_formal_joint_assessment_derives_conflict_with_exact_witnesses(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    a, ca, pair_a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                                _logic_statement(["q"], "!p"), evidence["id"])
    b, cb, pair_b = _logic_pair(store, project, "b", _logic_statement([], "q"),
                                _logic_statement(["p"], "r"), evidence["id"])
    _put(store, project, "private-unselected", _logic_statement([], "!r"))
    _put(store, foreign, "private-foreign", _logic_statement([], "!r"))
    ids = ["a", "a-challenge", "b", "b-challenge"]
    before = passport(store, project, asset_ids=ids)
    single = store.assess_joint_logic(project, [pair_a])
    assert single["status"] == "no_derived_conflict"
    joint = store.assess_joint_logic(project, [pair_a, pair_b])
    assert joint["status"] == "formal_conflict"
    assert joint["semantic_validity"] == "not_assessed"
    assert joint["conflicts"] == [{"symbol": "p", "positive_witness": [a],
                                   "negative_witness": [ca, b]}]
    assert joint["selected"] == [a, ca, b, cb]
    assert store.assess_joint_logic(project, [pair_b, pair_a]) == joint
    assert "private" not in str(joint)
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("statement", [
    "Ordinary natural language",
    'logic:{"if":[],"then":"p","then":"!p"}',
    'logic:{"if":["p","p"],"then":"!p"}',
    'logic:{"if":[],"then":true}',
])
def test_formal_joint_assessment_abstains_on_unsupported_statement(projects, statement):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    _, _, pair = _logic_pair(store, project, "a", _logic_statement([], "p"),
                              statement, evidence["id"])
    report = store.assess_joint_logic(project, [pair])
    assert report["status"] == "not_assessed"
    assert report["reason"] == "unsupported_statement"
    assert report["conflicts"] == []


def test_formal_joint_assessment_evidence_and_scope_gates(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    target, _, pair = _logic_pair(store, project, "a", _logic_statement([], "p"),
                                  _logic_statement([], "!p"), evidence["id"])
    _, _, other = _logic_pair(store, foreign, "b", _logic_statement([], "p"),
                               _logic_statement([], "!p"), evidence["id"])
    assert store.assess_joint_logic(project, [pair, other]) is None
    assert store.assess_joint_logic(foreign, [other])["reason"] == "review_unavailable"
    with pytest.raises(ValueError, match="duplicate"):
        store.assess_joint_logic(project, [pair, pair])
    _put(store, project, "a", _logic_statement([], "q"), target["revision"])
    assert store.assess_joint_logic(project, [pair]) is None
    assert not store.db.conn.in_transaction


def test_formal_joint_assessment_cycles_do_not_create_facts(projects):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    _, _, pair = _logic_pair(store, project, "a", _logic_statement(["q"], "p"),
                              _logic_statement(["p"], "q"), evidence["id"])
    assert store.assess_joint_logic(project, [pair])["status"] == "no_derived_conflict"


def test_formal_revision_preview_compares_conflicts_without_writing(projects):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    a, ca, pair_a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                                _logic_statement([], "!p"), evidence["id"])
    b, cb, pair_b = _logic_pair(store, project, "b", _logic_statement([], "q"),
                                _logic_statement([], "!r"), evidence["id"])
    before = passport(store, project, asset_ids=["a", "a-challenge", "b", "b-challenge"])
    proposed = _logic_statement([], "r")
    baseline = store.assess_joint_logic(project, [pair_a, pair_b])
    report = store.assess_joint_logic(project, [pair_a, pair_b],
                                      proposed_statements={pair_a[0]: proposed})
    preview = report.pop("proposal")
    assert report == baseline
    assert preview["status"] == "formal_conflict"
    assert preview["removed_conflicts"] == ["p"]
    assert preview["introduced_conflicts"] == ["r"]
    assert preview["remaining_conflicts"] == []
    assert preview["replacement_targets"] == [{
        "target": a, "statement_digest": hashlib.sha256(proposed.encode()).hexdigest()}]
    assert preview["conflicts"] == [{
        "symbol": "r", "positive_witness": [{**a, "hypothetical": True}],
        "negative_witness": [{**cb, "hypothetical": False}]}]
    assert preview["semantic_validity"] == "not_assessed"
    assert store.assess_joint_logic(project, [pair_b, pair_a],
                                    proposed_statements={pair_a[0]: proposed})["proposal"] == preview
    clean = store.assess_joint_logic(project, [pair_a, pair_b],
                                     proposed_statements={pair_a[0]: _logic_statement([], "s")})
    assert clean["proposal"]["status"] == "no_derived_conflict"
    assert clean["proposal"]["removed_conflicts"] == ["p"]
    same = store.assess_joint_logic(project, [pair_a, pair_b],
                                    proposed_statements={pair_a[0]: _logic_statement([], "p")})
    assert same["proposal"]["remaining_conflicts"] == ["p"]
    assert passport(store, project, asset_ids=["a", "a-challenge", "b", "b-challenge"]) == before
    assert not store.db.conn.in_transaction


def test_formal_revision_preview_rejects_unselected_and_stale_targets(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    a, _, pair = _logic_pair(store, project, "a", _logic_statement([], "p"),
                              _logic_statement([], "!p"), evidence["id"])
    private = _put(store, project, "private", _logic_statement([], "q"))
    other = _put(store, foreign, "foreign", _logic_statement([], "q"))
    replacement = _logic_statement([], "q")
    for invalid in ({}, {pair[1]: replacement}, {_exact_ref(private): replacement},
                    {_exact_ref(other): replacement}, {pair[0]: True}):
        with pytest.raises(ValueError, match="Invalid proposed"):
            store.assess_joint_logic(project, [pair], proposed_statements=invalid)
    unsupported = store.assess_joint_logic(project, [pair],
                                            proposed_statements={pair[0]: "Ordinary prose"})
    assert unsupported["status"] == "formal_conflict"
    assert unsupported["proposal"] == {"status": "not_assessed", "reason": "unsupported_statement"}
    _put(store, project, "a", replacement, a["revision"])
    assert store.assess_joint_logic(project, [pair],
                                    proposed_statements={pair[0]: replacement}) is None


def test_formal_candidate_comparison_preserves_baseline_and_writer_binding(projects, monkeypatch):
    store, project, foreign = projects
    approved, binding, b = _formal_preview_write_fixture(store, project)
    pairs = binding["pairs"]
    ref = _exact_ref(approved["target"])
    alternatives = [{ref: approved["statement"]},
                    {ref: _logic_statement([], "s")},
                    {ref: "Unformalized synthetic claim"}]
    baseline = store.assess_joint_logic(project, pairs)
    expected = [store.assess_joint_logic(project, pairs, proposed_statements=p)["proposal"]
                for p in alternatives]
    before = passport(store, project, asset_ids=["a", "a-challenge", "b", "b-challenge"])
    original = store._assess_joint_logic_snapshot
    snapshots = []

    def observe(conn, project_id, selected, proposals, revisions, current, context_refs):
        assert conn.in_transaction
        snapshots.append((revisions, current))
        return original(conn, project_id, selected, proposals, revisions, current, context_refs)

    with monkeypatch.context() as patch:
        patch.setattr(store, "_assess_joint_logic_snapshot", observe)
        report = store.compare_formal_revision_candidates(project, pairs, alternatives)
        assert len(snapshots) == 4
        assert all(r is snapshots[0][0] and c is snapshots[0][1] for r, c in snapshots)
    assert report["baseline"] == baseline
    assert report["alternatives"] == expected
    assert expected[0]["introduced_conflicts"] == ["r"]
    assert expected[1]["removed_conflicts"] == ["p"]
    assert expected[2] == {"status": "not_assessed", "reason": "unsupported_statement"}
    assert expected[0]["preview_digest"] == binding["digest"]
    assert store.compare_formal_revision_candidates(project, pairs[::-1], alternatives[::-1])[
        "alternatives"] == expected[::-1]
    assert store.compare_formal_revision_candidates(foreign, pairs, alternatives) is None
    for invalid in ([], alternatives * 3, [alternatives[0]] * 2,
                    [{pairs[0][1]: approved["statement"]}], [{}]):
        with pytest.raises(ValueError):
            store.compare_formal_revision_candidates(project, pairs, invalid)
    assert passport(store, project, asset_ids=["a", "a-challenge", "b", "b-challenge"]) == before
    assert not store.db.conn.in_transaction
    identity, = store.revise_joint_counterexamples(project, [approved], logic_preview=binding)
    assert identity["revision"] == 2
    assert store.compare_formal_revision_candidates(project, pairs, alternatives) is None


def test_generated_formal_candidates_preserve_conditions_and_review_scope(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    a, ca, pair_a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                                _logic_statement(["q"], "!p"), evidence["id"])
    b, cb, pair_b = _logic_pair(store, project, "b", _logic_statement([], "q"),
                                _logic_statement([], "!q"), evidence["id"])
    c, cc, pair_c = _logic_pair(store, project, "c", _logic_statement([], "r"),
                                _logic_statement([], "s"), evidence["id"])
    duplicate = store.put(project, "a-second-challenge", "counterexample",
                          _logic_statement(["q"], "!p"), "Synthetic rationale",
                          [_exact_ref(a), evidence["id"]])
    pair_duplicate = (_exact_ref(a), _exact_ref(duplicate))
    _put(store, project, "private-unselected", _logic_statement([], "!r"))
    pairs = [pair_a, pair_b, pair_c, pair_duplicate]
    ids = ["a", "a-challenge", "a-second-challenge", "b", "b-challenge",
           "c", "c-challenge", "private-unselected"]
    before = passport(store, project, asset_ids=ids)
    report = store.generate_formal_revision_candidates(project, pairs)
    assert report["baseline"] == store.assess_joint_logic(project, pairs)
    assert len(report["candidates"]) == 2
    proposals = [{pair_a[0]: _logic_statement(["q"], "!p")},
                 {pair_b[0]: _logic_statement([], "!q")}]
    assert [item["proposed_statements"] for item in report["candidates"]] == proposals
    assert report["candidates"][0]["challenger_refs"] == sorted([pair_a[1], pair_duplicate[1]])
    assert report["candidates"][1]["challenger_refs"] == [pair_b[1]]
    expected = store.compare_formal_revision_candidates(project, pairs, proposals)
    assert [item["proposal"] for item in report["candidates"]] == expected["alternatives"]
    assert report["candidates"][0]["proposal"]["removed_conflicts"] == ["p"]
    assert report["candidates"][1]["proposal"]["removed_conflicts"] == ["p", "q"]
    assert report == store.generate_formal_revision_candidates(project, pairs[::-1])
    assert "private-unselected" not in str(report)
    assert store.generate_formal_revision_candidates(project, [pair_a])["candidates"] == []
    assert store.generate_formal_revision_candidates(foreign, pairs) is None
    assert passport(store, project, asset_ids=ids) == before
    _put(store, project, "a", _logic_statement([], "t"), a["revision"])
    assert store.generate_formal_revision_candidates(project, pairs) is None
    assert not store.db.conn.in_transaction


def test_generated_formal_candidates_fail_closed_on_unsupported_or_excess_scope(projects):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    _, _, unsupported = _logic_pair(store, project, "unsupported",
                                     _logic_statement([], "p"), "Synthetic prose",
                                     evidence["id"])
    report = store.generate_formal_revision_candidates(project, [unsupported])
    assert report["baseline"]["status"] == "not_assessed"
    assert report["candidates"] == []
    pairs = []
    for i in range(9):
        symbol = f"p{i}"
        _, _, pair = _logic_pair(store, project, f"target-{i}",
                                  _logic_statement([], symbol),
                                  _logic_statement([], "!" + symbol), evidence["id"])
        pairs.append(pair)
    with pytest.raises(ValueError, match="eight"):
        store.generate_formal_revision_candidates(project, pairs)
    assert not store.db.conn.in_transaction


def test_generated_joint_candidates_are_opt_in_and_bind_atomic_write(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    a, ca, pair_a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                                _logic_statement([], "!p"), evidence["id"])
    b, cb, pair_b = _logic_pair(store, project, "b", _logic_statement([], "q"),
                                _logic_statement([], "!q"), evidence["id"])
    alt = store.put(project, "a-alt", "counterexample",
                    _logic_statement(["q"], "!p"), "Synthetic rationale",
                    [_exact_ref(a), evidence["id"]])
    pair_alt = (_exact_ref(a), _exact_ref(alt))
    pairs = [pair_a, pair_b, pair_alt]
    ids = ["a", "a-challenge", "a-alt", "b", "b-challenge"]
    before = passport(store, project, asset_ids=ids)
    single = store.generate_formal_revision_candidates(project, pairs)
    report = store.generate_formal_revision_candidates(project, pairs, include_joint=True)
    assert "joint_candidates" not in single
    assert {k: v for k, v in report.items() if k != "joint_candidates"} == single
    assert len(single["candidates"]) == 3
    joint = report["joint_candidates"]
    assert len(joint) == 2
    assert report == store.generate_formal_revision_candidates(
        project, pairs[::-1], include_joint=True)
    assert store.generate_formal_revision_candidates(foreign, pairs, include_joint=True) is None
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction
    for item in joint:
        proposal = item["proposed_statements"]
        assert set(proposal) == {pair_a[0], pair_b[0]}
        assert item["proposal"] == store.assess_joint_logic(
            project, pairs, proposed_statements=proposal)["proposal"]
        assert item["challenger_refs_by_target"][pair_b[0]] == [pair_b[1]]
    selected = next(item for item in joint
                    if item["proposed_statements"][pair_a[0]] == _logic_statement([], "!p"))
    assert selected["challenger_refs_by_target"][pair_a[0]] == [pair_a[1]]
    assert selected["proposal"]["removed_conflicts"] == ["p", "q"]
    reviews = store.prepare_joint_review(project, [pair_a, pair_b])["reviews"]
    approved = [
        dict(target=item["target"], challenger=item["challenger"],
             statement=selected["proposed_statements"][_exact_ref(item["target"])],
             rationale="Explicit synthetic approval",
             reviewed_evidence=item["eligible_evidence"])
        for item in reviews
    ]
    identities = store.revise_joint_counterexamples(
        project, approved, logic_preview={
            "pairs": pairs, "digest": selected["proposal"]["preview_digest"]})
    assert len(identities) == 2
    assert all(identity["revision"] == 2 for identity in identities)
    assert store.generate_formal_revision_candidates(project, pairs, include_joint=True) is None


def test_reviewed_receipt_atomicity_history_and_isolation(projects):
    import sqlite3
    from memory_server.cognitive_store import CognitiveIntegrityError

    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    a, ca, pair_a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                                _logic_statement([], "!p"), evidence["id"])
    b, cb, pair_b = _logic_pair(store, project, "b", _logic_statement([], "q"),
                                _logic_statement([], "!q"), evidence["id"])
    _put(store, project, "private-unselected", "Synthetic unselected")
    pairs = [pair_a, pair_b]
    proposed = {pair_a[0]: _logic_statement([], "!p"),
                pair_b[0]: _logic_statement([], "!q")}
    assessment = store.assess_joint_logic(project, pairs, proposed_statements=proposed)
    binding = {"pairs": pairs, "digest": assessment["proposal"]["preview_digest"]}
    approved = [
        dict(target=item["target"], challenger=item["challenger"],
             statement=proposed[_exact_ref(item["target"])],
             rationale="Synthetic explicit review",
             reviewed_evidence=item["eligible_evidence"])
        for item in store.prepare_joint_review(project, pairs)["reviews"]
    ]
    conn = store.db.conn
    ids = ["a", "a-challenge", "b", "b-challenge"]
    before = passport(store, project, asset_ids=ids)
    assert store.recall_revision_receipt(project, _exact_ref(a)) is None
    conn.execute("""CREATE TEMP TRIGGER receipt_failure
        BEFORE INSERT ON cognitive_revision_receipts WHEN NEW.asset_id = 'b'
        BEGIN SELECT RAISE(ABORT, 'synthetic receipt failure'); END""")
    try:
        with pytest.raises(sqlite3.IntegrityError, match="synthetic receipt failure"):
            store.revise_joint_counterexamples(project, approved, logic_preview=binding)
    finally:
        conn.execute("DROP TRIGGER receipt_failure")
    assert passport(store, project, asset_ids=ids) == before
    assert conn.execute("SELECT COUNT(*) FROM cognitive_revision_receipts").fetchone()[0] == 0
    successors = store.revise_joint_counterexamples(project, approved, logic_preview=binding)
    by_id = {i["asset_id"]: i for i in successors}
    receipt = store.recall_revision_receipt(project, _exact_ref(by_id["a"]))
    assert receipt == store.recall_revision_receipt(project, _exact_ref(by_id["b"]))
    assert receipt["receipt"]["formal_preview"]["assessment"] == assessment
    assert receipt["receipt"]["reviews"] == [
        {"target": item["target"], "successor": by_id[item["target"]["asset_id"]],
         "challenges": [{"challenger": item["challenger"],
                         "reviewed_evidence": item["reviewed_evidence"]}]}
        for item in approved
    ]
    assert "private-unselected" not in str(receipt)
    assert store.recall_revision_receipt(foreign, _exact_ref(by_id["a"])) is None
    assert store.recall_revision_receipt(project, _exact_ref(by_id["a"])[:-64] + "0" * 64) is None
    # History-only migration must not imply that a reviewed transaction ran locally.
    _import(store, foreign, passport(store, project, asset_ids=ids))
    assert store.recall_revision_receipt(foreign, _exact_ref(by_id["a"])) is None
    # Explicit receipt scope includes every member and formal premise;
    # an omitted sibling must not expand the export automatically.
    from memory_server.cognitive_continuity import recall_imported_receipt
    with pytest.raises(ValueError):
        passport(store, project, asset_ids=["a", "a-challenge"],
                 receipt_successors=[_exact_ref(by_id["a"])])
    portable = passport(store, project, asset_ids=ids,
                        receipt_successors=[_exact_ref(i) for i in successors])
    assert portable["payload"]["schema"] == "cogcontinuum/passport/3"
    assert len(portable["payload"]["receipts"]) == 1
    assert "private-unselected" not in canonical(portable)
    item = portable["payload"]["receipts"][0]
    assert item["receipt"] == receipt["receipt"]
    assert item["digest"] == receipt["digest"]
    # V4 may also carry a nonempty explicitly selected receipt history.
    combined = passport(store, project, asset_ids=ids + ["with-evidence"],
                        evidence_ids=[evidence["id"]], include_locations=True,
                        receipt_successors=[_exact_ref(by_id["a"])])
    assert combined["payload"]["receipts"] == [item]
    destination_v4 = MemoryDB(":memory:")
    try:
        target_v4 = CognitiveStore(destination_v4)
        pid_v4 = destination_v4.create_project("synthetic-v4")["id"]
        imported_v4 = _import(target_v4, pid_v4, combined)
        assert imported_v4["receipts_inserted"] == 1
        assert imported_v4["evidence_inserted"] == 1
        assert passport(target_v4, pid_v4, asset_ids=ids + ["with-evidence"],
                        evidence_ids=[evidence["id"]], include_locations=True,
                        imported_receipt_digests=[item["digest"]]) == combined
    finally:
        destination_v4.close()
    assert recall_imported_receipt(store, foreign, item["digest"]) is None
    # A failed archive insertion rolls back the same batch's new revisions.
    extra = _put(store, project, "archive-atomic", "Synthetic atomic history")
    with_extra = passport(store, project, asset_ids=ids + ["archive-atomic"],
                          receipt_successors=[_exact_ref(by_id["a"])])
    conn.execute("""CREATE TEMP TRIGGER archive_failure
        BEFORE INSERT ON cognitive_imported_receipts
        BEGIN SELECT RAISE(ABORT, 'synthetic archive failure'); END""")
    try:
        with pytest.raises(sqlite3.IntegrityError, match="synthetic archive failure"):
            _import(store, foreign, with_extra)
    finally:
        conn.execute("DROP TRIGGER archive_failure")
    assert store.recall_revision(foreign, _exact_ref(extra)) is None
    result = _import(store, foreign, portable)
    assert result["receipts_inserted"] == 1
    assert _import(store, foreign, portable)["receipts_inserted"] == 0
    assert recall_imported_receipt(store, foreign, item["digest"]) == {
        "scope": "imported_history_not_local_review", **item}
    assert recall_imported_receipt(store, project, item["digest"]) is None
    assert store.recall_revision_receipt(foreign, _exact_ref(by_id["a"])) is None
    # Archive export is a fresh, explicit selection, not an implicit grant.
    assert "receipts" not in passport(store, foreign, asset_ids=ids)["payload"]
    for invalid in ([], [item["digest"]] * 2, ["0" * 64], [None], item["digest"]):
        with pytest.raises(ValueError):
            passport(store, foreign, asset_ids=ids, imported_receipt_digests=invalid)
    with pytest.raises(ValueError):
        passport(store, project, asset_ids=ids, imported_receipt_digests=[item["digest"]])
    with pytest.raises(ValueError):
        passport(store, foreign, asset_ids=ids, receipt_successors=[_exact_ref(by_id["a"])])
    with pytest.raises((ValueError, CognitiveIntegrityError)):
        passport(store, foreign, asset_ids=["a", "a-challenge"],
                 imported_receipt_digests=[item["digest"]])
    _put(store, foreign, "private-archive-unselected")
    forwarded = passport(store, foreign, asset_ids=ids,
                         imported_receipt_digests=[item["digest"]])
    assert forwarded == portable
    assert "private-archive-unselected" not in canonical(forwarded)
    # Third independent database: preserve original origin/digest and avoid
    # creating local review authority after any number of transfers.
    destination = MemoryDB(":memory:")
    try:
        third = destination.create_project("synthetic-third")["id"]
        third_store = CognitiveStore(destination)
        assert _import(third_store, third, forwarded)["receipts_inserted"] == 1
        assert _import(third_store, third, forwarded)["receipts_inserted"] == 0
        assert recall_imported_receipt(third_store, third, item["digest"]) == {
            "scope": "imported_history_not_local_review", **item}
        assert third_store.recall_revision_receipt(third, _exact_ref(by_id["a"])) is None
        assert passport(third_store, third, asset_ids=ids,
                        imported_receipt_digests=[item["digest"]]) == portable
    finally:
        destination.close()
    # Combining local and archived selections of the identical original
    # receipt yields a single envelope and does not rewrite provenance.
    assert _import(store, project, forwarded)["receipts_inserted"] == 1
    assert passport(store, project, asset_ids=ids,
                    receipt_successors=[_exact_ref(by_id["a"])],
                    imported_receipt_digests=[item["digest"]]) == portable
    with conn:
        conn.execute("UPDATE cognitive_imported_receipts SET payload=? WHERE project_id=? AND digest=?",
                     ("{}", foreign, item["digest"]))
    with pytest.raises(CognitiveIntegrityError, match="Imported receipt integrity"):
        passport(store, foreign, asset_ids=ids, imported_receipt_digests=[item["digest"]])
    assert not conn.in_transaction
    with conn:
        conn.execute("UPDATE cognitive_imported_receipts SET payload=? WHERE project_id=? AND digest=?",
                     (canonical(item), foreign, item["digest"]))
    assert passport(store, foreign, asset_ids=ids,
                    imported_receipt_digests=[item["digest"]]) == portable
    import copy
    forged = copy.deepcopy(portable)
    altered = forged["payload"]["receipts"][0]
    altered["receipt"]["reviews"].pop()
    altered["digest"] = digest([altered["source_project"], altered["receipt"]])
    forged["digest"] = digest(forged["payload"])
    with pytest.raises(ValueError):
        _import(store, foreign, forged)
    newer = _put(store, project, "a", "Synthetic later revision", 2)
    assert store.recall_revision_receipt(project, _exact_ref(newer)) is None
    assert store.recall_revision_receipt(project, _exact_ref(by_id["a"])) == receipt

    # Even a recomputed receipt digest and identical sibling rows cannot
    # override the independently pinned historical successor evidence.
    import copy

    def overwrite(payload):
        with conn:
            conn.execute(
                "UPDATE cognitive_revision_receipts SET payload=?,digest=? WHERE project_id=?",
                (canonical(payload), digest([project, payload]), project))

    def wrong_pin(payload):
        payload["reviews"][0]["challenges"][0]["reviewed_evidence"][0]["span_digest"] = "0" * 64

    def no_challenge(payload):
        payload["reviews"][0]["challenges"] = []

    def wrong_preview_scope(payload):
        payload["formal_preview"]["assessment"]["selected"].pop()

    def wrong_proposal(payload):
        payload["formal_preview"]["assessment"]["proposal"]["replacement_targets"][0]["statement_digest"] = "0" * 64

    for mutate in (wrong_pin, no_challenge, wrong_preview_scope, wrong_proposal):
        tampered = copy.deepcopy(receipt["receipt"])
        mutate(tampered)
        overwrite(tampered)
        for identity in successors:
            with pytest.raises(CognitiveIntegrityError, match="receipt integrity"):
                store.recall_revision_receipt(project, _exact_ref(identity))
        assert not conn.in_transaction
    overwrite(receipt["receipt"])
    assert store.recall_revision_receipt(project, _exact_ref(by_id["a"])) == receipt
    with conn:
        conn.execute("UPDATE cognitive_revision_receipts SET digest=? WHERE project_id=? AND asset_id='b'",
                     ("0" * 64, project))
    for identity in successors:
        with pytest.raises(CognitiveIntegrityError, match="receipt integrity"):
            store.recall_revision_receipt(project, _exact_ref(identity))
    assert not conn.in_transaction


def test_generated_joint_candidate_bound_rejects_before_preview(projects, monkeypatch):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    pairs = []
    for i in range(4):
        symbol = f"j{i}"
        _, _, pair = _logic_pair(store, project, f"joint-{i}",
                                  _logic_statement([], symbol),
                                  _logic_statement([], "!" + symbol), evidence["id"])
        pairs.append(pair)
    assert len(store.generate_formal_revision_candidates(project, pairs)["candidates"]) == 4
    report = store.generate_formal_revision_candidates(project, pairs[:3], include_joint=True)
    assert len(report["candidates"]) == 3
    assert len(report["joint_candidates"]) == 4

    def unexpected_preview(*args, **kwargs):
        pytest.fail("Overflow must be rejected before evaluating candidates")

    monkeypatch.setattr(store, "_compare_formal_candidates_snapshot", unexpected_preview)
    with pytest.raises(ValueError, match="eight"):
        store.generate_formal_revision_candidates(project, pairs, include_joint=True)
    assert not store.db.conn.in_transaction
    with pytest.raises(ValueError, match="boolean"):
        store.generate_formal_revision_candidates(project, pairs, include_joint=1)


def test_formal_revision_preview_requires_baseline_evidence(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    _, _, pair = _logic_pair(store, foreign, "a", _logic_statement([], "p"),
                              _logic_statement([], "!p"), evidence["id"])
    report = store.assess_joint_logic(foreign, [pair],
                                      proposed_statements={pair[0]: _logic_statement([], "q")})
    assert report["reason"] == "review_unavailable"
    assert report["proposal"] == {"status": "not_assessed", "reason": "baseline_not_assessed"}
    assert not store.db.conn.in_transaction

def _formal_preview_write_fixture(store, project):
    _, _, evidence = _evidence_fixture(store, project)
    a, ca, pair_a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                                _logic_statement([], "!p"), evidence["id"])
    b, cb, pair_b = _logic_pair(store, project, "b", _logic_statement([], "q"),
                                _logic_statement([], "!r"), evidence["id"])
    pairs = [pair_a, pair_b]
    review = next(item for item in store.prepare_joint_review(project, pairs)["reviews"]
                  if item["target"] == a)
    proposed = _logic_statement([], "r")
    report = store.assess_joint_logic(project, pairs,
                                      proposed_statements={pair_a[0]: proposed})
    approved = dict(target=a, challenger=ca, statement=proposed,
                    rationale="Explicit synthetic approval",
                    reviewed_evidence=review["eligible_evidence"])
    binding = dict(pairs=pairs, digest=report["proposal"]["preview_digest"])
    return approved, binding, b


def test_formal_preview_binding_rechecks_and_applies_explicit_write(projects):
    store, project, _ = projects
    approved, binding, _ = _formal_preview_write_fixture(store, project)
    # Even a preview introducing a conflict is not an authorization decision.
    binding["pairs"].reverse()
    identity, = store.revise_joint_counterexamples(project, [approved],
                                                    logic_preview=binding)
    assert identity["revision"] == 2
    assert store.recall_revision(project, _exact_ref(identity))["asset"]["statement"] == approved["statement"]
    assert not store.db.conn.in_transaction
    with pytest.raises(ValueError, match="preview changed"):
        store.revise_joint_counterexamples(project, [approved], logic_preview=binding)


@pytest.mark.parametrize("failure", ["changed_statement", "wrong_digest", "stale_context",
                                     "omitted_pair", "bad_evidence", "foreign"])
def test_formal_preview_binding_rejects_without_writing(projects, failure):
    store, project, foreign = projects
    approved, binding, context = _formal_preview_write_fixture(store, project)
    if failure == "changed_statement":
        approved["statement"] = _logic_statement([], "s")
    elif failure == "wrong_digest":
        binding["digest"] = "0" * 64
    elif failure == "stale_context":
        _put(store, project, "b", _logic_statement([], "s"), context["revision"])
    elif failure == "omitted_pair":
        binding["pairs"] = binding["pairs"][1:]
    elif failure == "bad_evidence":
        approved["reviewed_evidence"][0]["span_digest"] = "0" * 64
    else:
        project = foreign
    ids = ["a", "a-challenge", "b", "b-challenge"]
    # For a foreign project there are no selected assets; inspect row counts
    # instead of requesting a nonexistent Passport.
    conn = store.db.conn
    before = conn.execute("SELECT * FROM cognitive_revisions ORDER BY project_id, asset_id, revision").fetchall()
    with pytest.raises(ValueError):
        store.revise_joint_counterexamples(project, [approved], logic_preview=binding)
    assert conn.execute("SELECT * FROM cognitive_revisions ORDER BY project_id, asset_id, revision").fetchall() == before
    assert not conn.in_transaction


def test_formal_preview_exposes_lost_consequences_even_when_conflict_resolves(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    _, _, a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                          _logic_statement([], "!p"), evidence["id"])
    _, _, b = _logic_pair(store, project, "b", _logic_statement(["p"], "q"),
                          _logic_statement(["q"], "!r"), evidence["id"])
    _put(store, project, "unselected", _logic_statement([], "secret"))
    _put(store, foreign, "foreign", _logic_statement([], "private"))
    ids = ["a", "a-challenge", "b", "b-challenge"]
    before = passport(store, project, asset_ids=ids)
    report = store.assess_joint_logic(project, [a, b],
                                      proposed_statements={a[0]: _logic_statement([], "s")})
    assert report["derived_literals"] == ["!p", "!r", "p", "q"]
    proposal = report["proposal"]
    assert proposal["removed_conflicts"] == ["p"]
    assert proposal["introduced_conflicts"] == []
    assert proposal["derived_literals"] == ["!p", "s"]
    assert proposal["removed_literals"] == ["!r", "p", "q"]
    assert proposal["introduced_literals"] == ["s"]
    assert proposal["remaining_literals"] == ["!p"]
    assert "secret" not in str(report) and "private" not in str(report)
    assert store.assess_joint_logic(project, [b, a],
                                    proposed_statements={a[0]: _logic_statement([], "s")}) == report
    assert passport(store, project, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


def test_formal_preview_keeps_consequences_with_alternative_proof(projects):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    _, _, a = _logic_pair(store, project, "a", _logic_statement([], "p"),
                          _logic_statement([], "!p"), evidence["id"])
    _, _, b = _logic_pair(store, project, "b", _logic_statement(["p"], "q"),
                          _logic_statement([], "q"), evidence["id"])
    report = store.assess_joint_logic(project, [a, b],
                                      proposed_statements={a[0]: _logic_statement([], "s")})
    assert report["derived_literals"] == ["!p", "p", "q"]
    assert report["proposal"]["removed_literals"] == ["p"]
    assert report["proposal"]["remaining_literals"] == ["!p", "q"]
    assert report["proposal"]["introduced_literals"] == ["s"]


def test_formal_preview_cycle_is_empty_not_abstained(projects):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    _, _, pair = _logic_pair(store, project, "a", _logic_statement(["q"], "p"),
                             _logic_statement(["p"], "q"), evidence["id"])
    report = store.assess_joint_logic(project, [pair],
                                      proposed_statements={pair[0]: _logic_statement([], "p")})
    assert report["derived_literals"] == []
    assert report["proposal"]["derived_literals"] == ["p", "q"]
    assert report["proposal"]["introduced_literals"] == ["p", "q"]
    assert report["proposal"]["removed_literals"] == []
    unsupported = store.assess_joint_logic(project, [pair],
                                            proposed_statements={pair[0]: "Ordinary prose"})
    assert "derived_literals" not in unsupported["proposal"]


def _independent_premise_fixture(store, project):
    steel, source, evidence = _evidence_fixture(store, project)
    a, ca, pair = _logic_pair(store, project, "a", _logic_statement([], "p"),
                              _logic_statement(["q"], "!p"), evidence["id"])
    span = steel.add_evidence(source["id"], "Synthetic premise", locator="section 2")
    premise = store.put(project, "premise", "method", _logic_statement([], "q"),
                        "Synthetic rationale", [span["id"]])
    return a, ca, pair, premise, span


def test_independent_formal_premise_enables_inference_and_bound_revision(projects):
    store, project, foreign = projects
    a, ca, pair, premise, span = _independent_premise_fixture(store, project)
    _put(store, project, "private-unselected", _logic_statement([], "secret"))
    _put(store, foreign, "private-foreign", _logic_statement([], "secret"))
    context = [_exact_ref(premise)]
    proposal = {pair[0]: _logic_statement([], "s")}
    baseline = store.assess_joint_logic(project, [pair], proposed_statements=proposal)
    assert baseline["status"] == "no_derived_conflict"
    assert store.assess_joint_logic(project, [pair], proposed_statements=proposal,
                                    context_refs=[]) == baseline
    ids = ["a", "a-challenge", "premise"]
    before = passport(store, project, asset_ids=ids)
    report = store.assess_joint_logic(project, [pair], proposed_statements=proposal,
                                      context_refs=context)
    assert report["conflicts"] == [{"symbol": "p", "positive_witness": [a],
                                    "negative_witness": [ca, premise]}]
    assert report["proposal"]["removed_conflicts"] == ["p"]
    assert report["proposal"]["remaining_literals"] == ["!p", "q"]
    assert "secret" not in str(report) and "private" not in str(report)
    assert passport(store, project, asset_ids=ids) == before
    review = store.prepare_counterexample_review(project, *pair)
    approved = dict(target=a, challenger=ca, statement=proposal[pair[0]],
                    rationale="Synthetic approved replacement",
                    reviewed_evidence=review["eligible_evidence"])
    binding = dict(pairs=[pair], digest=report["proposal"]["preview_digest"])
    with pytest.raises(ValueError, match="preview changed"):
        store.revise_joint_counterexamples(project, [approved], logic_preview=binding)
    assert passport(store, project, asset_ids=ids) == before
    revised, = store.revise_joint_counterexamples(
        project, [approved], logic_preview={**binding, "context_refs": context})
    assert revised["revision"] == 2
    assert store.recall_revision(project, _exact_ref(premise))["asset"]["statement"] == _logic_statement([], "q")
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("defect", ["stale", "damaged"])
def test_independent_premise_rechecked_inside_write_transaction(projects, defect):
    store, project, _ = projects
    a, ca, pair, premise, span = _independent_premise_fixture(store, project)
    context = [_exact_ref(premise)]
    proposed = _logic_statement([], "s")
    report = store.assess_joint_logic(project, [pair],
                                      proposed_statements={pair[0]: proposed}, context_refs=context)
    approved = dict(target=a, challenger=ca, statement=proposed,
                    rationale="Synthetic approved replacement",
                    reviewed_evidence=store.prepare_counterexample_review(project, *pair)["eligible_evidence"])
    if defect == "stale":
        _put(store, project, "premise", _logic_statement([], "r"), premise["revision"])
        assert store.assess_joint_logic(project, [pair], context_refs=context) is None
    else:
        with store.db.conn:
            store.db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                                  ("Damaged synthetic premise", span["id"]))
        assert store.assess_joint_logic(project, [pair], context_refs=context)["reason"] == "context_evidence_unavailable"
    conn = store.db.conn
    before = conn.execute("SELECT * FROM cognitive_revisions ORDER BY project_id, asset_id, revision").fetchall()
    with pytest.raises(ValueError, match="preview changed"):
        store.revise_joint_counterexamples(project, [approved], logic_preview={
            "pairs": [pair], "context_refs": context, "digest": report["proposal"]["preview_digest"]})
    assert conn.execute("SELECT * FROM cognitive_revisions ORDER BY project_id, asset_id, revision").fetchall() == before
    assert not conn.in_transaction


def test_independent_premise_scope_and_abstention(projects):
    store, project, foreign = projects
    a, ca, pair, premise, span = _independent_premise_fixture(store, project)
    ref = _exact_ref(premise)
    other = _put(store, foreign, "other", _logic_statement([], "q"))
    unverified = _put(store, project, "unverified", _logic_statement([], "q"))
    constraint = store.put(project, "constraint", "constraint", _logic_statement([], "q"),
                           "Synthetic constraint", [span["id"]])
    assert store.assess_joint_logic(project, [pair], context_refs=[_exact_ref(other)]) is None
    assert store.assess_joint_logic(project, [pair], context_refs=[_exact_ref(unverified)])["reason"] == "context_evidence_unavailable"
    assert store.assess_joint_logic(project, [pair], context_refs=[_exact_ref(constraint)])["reason"] == "unsupported_statement"
    for invalid in ([ref, ref], [pair[0]], [ref] * 17, [None], ref):
        with pytest.raises(ValueError, match="formal context"):
            store.assess_joint_logic(project, [pair], context_refs=invalid)
    with pytest.raises(ValueError, match="Invalid proposed"):
        store.assess_joint_logic(project, [pair], context_refs=[ref],
                                 proposed_statements={ref: _logic_statement([], "r")})
    assert not store.db.conn.in_transaction


def test_standalone_formal_scope_derives_conflict_without_challenge_pairs(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    def premise(key, conditions, conclusion):
        return store.put(project, key, "method", _logic_statement(conditions, conclusion),
                         "Synthetic premise", [evidence["id"]])
    a = premise("a", [], "p")
    b = premise("b", ["p"], "q")
    c = premise("c", ["q"], "!p")
    premise("unselected", [], "private")
    _put(store, foreign, "foreign", _logic_statement([], "secret"))
    refs = [_exact_ref(x) for x in (a, b, c)]
    before = passport(store, project, asset_ids=["a", "b", "c"])
    report = store.assess_joint_logic(project, context_refs=refs)
    assert report["status"] == "formal_conflict"
    assert report["derived_literals"] == ["!p", "p", "q"]
    assert report["conflicts"] == [{"symbol": "p", "positive_witness": [a],
                                    "negative_witness": [a, b, c]}]
    assert report["selected"] == [a, b, c]
    assert report["semantic_validity"] == "not_assessed"
    assert "proposal" not in report and "private" not in str(report) and "secret" not in str(report)
    assert store.assess_joint_logic(project, [], context_refs=refs[::-1]) == report
    assert passport(store, project, asset_ids=["a", "b", "c"]) == before
    assert not store.db.conn.in_transaction


def test_standalone_formal_scope_preserves_authorization_and_evidence_gates(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    premise = store.put(project, "premise", "method", _logic_statement([], "p"),
                        "Synthetic premise", [evidence["id"]])
    ref = _exact_ref(premise)
    unverified = _put(store, project, "unverified", _logic_statement([], "q"))
    other = _put(store, foreign, "other", _logic_statement([], "q"))
    constraint = store.put(project, "constraint", "constraint", _logic_statement([], "p"),
                           "Synthetic constraint", [evidence["id"]])
    before = store.db.conn.execute("SELECT * FROM cognitive_revisions ORDER BY project_id,asset_id,revision").fetchall()
    assert store.assess_joint_logic(project, context_refs=[ref])["derived_literals"] == ["p"]
    assert store.assess_joint_logic(project, context_refs=[ref, _exact_ref(other)]) is None
    assert store.assess_joint_logic(project, context_refs=[ref, _exact_ref(unverified)])["reason"] == "context_evidence_unavailable"
    assert store.assess_joint_logic(project, context_refs=[ref, _exact_ref(constraint)])["reason"] == "unsupported_statement"
    with pytest.raises(ValueError, match="scope required"):
        store.assess_joint_logic(project)
    with pytest.raises(ValueError, match="requires review pairs"):
        store.assess_joint_logic(project, context_refs=[ref],
                                 proposed_statements={ref: _logic_statement([], "q")})
    with pytest.raises(ValueError, match="review pairs"):
        store.prepare_joint_review(project, [])
    with pytest.raises(ValueError, match="formal context"):
        store.assess_joint_logic(project, context_refs=[ref, ref])
    assert store.db.conn.execute("SELECT * FROM cognitive_revisions ORDER BY project_id,asset_id,revision").fetchall() == before
    _put(store, project, "premise", _logic_statement([], "q"), premise["revision"])
    assert store.assess_joint_logic(project, context_refs=[ref]) is None
    assert not store.db.conn.in_transaction

def test_standalone_derivation_witnesses_and_evidence_bindings(projects):
    store, project, foreign = projects
    _, _, evidence = _evidence_fixture(store, project)
    def premise(key, conditions, conclusion):
        return store.put(project, key, "method", _logic_statement(conditions, conclusion),
                         "Synthetic premise", [evidence["id"]])
    a = premise("a", [], "p")
    b = premise("b", ["p"], "q")
    c = premise("c", ["q", "p"], "!r")
    d = premise("d", ["never"], "never")
    e = premise("e", [], "unrelated")
    premise("unselected", [], "private")
    _put(store, foreign, "foreign", _logic_statement([], "secret"))
    refs = [_exact_ref(x) for x in (a, b, c, d, e)]
    before = passport(store, project, asset_ids=["a", "b", "c", "d", "e"])
    report = store.assess_joint_logic(project, context_refs=refs)
    assert report["status"] == "no_derived_conflict"
    assert report["derived_literals"] == ["!r", "p", "q", "unrelated"]
    assert report["derivation_witnesses"] == [
        {"literal": "!r", "witness": [a, b, c]},
        {"literal": "p", "witness": [a]},
        {"literal": "q", "witness": [a, b]},
        {"literal": "unrelated", "witness": [e]},
    ]
    assert [item["identity"] for item in report["premise_evidence"]] == [a, b, c, d, e]
    for item in report["premise_evidence"]:
        assert len(item["eligible_evidence"]) == 1
        binding = item["eligible_evidence"][0]
        assert set(binding) == {"reference", "span_digest", "source_digest"}
        assert binding["reference"] == evidence["id"]
        assert len(binding["span_digest"]) == len(binding["source_digest"]) == 64
    assert "private" not in str(report) and "secret" not in str(report)
    assert report == store.assess_joint_logic(project, context_refs=refs[::-1])
    assert passport(store, project, asset_ids=["a", "b", "c", "d", "e"]) == before
    assert not store.db.conn.in_transaction


def test_standalone_derivation_empty_and_abstained_are_distinct(projects):
    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    loop = store.put(project, "loop", "method", _logic_statement(["p"], "p"),
                     "Synthetic cycle", [evidence["id"]])
    unsupported = store.put(project, "unsupported", "method", "Ordinary text",
                            "Synthetic premise", [evidence["id"]])
    report = store.assess_joint_logic(project, context_refs=[_exact_ref(loop)])
    assert report["derived_literals"] == report["derivation_witnesses"] == []
    assert len(report["premise_evidence"]) == 1
    report = store.assess_joint_logic(
        project, context_refs=[_exact_ref(loop), _exact_ref(unsupported)])
    assert report["status"] == "not_assessed"
    assert "derivation_witnesses" not in report and "premise_evidence" not in report
    assert not store.db.conn.in_transaction


def test_formal_replay_across_authorized_passport_evidence_migration(projects, tmp_path):
    from memory_server.cognitive_replay import FormalReplayCase, evaluate_formal_replay

    store, source, foreign = projects
    steel, _, evidence = _evidence_fixture(store, source)
    a = store.put(source, "a", "method", _logic_statement([], "p"),
                  "Synthetic premise", [evidence["id"]])
    b = store.put(source, "b", "method", _logic_statement(["p"], "!p"),
                  "Synthetic premise", [evidence["id"]])
    foreign_asset = _put(store, foreign, "foreign", _logic_statement([], "secret"))
    hidden = _put(store, source, "unselected", _logic_statement([], "private"))
    refs = (_exact_ref(a), _exact_ref(b))
    binding = {"reference": evidence["id"],
               "span_digest": hashlib.sha256(b"Synthetic rule").hexdigest(),
               "source_digest": hashlib.sha256(b"Synthetic manual").hexdigest()}
    base = {"status": "formal_conflict", "reason": None,
            "semantic_validity": "not_assessed", "selected": [a, b],
            "conflicts": [{"symbol": "p", "positive_witness": [a],
                           "negative_witness": [a, b]}]}
    expected = {**base, "derived_literals": ["!p", "p"],
                "derivation_witnesses": [{"literal": "!p", "witness": [a, b]},
                                         {"literal": "p", "witness": [a]}],
                "premise_evidence": [
                    {"identity": identity, "eligible_evidence": [binding]}
                    for identity in (a, b)]}
    case = FormalReplayCase("completed", refs, expected)
    assert evaluate_formal_replay(store, source, [case])["passed"] == 1
    from memory_server.cognitive_replay import ReplayCase, evaluate_replay
    from memory_server.context_compiler import compile_context
    identities = tuple((i["asset_id"], i["revision"], i["digest"]) for i in (a, b))

    def wire_cases(oracle):
        return [ReplayCase("migration-" + fmt, "logic", (), identities, (),
                           candidate_limit=2, output_format=fmt,
                           formal_refs=refs, formal_report=oracle)
                for fmt in ("json", "chat_messages")]

    assert evaluate_replay(store, source, wire_cases(expected))["passed"] == 2
    original = {c.output_format: compile_context(
        store, source, c.task, candidate_limit=2, output_format=c.output_format,
        formal_refs=refs) for c in wire_cases(expected)}
    history = passport(store, source, asset_ids=["a", "b"])
    bundle = passport(store, source, asset_ids=["a", "b"],
                      evidence_ids=[evidence["id"]])
    dest_db = MemoryDB(str(tmp_path / "formal-destination.db"))
    try:
        dest = CognitiveStore(dest_db)
        project = dest_db.create_project("synthetic-formal-destination")["id"]
        _import(dest, project, history)
        abstained = {**base, "status": "not_assessed",
                     "reason": "context_evidence_unavailable", "conflicts": []}
        missing = FormalReplayCase("missing", (_exact_ref(hidden),), None)
        foreign_case = FormalReplayCase("foreign", (_exact_ref(foreign_asset),), None)
        cases = [FormalReplayCase("abstained", refs, abstained), missing, foreign_case]
        assert evaluate_formal_replay(dest, project, cases)["passed"] == 3
        assert evaluate_formal_replay(dest, project, [case])["failed"] == 1
        assert evaluate_replay(dest, project, wire_cases(abstained))["passed"] == 2
        assert evaluate_replay(dest, project, wire_cases(expected))["failed"] == 2
        _import(dest, project, bundle)
        before = passport(dest, project, asset_ids=["a", "b"],
                          evidence_ids=[evidence["id"]])
        replay = evaluate_formal_replay(dest, project, [case, missing, foreign_case])
        assert replay["passed"] == 3 and replay["failed"] == 0
        assert replay["scope"] == "local_standalone_formal_replay_only"
        wire_replay = evaluate_replay(dest, project, wire_cases(expected))
        assert wire_replay["passed"] == 2 and wire_replay["failed"] == 0
        for c in wire_cases(expected):
            migrated = compile_context(dest, project, c.task, candidate_limit=2,
                                       output_format=c.output_format, formal_refs=refs)
            assert migrated == original[c.output_format]
            for marker in ("unselected", "foreign", "synthetic://manual",
                           "Synthetic manual", "Synthetic rule"):
                assert marker not in migrated["serialized_context"]
                assert marker not in canonical(wire_replay)
        assert all(all(item["checks"].values()) for item in replay["results"])
        for private in (a["digest"], b["digest"], evidence["id"], binding["source_digest"],
                        "Synthetic manual", "Synthetic rule", "unselected", "private"):
            assert private not in canonical(replay)
        assert passport(dest, project, asset_ids=["a", "b"],
                        evidence_ids=[evidence["id"]]) == before
        assert not dest_db.conn.in_transaction
    finally:
        dest_db.close()


def test_formal_replay_rejects_wrong_oracle_and_malformed_output(projects, monkeypatch):
    from memory_server.cognitive_replay import FormalReplayCase, evaluate_formal_replay

    store, project, _ = projects
    _, _, evidence = _evidence_fixture(store, project)
    a = store.put(project, "a", "method", _logic_statement(["p"], "p"),
                  "Synthetic cycle", [evidence["id"]])
    refs = (_exact_ref(a),)
    expected = {"status": "no_derived_conflict", "reason": None,
                "conflicts": [], "semantic_validity": "not_assessed", "selected": [a],
                "derived_literals": [], "derivation_witnesses": [],
                "premise_evidence": [{"identity": a, "eligible_evidence": [
                    {"reference": evidence["id"],
                     "span_digest": hashlib.sha256(b"Synthetic rule").hexdigest(),
                     "source_digest": hashlib.sha256(b"Synthetic manual").hexdigest()}]}]}
    case = FormalReplayCase("empty", refs, expected)
    wrong = FormalReplayCase("wrong", refs, {**expected, "derived_literals": ["p"],
                                               "derivation_witnesses": [
                                                   {"literal": "p", "witness": [a]}]})
    assert evaluate_formal_replay(store, project, [case, wrong])["passed"] == 1
    with pytest.raises(ValueError):
        evaluate_formal_replay(store, project, [case, case])
    with pytest.raises(ValueError):
        evaluate_formal_replay(store, project, [FormalReplayCase("bad", refs, {})])
    with pytest.raises(ValueError):
        evaluate_formal_replay(store, project, [])
    # Unexpected fields and non-serializable output must fail without echoing data.
    for output in ({**expected, "extra": "private marker"}, {"bad": object()}):
        monkeypatch.setattr(store, "assess_joint_logic", lambda *args, **kwargs: output)
        result = evaluate_formal_replay(store, project, [case])
        assert result["failed"] == 1
        assert not result["results"][0]["checks"]["report_exact"]
        assert "private marker" not in canonical(result)
    outputs = iter([expected, {**expected, "derived_literals": ["p"]}])
    monkeypatch.setattr(store, "assess_joint_logic", lambda *args, **kwargs: next(outputs))
    checks = evaluate_formal_replay(store, project, [case])["results"][0]["checks"]
    assert checks == {"report_exact": True, "deterministic": False}

    # Even matching malformed oracles cannot manufacture a passing report.
    invalid = [
        {**expected, "derived_literals": ["p"]},
        {**expected, "premise_evidence": []},
        {**expected, "premise_evidence": [{"identity": a, "eligible_evidence": [
            {"reference": evidence["id"], "span_digest": "invalid",
             "source_digest": hashlib.sha256(b"Synthetic manual").hexdigest()}]}]},
        {**expected, "derived_literals": ["p"], "derivation_witnesses": [
            {"literal": "p", "witness": [{**a, "asset_id": "unselected"}]}]},
        {**expected, "derived_literals": ["!p", "p"], "derivation_witnesses": [
            {"literal": "!p", "witness": [a]}, {"literal": "p", "witness": [a]}]},
    ]
    for malformed in invalid:
        monkeypatch.setattr(store, "assess_joint_logic", lambda *args, **kwargs: malformed)
        with pytest.raises(ValueError):
            evaluate_formal_replay(store, project, [FormalReplayCase("bad", refs, malformed)])

    # A provider may reuse a mutable result; freeze the first observation.
    shared = dict(wrong.expected_report)
    calls = []
    def reused_report(*args, **kwargs):
        if calls:
            shared.clear()
            shared.update(expected)
        calls.append(True)
        return shared
    monkeypatch.setattr(store, "assess_joint_logic", reused_report)
    result = evaluate_formal_replay(store, project, [case])
    assert result["failed"] == 1
    assert result["results"][0]["checks"] == {"report_exact": False, "deterministic": False}

    def operational_failure(*args, **kwargs):
        raise RuntimeError("Synthetic operational failure")
    monkeypatch.setattr(store, "assess_joint_logic", operational_failure)
    with pytest.raises(RuntimeError):
        evaluate_formal_replay(store, project, [case])


@pytest.mark.parametrize("output_format", ["json", "chat_messages"])
def test_formal_context_binds_visible_premises_budget_and_independent_oracle(projects, output_format):
    import json
    from memory_server.context_compiler import compile_context, ContextBudgetError
    from memory_server.cognitive_replay import ReplayCase, evaluate_replay
    store, project, foreign = projects
    _, source, evidence = _evidence_fixture(store, project)
    a = store.put(project, "a", "method", _logic_statement([], "p"),
                  "Synthetic premise", [evidence["id"]])
    b = store.put(project, "b", "method", _logic_statement(["p"], "!p"),
                  "Synthetic premise", [evidence["id"]])
    z = store.put(project, "z", "method", _logic_statement([], "private_marker"),
                  "Synthetic optional", [evidence["id"]])
    other = _put(store, foreign, "foreign", _logic_statement([], "foreign_marker"))
    refs = (_exact_ref(a), _exact_ref(b))
    binding = {"reference": evidence["id"], "span_digest": evidence["content_hash"],
               "source_digest": source["content_hash"]}
    expected = {
        "status": "formal_conflict", "reason": None, "semantic_validity": "not_assessed",
        "selected": [a, b], "derived_literals": ["!p", "p"],
        "conflicts": [{"symbol": "p", "positive_witness": [a], "negative_witness": [a, b]}],
        "derivation_witnesses": [{"literal": "!p", "witness": [a, b]},
                                 {"literal": "p", "witness": [a]}],
        "premise_evidence": [{"identity": i, "eligible_evidence": [binding]} for i in (a, b)],
    }
    before = passport(store, project, asset_ids=["a", "b", "z"])
    def compile_(**kwargs):
        return compile_context(store, project, "logic", output_format=output_format, **kwargs)
    def decode(result):
        data = json.loads(result["serialized_context"])
        if output_format == "chat_messages":
            assert data[0]["role"] == "user"
            return json.loads(data[0]["content"])
        return data
    initial = compile_(candidate_limit=2, formal_refs=refs)
    payload = decode(initial)
    assert payload["schema"] == "cogcontinuum/context/5"
    assert payload["base_schema"] == "cogcontinuum/context/1"
    assert payload["formal_assessment"] == expected
    assert [x["asset_id"] for x in payload["context"]] == ["a", "b"]
    assert compile_(candidate_limit=2, formal_refs=refs[::-1]) == initial
    # A lower-ranked mandatory premise must remain visible even when other
    # optional candidates cannot fit. A proof may never be truncated.
    limited = compile_(candidate_limit=3, formal_refs=refs, max_bytes=initial["bytes"])
    assert limited["bytes"] <= initial["bytes"]
    assert decode(limited)["formal_assessment"] == expected
    assert decode(limited)["omitted_due_to_budget"] == 1
    assert "private_marker" not in limited["serialized_context"]
    assert "foreign_marker" not in limited["serialized_context"]
    assert "synthetic://manual" not in limited["serialized_context"]
    assert "section 1" not in limited["serialized_context"]
    with pytest.raises(ContextBudgetError):
        compile_(candidate_limit=2, formal_refs=refs, max_bytes=initial["bytes"] - 1)
    # Unselected, foreign, invalid and stale scope cannot silently become
    # an apparently successful proof.
    for invalid in ((), refs + (_exact_ref(z),), refs + (_exact_ref(other),)):
        with pytest.raises(ValueError):
            compile_(candidate_limit=2, formal_refs=invalid)
    ordinary = decode(compile_(candidate_limit=2))
    assert ordinary["schema"] == "cogcontinuum/context/1"
    assert "formal_assessment" not in ordinary
    case = ReplayCase("formal-context", "logic", (), tuple(
        (i["asset_id"], i["revision"], i["digest"]) for i in (a, b)), (),
        candidate_limit=3, max_bytes=initial["bytes"], output_format=output_format,
        formal_refs=refs, formal_report=expected)
    report = evaluate_replay(store, project, [case])
    assert report["passed"] == 1
    assert report["results"][0]["checks"]["formal_visible_premises_and_evidence"]
    assert report["results"][0]["checks"]["formal_report_exact"]
    assert passport(store, project, asset_ids=["a", "b", "z"]) == before
    _put(store, project, "a", _logic_statement([], "q"), a["revision"])
    with pytest.raises(ValueError):
        compile_(candidate_limit=2, formal_refs=refs)
    assert not store.db.conn.in_transaction


def test_formal_context_abstains_without_evidence_and_preserves_base_schema(projects):
    import json
    from memory_server.context_compiler import compile_context
    from memory_server.cognitive_replay import ReplayCase, evaluate_replay
    store, project, _ = projects
    a = _put(store, project, "unverified", _logic_statement([], "p"))
    refs = (_exact_ref(a),)
    expected = {"status": "not_assessed", "reason": "context_evidence_unavailable",
                "semantic_validity": "not_assessed", "selected": [a], "conflicts": []}
    result = compile_context(store, project, "unverified", formal_refs=refs,
                             include_dependencies=True)
    data = json.loads(result["serialized_context"])
    assert data["base_schema"] == "cogcontinuum/context/2"
    assert data["formal_assessment"] == expected
    assert data["context"][0]["dependencies"] == []
    case = ReplayCase("formal-abstain", "unverified", (), (
        (a["asset_id"], a["revision"], a["digest"]),), (),
        dependencies=(), formal_refs=refs, formal_report=expected)
    assert evaluate_replay(store, project, [case])["passed"] == 1
    assert not store.db.conn.in_transaction


def test_structural_replay_freezes_first_wire_observation(projects, monkeypatch):
    from memory_server import cognitive_replay
    from memory_server.context_compiler import compile_context

    store, project, _ = projects
    asset = _put(store, project, "synthetic", "Synthetic premise")
    case = cognitive_replay.ReplayCase(
        "wire-snapshot", "synthetic", (),
        ((asset["asset_id"], asset["revision"], asset["digest"]),), ())
    original = compile_context(store, project, case.task)
    assert cognitive_replay.evaluate_replay(store, project, [case])["passed"] == 1
    shared = dict(original)
    calls = []

    def reused_response(*args, **kwargs):
        if calls:
            shared["digest"] = "0" * 64
        calls.append(True)
        return shared

    monkeypatch.setattr(cognitive_replay, "compile_context", reused_response)
    report = cognitive_replay.evaluate_replay(store, project, [case])
    assert report["failed"] == 1
    assert report["results"][0]["checks"]["deterministic"] is False
    assert report["results"][0]["checks"]["byte_budget_and_digest"] is True

    # A boolean is not an integer on the wire, even when False == 0.
    malformed = dict(original, omitted_due_to_budget=False)
    monkeypatch.setattr(cognitive_replay, "compile_context", lambda *a, **kw: malformed)
    report = cognitive_replay.evaluate_replay(store, project, [case])
    assert report["failed"] == 1
    assert report["results"][0]["checks"]["context_envelope"] is False

    outputs = iter((original, {"malformed": object()}))
    monkeypatch.setattr(cognitive_replay, "compile_context", lambda *a, **kw: next(outputs))
    report = cognitive_replay.evaluate_replay(store, project, [case])
    assert report["failed"] == 1
    assert report["results"][0]["checks"]["deterministic"] is False


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_prepare_behavior_pair_from_independent_context(projects, fmt):
    import json
    from dataclasses import replace
    from memory_server.cognitive_replay import (
        BehaviorCase, ReplayCase, prepare_behavior_pair, compare_behavior,
    )
    from memory_server.context_compiler import compile_context

    store, project, other = projects
    asset = _put(store, project, "synthetic-rule", "Synthetic rule: choose blue")
    _put(store, other, "foreign-private", "Foreign private marker")
    identity = (asset["asset_id"], asset["revision"], asset["digest"])
    case = BehaviorCase("synthetic-pair", "application", "B", "apply", (identity,))
    replay = ReplayCase(case.case_id, "synthetic", (), (identity,), (),
                        candidate_limit=1, output_format=fmt)
    compiled = compile_context(store, project, replay.task,
                               candidate_limit=1, output_format=fmt)
    before = passport(store, project, asset_ids=["synthetic-rule"])
    options = (("A", "red"), ("B", "blue"))
    question = "Which color should be selected under the synthetic rule?"

    def prepare(**overrides):
        kwargs = dict(case=case, question=question, options=options,
                      replay_case=replay, compiled=compiled,
                      expected_context_digest=compiled["digest"])
        return prepare_behavior_pair(**{**kwargs, **overrides})

    pair = prepare()
    assert pair == prepare()
    assert pair["scope"] == "local_prepared_paired_behavior_only"
    assert pair["context_digest"] == compiled["digest"]
    baseline, inherited = (json.loads(pair[k]["serialized_messages"])
                           for k in ("baseline", "inherited"))
    assert len(baseline) == 1 and len(inherited) == 2
    assert baseline[0] == inherited[-1]
    assert all(m["role"] == "user" for m in inherited)
    context = json.loads(inherited[0]["content"])
    assert context["context"][0]["asset_id"] == "synthetic-rule"
    prompt = json.loads(baseline[0]["content"])
    assert set(prompt) == {"case_id", "question", "options", "response_contract"}
    assert prompt["question"] == question and prompt["options"] == dict(options)
    assert asset["digest"] not in baseline[0]["content"]
    assert "Foreign private marker" not in canonical(pair)
    for arm in ("baseline", "inherited"):
        wire = pair[arm]["serialized_messages"]
        assert hashlib.sha256(wire.encode()).hexdigest() == pair[arm]["digest"]

    # Synthetic response fixture only; no model executed.
    raw = canonical({"case_id": case.case_id, "choice": "B", "decision": "apply",
                     "citations": [dict(zip(("asset_id", "revision", "digest"), identity))]})
    comparison = compare_behavior([case], {}, {case.case_id: raw})
    assert comparison["overall"]["metrics"]["full_exact"]["inherited_only"] == 1

    from memory_server.cognitive_replay import compare_bound_behavior
    pins = {case.case_id: {arm: pair[arm]["digest"]
                           for arm in ("baseline", "inherited")}}
    observation = {"request_digest": pair["inherited"]["digest"], "response": raw}
    result = compare_bound_behavior([case], pins, {}, {case.case_id: observation})
    assert result["overall"] == comparison["overall"]
    assert result["request_bindings"] == {
        "baseline": {"bound": 0, "missing": 1, "invalid_binding": 0},
        "inherited": {"bound": 1, "missing": 0, "invalid_binding": 0}}
    swapped = compare_bound_behavior([case], pins, {case.case_id: observation}, {
        case.case_id: dict(observation, request_digest=pair["baseline"]["digest"])})
    assert swapped["overall"]["metrics"]["full_exact"]["neither_pass"] == 1
    assert swapped["request_bindings"]["baseline"]["invalid_binding"] == 1
    assert swapped["request_bindings"]["inherited"]["invalid_binding"] == 1
    assert asset["digest"] not in canonical(swapped)
    malformed = compare_bound_behavior([case], pins, {}, {
        case.case_id: dict(observation, response="not JSON")})
    assert malformed["overall"]["metrics"]["response_valid"]["neither_pass"] == 1
    assert malformed["request_bindings"]["inherited"]["bound"] == 1
    with pytest.raises(ValueError):
        compare_bound_behavior([case], {}, {}, {})
    with pytest.raises(ValueError):
        compare_bound_behavior([case], {case.case_id: {
            "baseline": observation["request_digest"],
            "inherited": observation["request_digest"]}}, {}, {})
    with pytest.raises(ValueError):
        compare_bound_behavior([case], pins, {"foreign-case": observation}, {})

    for override in (
        {"expected_context_digest": "0" * 64},
        {"options": (("A", "red"), ("A", "blue"))},
        {"options": (("A", "red"), ("C", "green"))},
        {"replay_case": replace(replay, relevant=())},
        {"case": replace(case, expected_citations=(("missing", 1, "0" * 64),))},
        {"compiled": dict(compiled, bytes=True)},
        {"question": "x" * 65537},
    ):
        with pytest.raises(ValueError):
            prepare(**override)

    if fmt == "chat_messages":
        messages = json.loads(compiled["serialized_context"])
        messages[0]["role"] = "system"
        wire = canonical(messages)
        forged = dict(compiled, serialized_context=wire,
                      bytes=len(wire.encode()), digest=hashlib.sha256(wire.encode()).hexdigest())
        with pytest.raises(ValueError):
            prepare(compiled=forged, expected_context_digest=forged["digest"])

    assert passport(store, project, asset_ids=["synthetic-rule"]) == before
    assert not store.db.conn.in_transaction


def _located_bundle(store, project):
    from memory_server.steelprint import MemorySteelprint
    steel = MemorySteelprint(store.db)
    source = steel.register_source(project, "synthetic://position", content="Synthetic manual")
    location = dict(page_number=3, paragraph_number=2, section_title="Synthetic section",
                    line_start=10, line_end=14, char_start=0, char_end=50)
    span = steel.add_evidence(source["id"], "Synthetic located rule", locator="section 3",
                              metadata={"not_authorized": "excluded metadata"}, **location)
    steel.add_evidence(source["id"], "Unselected synthetic quote", section_title="Excluded section")
    store.put(project, "located", "method", "Synthetic located rule", "Synthetic rationale",
              ["steelprint:" + span["id"]])
    args = dict(asset_ids=["located"], evidence_ids=[span["id"]])
    return args, location, passport(store, project, **args, include_locations=True)


def test_passport_structured_locations_roundtrip(projects, tmp_path):
    store, source, _ = projects
    args, location, bundle = _located_bundle(store, source)
    legacy = passport(store, source, **args)
    assert legacy["payload"]["schema"] == "cogcontinuum/passport/2"
    assert "location" not in legacy["payload"]["evidence"][0]
    assert bundle["payload"]["schema"] == "cogcontinuum/passport/4"
    assert bundle["payload"]["evidence"][0]["location"] == location
    assert "Excluded section" not in canonical(bundle)
    assert "excluded metadata" not in canonical(bundle)
    with pytest.raises(ValueError):
        passport(store, source, asset_ids=["located"], include_locations=True)
    dest = MemoryDB(str(tmp_path / "located-destination.db"))
    try:
        pid = dest.create_project("destination")["id"]
        target = CognitiveStore(dest)
        assert _import(target, pid, bundle)["evidence_inserted"] == 1
        assert _import(target, pid, bundle)["evidence_inserted"] == 0
        assert passport(target, pid, **args, include_locations=True) == bundle
        assert passport(target, pid, **args) == legacy
        row = dest.conn.execute("SELECT * FROM evidence_spans WHERE id=?",
                                (args["evidence_ids"][0],)).fetchone()
        assert {key: row[key] for key in location} == location
        assert row["metadata"] == "{}"
        assert dest.conn.execute("SELECT trust_score FROM provenance_sources").fetchone()[0] == 0.0
    finally:
        dest.close()


@pytest.mark.parametrize("mutation", [
    {"page_number": True}, {"line_start": -1}, {"line_start": 15},
    {"char_end": 2**63}, {"paragraph_number": 1.5},
    {"section_title": ["invalid"]}, {"extra": "not authorized"},
])
def test_passport_rejects_rehashed_invalid_locations(projects, mutation):
    store, source, target = projects
    _, _, bundle = _located_bundle(store, source)
    bundle["payload"]["evidence"][0]["location"].update(mutation)
    bundle["digest"] = digest(bundle["payload"])
    with pytest.raises(ValueError, match="location|section title"):
        _import(store, target, bundle)
    assert not store.db.conn.in_transaction
    with pytest.raises(ValueError):
        passport(store, target, asset_ids=["located"])


def test_passport_location_collision_is_atomic_and_never_rewrites(projects, tmp_path):
    store, source, _ = projects
    args, location, bundle = _located_bundle(store, source)
    dest = MemoryDB(str(tmp_path / "legacy-location.db"))
    try:
        pid = dest.create_project("destination")["id"]
        target = CognitiveStore(dest)
        legacy = passport(store, source, **args)
        _import(target, pid, legacy)
        _put(store, source, "additional")
        expanded = passport(store, source, asset_ids=["located", "additional"],
                            evidence_ids=args["evidence_ids"], include_locations=True)
        with pytest.raises(ValueError, match="evidence identity conflict"):
            _import(target, pid, expanded)
        assert passport(target, pid, **args) == legacy
        with pytest.raises(ValueError):
            passport(target, pid, asset_ids=["additional"])
        assert dest.conn.execute("SELECT page_number FROM evidence_spans").fetchone()[0] is None
        assert not dest.conn.in_transaction
    finally:
        dest.close()


def test_location_receipt_envelope_version_boundaries(projects):
    import copy
    store, source, _ = projects
    args, _, v4 = _located_bundle(store, source)
    assert v4["payload"]["receipts"] == []
    assert validate_passport(v4)["receipts"] == 0
    v3_payload = dict(passport(store, source, **args)["payload"],
                      schema="cogcontinuum/passport/3", receipts=[])
    with pytest.raises(ValueError, match="receipt selection"):
        validate_passport({"payload": v3_payload, "digest": digest(v3_payload)})
    for invalid in (None, {}, "", [None], [{}] * 129):
        candidate = copy.deepcopy(v4)
        candidate["payload"]["receipts"] = invalid
        candidate["digest"] = digest(candidate["payload"])
        with pytest.raises(ValueError, match="receipt"):
            validate_passport(candidate)
    for field in ("receipt_successors", "imported_receipt_digests"):
        with pytest.raises(ValueError):
            passport(store, source, **args, include_locations=True, **{field: []})
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("field, invalid", [
    ("page_number", 1.5),
    ("section_title", b"synthetic binary title"),
    ("line_start", 15),
])
def test_passport_location_integrity_even_without_disclosure(projects, tmp_path, field, invalid):
    store, source, _ = projects
    args, location, bundle = _located_bundle(store, source)
    legacy = passport(store, source, **args)
    span_id = args["evidence_ids"][0]
    assert "location" not in legacy["payload"]["evidence"][0]
    history_only = passport(store, source, asset_ids=["located"])
    with store.db.conn:
        store.db.conn.execute(f"UPDATE evidence_spans SET {field}=? WHERE id=?",
                              (invalid, span_id))
    for include in (False, True):
        with pytest.raises(ValueError, match="location|section title"):
            passport(store, source, **args, include_locations=include)
        assert not store.db.conn.in_transaction
    assert passport(store, source, asset_ids=["located"]) == history_only
    with store.db.conn:
        store.db.conn.execute(f"UPDATE evidence_spans SET {field}=? WHERE id=?",
                              (location[field], span_id))
    assert passport(store, source, **args) == legacy
    assert passport(store, source, **args, include_locations=True) == bundle

    # An older, valid envelope must not silently accept a damaged local
    # span on idempotent import, nor erase an undisclosed valid location.
    dest = MemoryDB(str(tmp_path / "location-integrity.db"))
    try:
        pid = dest.create_project("destination")["id"]
        target = CognitiveStore(dest)
        _import(target, pid, bundle)
        assert _import(target, pid, legacy)["evidence_inserted"] == 0
        assert passport(target, pid, **args, include_locations=True) == bundle
        _put(store, source, "additional-location-test")
        expanded = passport(store, source, asset_ids=["located", "additional-location-test"],
                            evidence_ids=[span_id])
        with dest.conn:
            dest.conn.execute(f"UPDATE evidence_spans SET {field}=? WHERE id=?",
                              (invalid, span_id))
        with pytest.raises(ValueError, match="location|section title"):
            _import(target, pid, expanded)
        assert not dest.conn.in_transaction
        with pytest.raises(ValueError, match="not found"):
            passport(target, pid, asset_ids=["additional-location-test"])
        assert dest.conn.execute(f"SELECT {field} FROM evidence_spans WHERE id=?",
                                 (span_id,)).fetchone()[0] == invalid
        with dest.conn:
            dest.conn.execute(f"UPDATE evidence_spans SET {field}=? WHERE id=?",
                              (location[field], span_id))
        assert _import(target, pid, expanded)["evidence_inserted"] == 0
        assert passport(target, pid, **args, include_locations=True) == bundle
    finally:
        dest.close()
