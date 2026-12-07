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


def reviewed_fixture(store, p, q, *, foreign=False, kind="method"):
    from memory_server.steelprint import MemorySteelprint
    service = MemorySteelprint(store.db)
    source = service.register_source(q if foreign else p, "synthetic://revision",
                                     content="Synthetic observation")
    span = service.add_evidence(source["id"], "Synthetic observation")
    target = put(store, p, "target", "Original claim", kind=kind)
    ref = "steelprint:" + span["id"]
    challenge = put(store, p, "challenge", "Disputed claim", kind="counterexample",
                    refs=[reference(target), ref])
    evidence = [{"reference": ref, "span_digest": span["content_hash"],
                 "source_digest": source["content_hash"]}]
    return target, challenge, evidence, span


def test_reviewed_revision_roundtrip(projects, tmp_path):
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    result = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Reviewed synthetic observation", reviewed_evidence=evidence)
    current = store.recall(p, "target", 1)
    asset = current["context"][0]
    assert result["revision"] == 2
    assert asset["revision_lineage"]["parent"] == target
    pin = "{reference}@{span_digest}:{source_digest}".format(**evidence[0])
    assert asset["evidence"] == [reference(challenge), pin]
    assert asset["evidence_details"][1]["status"] == "registered_local_span"
    assert current["conflicts"][0]["status"] == "target_revised"
    bundle = passport(store, p, asset_ids=["target", "challenge"],
                      evidence_ids=[span["id"]])
    other = MemoryDB(str(tmp_path / "reviewed-target.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        assert remote.recall(dest, "target", 1) == current
    finally:
        other.close()


@pytest.mark.parametrize("failure", ["stale_target", "stale_challenger", "wrong_digest",
                                    "foreign", "damaged", "constraint", "unlinked",
                                    "changed_source", "no_change"])
def test_reviewed_revision_fails_closed(projects, failure):
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(
        store, p, q, foreign=failure == "foreign",
        kind="constraint" if failure == "constraint" else "method")
    if failure == "stale_target":
        put(store, p, "target", "New claim", rev=1)
    elif failure == "stale_challenger":
        put(store, p, "challenge", "New dispute", kind="counterexample", rev=1)
    elif failure == "wrong_digest":
        target = dict(target, digest="0" * 64)
    elif failure == "unlinked":
        challenge = put(store, p, "challenge", "Unlinked dispute",
                        kind="counterexample", refs=[evidence[0]["reference"]], rev=1)
    elif failure == "damaged":
        with store.db.conn:
            store.db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                                  ("Changed observation", span["id"]))
    elif failure == "changed_source":
        with store.db.conn:
            store.db.conn.execute("UPDATE provenance_sources SET content_hash=? WHERE id=?",
                                  ("0" * 64, span["source_id"]))
    before = passport(store, p, asset_ids=["target", "challenge"])
    with pytest.raises(ValueError):
        store.revise_from_counterexample(
            p, target, challenge,
            statement="Original claim" if failure == "no_change" else "Corrected claim",
            rationale="Synthetic rationale", reviewed_evidence=evidence)
    assert not store.db.conn.in_transaction
    assert passport(store, p, asset_ids=["target", "challenge"]) == before


@pytest.mark.parametrize("changed", ["quote_and_hash", "source_digest"])
def test_reviewed_revision_pin_rejects_consistent_replacement(projects, changed):
    import hashlib
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    result = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Reviewed synthetic observation", reviewed_evidence=evidence)
    pin = "{reference}@{span_digest}:{source_digest}".format(**evidence[0])
    with store.db.conn:
        if changed == "quote_and_hash":
            quote = "Replacement synthetic observation"
            store.db.conn.execute(
                "UPDATE evidence_spans SET quoted_text=?, content_hash=? WHERE id=?",
                (quote, hashlib.sha256(quote.encode()).hexdigest(), span["id"]))
        else:
            store.db.conn.execute(
                "UPDATE provenance_sources SET content_hash=? WHERE id=?",
                ("0" * 64, span["source_id"]))
    asset = store.recall(p, "target", 1)["context"][0]
    assert asset["digest"] == result["digest"]
    assert asset["evidence_details"][1] == {
        "reference": pin, "status": "integrity_mismatch"}
    # Legacy unpinned references still resolve the current registered span.
    assert store.recall(p, "challenge", 1)["context"][0]["evidence_details"][1]["status"] == "registered_local_span"
    with pytest.raises(ValueError, match="does not match reviewed revision"):
        passport(store, p, asset_ids=["target"], evidence_ids=[span["id"]])
    # History remains exportable without exporting the changed evidence.
    bundle = passport(store, p, asset_ids=["target"])
    assert bundle["payload"]["assets"][-1]["payload"]["evidence"][1] == pin


def test_pinned_passport_rejects_rehashed_substitution(projects):
    import hashlib
    from memory_server.cognitive_continuity import digest
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Reviewed synthetic observation", reviewed_evidence=evidence)
    bundle = passport(store, p, asset_ids=["target"], evidence_ids=[span["id"]])
    item = bundle["payload"]["evidence"][0]
    item["quoted_text"] = "Replacement synthetic observation"
    item["span_digest"] = hashlib.sha256(item["quoted_text"].encode()).hexdigest()
    bundle["digest"] = digest(bundle["payload"])
    with pytest.raises(ValueError, match="does not match reviewed revision"):
        import_passport(store, q, bundle, expected_digest=bundle["digest"])
    assert store.recall(q, "target")["context"] == []


def test_pinned_evidence_replay(projects):
    from memory_server.cognitive_replay import ReplayCase, evaluate_replay
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    result = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Reviewed synthetic observation", reviewed_evidence=evidence)
    identity = lambda a: (a["asset_id"], a["revision"], a["digest"])
    pin = "{reference}@{span_digest}:{source_digest}".format(**evidence[0])
    case = ReplayCase(
        case_id="pinned-evidence", task="target", constraints=(),
        relevant=(identity(result),), candidate_limit=1,
        conflicts=(("target_revised", reference(target), identity(challenge),
                    identity(target), identity(result)),),
        evidence=((identity(result), reference(challenge), "unresolved", None, None, None),
                  (identity(result), pin, "registered_local_span", span["id"],
                   evidence[0]["span_digest"], evidence[0]["source_digest"])))
    report = evaluate_replay(store, p, [case])
    assert report["passed"] == 1


@pytest.mark.parametrize("replacement", [None, "quote", "source"])
def test_incremental_passport_respects_destination_review(projects, tmp_path, replacement):
    from hashlib import sha256
    from memory_server.cognitive_continuity import digest
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Reviewed synthetic observation", reviewed_evidence=evidence)
    # Put the pin in a superseded revision to exercise the entire history,
    # not just the latest revision or histories in the incoming bundle.
    put(store, p, "target", "Later claim", rev=2)
    history = passport(store, p, asset_ids=["target"])
    later = passport(store, p, asset_ids=["challenge"], evidence_ids=[span["id"]])
    item = later["payload"]["evidence"][0]
    if replacement == "quote":
        item["quoted_text"] = "Different synthetic observation"
        item["span_digest"] = sha256(item["quoted_text"].encode()).hexdigest()
    elif replacement == "source":
        item["source_digest"] = "0" * 64
    later["digest"] = digest(later["payload"])
    other = MemoryDB(str(tmp_path / "incremental-target.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, history, expected_digest=history["digest"])
        if replacement is None:
            result = import_passport(remote, dest, later, expected_digest=later["digest"])
            assert result["evidence_inserted"] == 1
            assert remote.recall(dest, "challenge", 1)["context"][0]["evidence_details"][1]["status"] == "registered_local_span"
            again = import_passport(remote, dest, later, expected_digest=later["digest"])
            assert again["evidence_inserted"] == 0
        else:
            with pytest.raises(ValueError, match="destination reviewed revision"):
                import_passport(remote, dest, later, expected_digest=later["digest"])
            assert not other.conn.in_transaction
            assert remote.recall(dest, "challenge", 1)["context"] == []
            assert other.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 0
            assert other.conn.execute("SELECT COUNT(*) FROM provenance_sources").fetchone()[0] == 0
        assert passport(remote, dest, asset_ids=["target"]) == history
    finally:
        other.close()


def test_exact_revision_recall_preserves_historical_dependencies(projects):
    store, p, q = projects
    old = put(store, p, "target", "Original synthetic claim")
    challenge = put(store, p, "challenge", "Synthetic challenge", kind="counterexample",
                    refs=[reference(old), "cognitive:missing@1:" + "0" * 64])
    new = put(store, p, "target", "Corrected synthetic claim", rev=1)
    put(store, p, "challenge", "Newer synthetic challenge", kind="counterexample",
        refs=[reference(new)], rev=1)
    result = store.recall_revision(p, reference(challenge))
    assert result["asset"]["statement"] == "Synthetic challenge"
    assert result["asset"]["revision"] == 1
    assert result["current"]["revision"] == 2
    assert result["dependencies"] == [
        {"reference": reference(old), "status": "superseded",
         "target": old, "current_target": new},
        {"reference": "cognitive:missing@1:" + "0" * 64, "status": "unresolved"},
    ]
    assert store.recall_revision(p, reference(old))["asset"]["statement"] == "Original synthetic claim"
    assert store.recall_revision(p, reference(new))["asset"]["revision_lineage"]["parent"] == old
    assert store.recall_revision(q, reference(old)) is None
    assert store.recall_revision(p, reference(old)[:-64] + "0" * 64) is None
    assert store.recall_revision(p, "target") is None
    # Explicitly transferred history restores dependencies without latest substitution.
    for key in ("challenge", "target"):
        bundle = passport(store, p, asset_ids=[key])
        import_passport(store, q, bundle, expected_digest=bundle["digest"])
        if key == "challenge":
            assert all(d["status"] == "unresolved" for d in
                       store.recall_revision(q, reference(challenge))["dependencies"])
    assert store.recall_revision(q, reference(challenge)) == result


def test_exact_revision_recall_fails_closed_on_corruption(projects):
    store, p, q = projects
    old = put(store, p, "target", "Synthetic claim")
    put(store, p, "target", "Synthetic revision", rev=1)
    with store.db.conn:
        store.db.conn.execute("UPDATE cognitive_revisions SET digest=? WHERE project_id=? AND revision=2",
                              ("0" * 64, p))
    with pytest.raises(CognitiveIntegrityError):
        store.recall_revision(p, reference(old))
    assert not store.db.conn.in_transaction
    assert store.recall_revision(q, reference(old)) is None


def test_exact_revision_recall_does_not_take_host_transaction(projects):
    store, p, _ = projects
    old = put(store, p, "target", "Synthetic claim")
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            store.recall_revision(p, reference(old))
        assert conn.in_transaction
    finally:
        conn.rollback()
    assert store.recall_revision(p, reference(old))["current"] == old

def test_dependency_network_preserves_diamond_and_historical_impact(projects):
    store, p, _ = projects
    base = put(store, p, "base", "Synthetic foundation")
    a = put(store, p, "a", "Synthetic branch A", refs=[reference(base)])
    b = put(store, p, "b", "Synthetic branch B", refs=[reference(base)])
    root = put(store, p, "root", "Synthetic combined claim",
               refs=[reference(b), reference(a), reference(a)])
    latest = put(store, p, "base", "Synthetic replacement", rev=1)
    newer_a = put(store, p, "a", "New branch A", refs=[reference(latest)], rev=1)
    result = store.dependency_network(p, reference(root))
    assert result["nodes"] == [
        {"identity": root, "current": root, "depth": 0},
        {"identity": a, "current": newer_a, "depth": 1},
        {"identity": b, "current": b, "depth": 1},
        {"identity": base, "current": latest, "depth": 2},
    ]
    assert result["edges"] == [
        {"source": root, "target": a}, {"source": root, "target": b},
        {"source": a, "target": base}, {"source": b, "target": base},
    ]
    assert result["unresolved"] == []
    assert result["truncated"] is False
    reverse = store.dependency_network(p, reference(base), direction="dependents")
    assert [node["identity"] for node in reverse["nodes"]] == [base, a, b, root]
    assert reverse["edges"] == [
        {"source": a, "target": base}, {"source": b, "target": base},
        {"source": root, "target": a}, {"source": root, "target": b},
    ]
    assert not reverse["truncated"]
    assert [node["identity"] for node in store.dependency_network(
        p, reference(latest), direction="dependents")["nodes"]] == [latest, newer_a]


def test_dependency_network_privacy_and_incremental_passport(projects):
    store, p, q = projects
    foreign = put(store, q, "foreign", "Synthetic private project text")
    base = put(store, p, "base", "Synthetic dependency body")
    root = put(store, p, "root", "Synthetic root",
               refs=[reference(base), reference(foreign), "cognitive:malformed",
                     "cognitive:malformed", "synthetic-unrelated-reference"])
    expected = store.dependency_network(p, reference(root))
    assert expected["unresolved"] == [{"source": root, "count": 2}]
    assert expected["nodes"][-1]["identity"] == base
    assert store.dependency_network(p, reference(foreign)) is None
    assert store.dependency_network(p, reference(root)[:-64] + "0" * 64) is None
    assert "Synthetic" not in str(expected)
    assert "malformed" not in str(expected)
    # Separate destination with no foreign asset: unresolved links cannot
    # grant access and later authorized imports restore only exact links.
    dest = store.db.create_project("synthetic-destination")["id"]
    bundle = passport(store, p, asset_ids=["root"])
    import_passport(store, dest, bundle, expected_digest=bundle["digest"])
    partial = store.dependency_network(dest, reference(root))
    assert partial["edges"] == []
    assert partial["unresolved"] == [{"source": root, "count": 3}]
    bundle = passport(store, p, asset_ids=["base"])
    import_passport(store, dest, bundle, expected_digest=bundle["digest"])
    assert store.dependency_network(dest, reference(root)) == expected


@pytest.mark.parametrize("limits", [
    {"max_depth": 0}, {"max_depth": 1}, {"max_nodes": 1},
    {"max_nodes": 2}, {"max_edges": 1},
])
def test_dependency_network_marks_output_truncation(projects, limits):
    store, p, _ = projects
    base = put(store, p, "base", "Synthetic base")
    middle = put(store, p, "middle", "Synthetic middle", refs=[reference(base)])
    root = put(store, p, "root", "Synthetic root", refs=[reference(middle)])
    for direction, start in (("dependencies", root), ("dependents", base)):
        result = store.dependency_network(p, reference(start), direction=direction, **limits)
        assert result["truncated"] is True
        assert len(result["nodes"]) <= limits.get("max_nodes", 100)
        assert len(result["edges"]) <= limits.get("max_edges", 300)
        for node in result["nodes"]:
            assert node["depth"] <= limits.get("max_depth", 4)
        for edge in result["edges"]:
            assert all(edge[end] in [node["identity"] for node in result["nodes"]]
                       for end in ("source", "target"))
    assert not store.dependency_network(
        p, reference(root), max_depth=2, max_nodes=3, max_edges=2)["truncated"]


def test_dependency_network_rejects_invalid_bounds_and_protects_transactions(projects):
    store, p, q = projects
    root = put(store, p, "root", "Synthetic root")
    for limits in ({"max_depth": True}, {"max_nodes": 0},
                   {"max_edges": 1025}, {"direction": "unknown"}):
        with pytest.raises(ValueError):
            store.dependency_network(p, reference(root), **limits)
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            store.dependency_network(p, reference(root))
        assert conn.in_transaction
    finally:
        conn.rollback()
    with conn:
        conn.execute("UPDATE cognitive_revisions SET digest=? WHERE project_id=?",
                     ("0" * 64, p))
    with pytest.raises(CognitiveIntegrityError):
        store.dependency_network(p, reference(root))
    assert not conn.in_transaction
    assert store.dependency_network(q, reference(root)) is None


@pytest.mark.parametrize("replacement", [None, "quote", "source", "damaged"])
def test_incremental_passport_evidence_first_respects_review(projects, tmp_path, replacement):
    from hashlib import sha256
    from memory_server.cognitive_continuity import digest
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    reviewed = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Reviewed synthetic observation", reviewed_evidence=evidence)
    put(store, p, "target", "Later claim", rev=2)
    history = passport(store, p, asset_ids=["target"])
    first = passport(store, p, asset_ids=["challenge"], evidence_ids=[span["id"]])
    item = first["payload"]["evidence"][0]
    if replacement == "quote":
        item["quoted_text"] = "Different synthetic observation"
        item["span_digest"] = sha256(item["quoted_text"].encode()).hexdigest()
    elif replacement == "source":
        item["source_digest"] = "0" * 64
    first["digest"] = digest(first["payload"])
    other = MemoryDB(str(tmp_path / "evidence-first.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, first, expected_digest=first["digest"])
        if replacement == "damaged":
            with other.conn:
                other.conn.execute(
                    "UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                    ("Damaged synthetic observation", span["id"]))
        before = tuple(tuple(r) for r in other.conn.execute(
            "SELECT * FROM evidence_spans ORDER BY id"))
        if replacement is None:
            result = import_passport(remote, dest, history, expected_digest=history["digest"])
            assert result["inserted"] == 3
            assert remote.recall_revision(dest, reference(reviewed))[
                "asset"]["evidence_details"][1]["status"] == "registered_local_span"
            assert import_passport(remote, dest, history,
                                   expected_digest=history["digest"])["unchanged"] == 3
        else:
            with pytest.raises(ValueError, match="conflicts with destination evidence"):
                import_passport(remote, dest, history, expected_digest=history["digest"])
            assert remote.recall_revision(dest, reference(target)) is None
            assert remote.recall_revision(dest, reference(reviewed)) is None
            assert remote.recall(dest, "target", 1)["context"] == []
            assert not other.conn.in_transaction
        assert before == tuple(tuple(r) for r in other.conn.execute(
            "SELECT * FROM evidence_spans ORDER BY id"))
        assert passport(remote, dest, asset_ids=["challenge"])["payload"]["assets"] == first["payload"]["assets"]
    finally:
        other.close()


def test_passport_history_only_does_not_resolve_foreign_pinned_evidence(projects):
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    reviewed = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Reviewed synthetic observation", reviewed_evidence=evidence)
    history = passport(store, p, asset_ids=["target"])
    assert import_passport(store, q, history,
                           expected_digest=history["digest"])["inserted"] == 2
    detail = store.recall_revision(q, reference(reviewed))["asset"]["evidence_details"][1]
    assert detail["status"] == "unresolved"
    assert set(detail) == {"reference", "status"}


@pytest.mark.parametrize("damage", ["quote", "source"])
def test_dependency_review_exact_historical_pins_and_challenges(projects, damage):
    from hashlib import sha256
    store, p, q = projects
    target, challenge, evidence, span = reviewed_fixture(store, p, q)
    pin = "{reference}@{span_digest}:{source_digest}".format(**evidence[0])
    base = put(store, p, "base", "Synthetic private premise", refs=[pin, pin])
    clean = store.dependency_network(p, reference(base), include_review=True)
    baseline = store.dependency_network(p, reference(base))
    assert {k: v for k, v in clean.items() if k != "review"} == baseline
    assert clean["review"]["status"] == "no_structural_alert"
    assert clean["review"]["semantic_validity"] == "not_assessed"
    assert clean["review"]["nodes"][0]["pinned_evidence"] == {
        "registered_local_span": 1, "unresolved": 0, "integrity_mismatch": 0}
    root = put(store, p, "root", "Synthetic consumer", refs=[reference(base)])
    assert store.dependency_network(p, reference(root), include_review=True)["review"]["status"] == "no_structural_alert"
    truncated = store.dependency_network(p, reference(root), include_review=True, max_depth=0)["review"]
    assert truncated["graph_truncated"] and truncated["nodes"][0]["reasons"] == []
    assert truncated["status"] == "review_required"
    latest = put(store, p, "base", "Synthetic newer premise", refs=[pin], rev=1)
    put(store, p, "old-challenge", "Synthetic old dispute", kind="counterexample",
        refs=[reference(base), reference(base)])
    put(store, p, "new-challenge", "Synthetic newer dispute", kind="counterexample",
        refs=[reference(latest)])
    put(store, q, "foreign-challenge", "Synthetic foreign dispute", kind="counterexample",
        refs=[reference(base)])
    with store.db.conn:
        if damage == "quote":
            quote = "Synthetic replaced quotation"
            store.db.conn.execute(
                "UPDATE evidence_spans SET quoted_text=?,content_hash=? WHERE id=?",
                (quote, sha256(quote.encode()).hexdigest(), span["id"]))
        else:
            store.db.conn.execute(
                "UPDATE provenance_sources SET content_hash=? WHERE id=(SELECT source_id FROM evidence_spans WHERE id=?)",
                ("0" * 64, span["id"]))
    result = store.dependency_network(p, reference(root), include_review=True)
    review = result["review"]
    assert review["status"] == "review_required"
    assert not review["graph_truncated"]
    assert review["nodes"][0]["identity"] == root
    assert review["nodes"][0]["reasons"] == []
    premise = review["nodes"][1]
    assert premise["identity"] == base
    assert premise["challenge_count"] == 1
    assert premise["pinned_evidence"]["integrity_mismatch"] == 1
    assert premise["reasons"] == ["superseded", "declared_challenge", "evidence_integrity_mismatch"]
    assert "Synthetic" not in str(result)
    assert span["id"] not in str(review)
    assert "foreign-challenge" not in str(result)


def test_dependency_review_missing_evidence_and_truncation_after_passport(projects, tmp_path):
    store, p, q = projects
    _, _, evidence, span = reviewed_fixture(store, p, q)
    pin = "{reference}@{span_digest}:{source_digest}".format(**evidence[0])
    base = put(store, p, "base", "Synthetic hidden premise", refs=[pin, "synthetic-opaque"])
    root = put(store, p, "root", "Synthetic root", refs=[reference(base), "cognitive:malformed"])
    bundle = passport(store, p, asset_ids=["base", "root"])
    import_passport(store, q, bundle, expected_digest=bundle["digest"])
    result = store.dependency_network(q, reference(root), include_review=True)
    review = result["review"]
    assert review["status"] == "review_required"
    assert review["nodes"][0]["unresolved_dependencies"] == 1
    assert review["nodes"][0]["reasons"] == ["unresolved_dependency"]
    assert review["nodes"][1]["pinned_evidence"]["unresolved"] == 1
    assert review["nodes"][1]["other_evidence"]["unresolved"] == 1
    assert review["nodes"][1]["reasons"] == ["unresolved_pinned_evidence", "unresolved_other_evidence"]
    assert span["id"] not in str(result)
    assert "malformed" not in str(result)
    assert "synthetic-opaque" not in str(result)
    short = store.dependency_network(q, reference(root), max_depth=0, include_review=True)
    assert short["review"]["graph_truncated"]
    assert short["review"]["status"] == "review_required"
    assert len(short["review"]["nodes"]) == 1
    evidence_bundle = passport(store, p, asset_ids=["base"], evidence_ids=[span["id"]])
    other = MemoryDB(str(tmp_path / "review-destination.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        assert remote.dependency_network(dest, reference(root), include_review=True) == result
        import_passport(remote, dest, evidence_bundle, expected_digest=evidence_bundle["digest"])
        recovered = remote.dependency_network(dest, reference(root), include_review=True)["review"]
        assert recovered["nodes"][1]["pinned_evidence"]["registered_local_span"] == 1
        assert recovered["nodes"][1]["reasons"] == ["unresolved_other_evidence"]
        assert recovered["nodes"][0]["reasons"] == ["unresolved_dependency"]
    finally:
        other.close()


def test_dependency_review_is_opt_in_and_preserves_host_transaction(projects):
    store, p, q = projects
    root = put(store, p, "root", "Synthetic root")
    assert "review" not in store.dependency_network(p, reference(root))
    assert store.dependency_network(q, reference(root), include_review=True) is None
    with pytest.raises(ValueError, match="boolean"):
        store.dependency_network(p, reference(root), include_review=1)
    with pytest.raises(ValueError, match="forward"):
        store.dependency_network(p, reference(root), direction="dependents", include_review=True)
    conn = store.db.conn
    conn.execute("BEGIN")
    try:
        with pytest.raises(ValueError, match="own transaction"):
            store.dependency_network(p, reference(root), include_review=True)
        assert conn.in_transaction
    finally:
        conn.rollback()


@pytest.mark.parametrize("table, column, changed", [
    ("provenance_sources", "uri", "synthetic://replacement"),
    ("provenance_sources", "version", "synthetic-new-version"),
    ("evidence_spans", "locator", "synthetic-new-locator"),
    ("evidence_spans", "page_number", 8),
    ("evidence_spans", "section_title", "Synthetic new section"),
])
def test_full_provenance_review_rejects_stale_approval(projects, table, column, changed):
    store, p, q = projects
    target, challenge, legacy, span = reviewed_fixture(store, p, q)
    refs = reference(target), reference(challenge)
    assert store.prepare_counterexample_review(p, *refs)["eligible_evidence"] == legacy
    approved = store.prepare_counterexample_review(
        p, *refs, bind_evidence_identity=True)["eligible_evidence"]
    assert len(approved) == 1
    assert set(approved[0]) == set(legacy[0]) | {"identity_digest"}
    assert len(approved[0]["identity_digest"]) == 64
    joint = store.prepare_joint_review(p, [refs], bind_evidence_identity=True)
    assert joint["reviews"][0]["eligible_evidence"] == approved
    before = passport(store, p, asset_ids=["target", "challenge"])
    key = span["source_id"] if table == "provenance_sources" else span["id"]
    with store.db.conn:
        original = store.db.conn.execute(
            f"SELECT {column} FROM {table} WHERE id=?", (key,)).fetchone()[0]
        assert original != changed
        store.db.conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (changed, key))
    refreshed = store.prepare_counterexample_review(
        p, *refs, bind_evidence_identity=True)["eligible_evidence"]
    assert refreshed[0]["identity_digest"] != approved[0]["identity_digest"]
    assert {k: refreshed[0][k] for k in legacy[0]} == legacy[0]
    with pytest.raises(ValueError, match="Reviewed evidence changed or unavailable"):
        store.revise_from_counterexample(
            p, target, challenge, statement="Corrected claim",
            rationale="Synthetic review", reviewed_evidence=approved)
    assert not store.db.conn.in_transaction
    assert passport(store, p, asset_ids=["target", "challenge"]) == before
    with store.db.conn:
        store.db.conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (original, key))
    successor = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    receipt = store.recall_revision_receipt(p, reference(successor))
    assert receipt["receipt"]["schema"] == "cogcontinuum/revision-receipt/2"
    assert receipt["receipt"]["reviews"][0]["challenges"][0]["reviewed_evidence"] == approved
    def current():
        result = store.recall_revision_receipt(
            p, reference(successor), verify_current_evidence=True)
        assert result["receipt"] == receipt["receipt"]
        assert result["digest"] == receipt["digest"]
        assert approved[0]["identity_digest"] not in str(result["current_evidence"])
        return result["current_evidence"]

    assert current()["status"] == "verified_full_provenance"
    assert current()["counts"]["verified_full_provenance"] == 1
    from memory_server.context_compiler import compile_context
    ref = reference(successor)
    def compile_selected(**kwargs):
        return compile_context(store, p, "target", candidate_limit=1, **kwargs)

    exact = store.recall_revision(p, ref)
    normal = store.recall(p, "target", 1)
    compiled = compile_selected()
    assert normal["context"][0]["asset_id"] == "target"
    assert store.recall_revision(p, ref, verify_local_reviews=True) == exact
    assert store.recall(p, "target", 1, verify_local_reviews=True) == normal
    assert compile_selected(verify_local_reviews=True) == compiled
    with store.db.conn:
        store.db.conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (changed, key))
    assert current()["status"] == "integrity_mismatch"
    assert current()["counts"]["integrity_mismatch"] == 1
    assert store.recall_revision(p, ref) is not None
    assert compile_selected()["serialized_context"]
    for check in (
            lambda: store.recall_revision(p, ref, verify_local_reviews=True),
            lambda: store.recall(p, "target", 1, verify_local_reviews=True),
            lambda: compile_selected(verify_local_reviews=True)):
        with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
            check()
        assert not store.db.conn.in_transaction
    assert store.recall_revision_receipt(p, reference(successor)) == receipt
    with store.db.conn:
        store.db.conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (original, key))
    assert current()["status"] == "verified_full_provenance"
    assert compile_selected(verify_local_reviews=True) == compiled


def test_full_provenance_review_receipt_authorized_roundtrip(projects, tmp_path):
    from memory_server.cognitive_continuity import recall_imported_receipt
    store, p, q = projects
    target, challenge, legacy, span = reviewed_fixture(store, p, q)
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenge),
        bind_evidence_identity=True)["eligible_evidence"]
    successor = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    receipt = store.recall_revision_receipt(p, reference(successor))
    history = passport(store, p, asset_ids=["target", "challenge"])
    assert approved[0]["identity_digest"] not in str(history)
    bundle = passport(store, p, asset_ids=["target", "challenge"],
                      receipt_successors=[reference(successor)])
    other = MemoryDB(str(tmp_path / "bound-review-destination.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        archived = recall_imported_receipt(remote, dest, receipt["digest"])
        assert archived["receipt"] == receipt["receipt"]
        assert archived["scope"] == "imported_history_not_local_review"
        assert remote.recall_revision_receipt(dest, reference(successor)) is None
        again = passport(remote, dest, asset_ids=["target", "challenge"],
                         imported_receipt_digests=[receipt["digest"]])
        assert again["payload"]["receipts"] == bundle["payload"]["receipts"]
    finally:
        other.close()


def test_full_provenance_review_mixed_contract_rejects_joint_write(projects):
    from memory_server.steelprint import MemorySteelprint
    store, p, q = projects
    target, challenge, legacy, span = reviewed_fixture(store, p, q)
    service = MemorySteelprint(store.db)
    second = service.add_evidence(span["source_id"], "Second synthetic observation")
    challenger = put(store, p, "challenge", "Two observations",
                     kind="counterexample", rev=1,
                     refs=[reference(target), legacy[0]["reference"],
                           "steelprint:" + second["id"]])
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenger),
        bind_evidence_identity=True)["eligible_evidence"]
    assert len(approved) == 2
    approved[1].pop("identity_digest")
    before = passport(store, p, asset_ids=["target", "challenge"])
    with pytest.raises(ValueError, match="Mixed reviewed evidence identity contracts"):
        store.revise_from_counterexample(
            p, target, challenger, statement="Corrected claim",
            rationale="Synthetic review", reviewed_evidence=approved)
    assert passport(store, p, asset_ids=["target", "challenge"]) == before


def test_current_receipt_evidence_distinguishes_legacy_and_project_scope(projects):
    store, p, q = projects
    target, challenge, legacy, span = reviewed_fixture(store, p, q)
    successor = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=legacy)
    ref = reference(successor)
    result = store.recall_revision_receipt(p, ref, verify_current_evidence=True)
    assert result["current_evidence"]["status"] == "legacy_digests_only"
    assert result["current_evidence"]["counts"]["verified_legacy_digests"] == 1
    with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
        store.recall_revision(p, ref, verify_local_reviews=True)
    assert store.recall_revision(q, ref, verify_local_reviews=True) is None
    assert store.recall_revision(p, reference(target), verify_local_reviews=True)
    assert store.recall_revision_receipt(q, ref, verify_current_evidence=True) is None
    assert "current_evidence" not in store.recall_revision_receipt(p, ref)
    with pytest.raises(ValueError, match="must be boolean"):
        store.recall_revision_receipt(p, ref, verify_current_evidence=1)
    with store.db.conn:
        store.db.conn.execute("UPDATE provenance_sources SET project_id=? WHERE id=?",
                              (q, span["source_id"]))
    result = store.recall_revision_receipt(p, ref, verify_current_evidence=True)
    assert result["current_evidence"]["status"] == "unresolved"
    assert result["current_evidence"]["counts"]["unresolved"] == 1


def test_strict_recall_rechecks_entire_joint_receipt(projects):
    from memory_server.steelprint import MemorySteelprint
    store, p, q = projects
    target, challenge, _, _ = reviewed_fixture(store, p, q)
    service = MemorySteelprint(store.db)
    source = service.register_source(p, "synthetic://joint-second",
                                     content="Synthetic second observation")
    span = service.add_evidence(source["id"], "Synthetic second observation")
    other = put(store, p, "second", "Another claim")
    counter = put(store, p, "second-counter", "Another dispute",
                  kind="counterexample",
                  refs=[reference(other), "steelprint:" + span["id"]])
    reviews = []
    for old, challenger in ((target, challenge), (other, counter)):
        approved = store.prepare_counterexample_review(
            p, reference(old), reference(challenger),
            bind_evidence_identity=True)["eligible_evidence"]
        reviews.append(dict(target=old, challenger=challenger,
                            statement="Corrected " + old["asset_id"],
                            rationale="Synthetic joint review", reviewed_evidence=approved))
    successors = store.revise_joint_counterexamples(p, reviews)
    refs = [reference(asset) for asset in successors]
    historical = store.recall_revision_receipt(p, refs[0])
    assert store.recall_revision_receipt(p, refs[1]) == historical
    for ref in refs:
        report = store.recall_revision_receipt(p, ref, verify_current_evidence=True)
        assert report["current_evidence"]["counts"]["verified_full_provenance"] == 2
        assert store.recall_revision(p, ref, verify_local_reviews=True)
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (8, span["id"]))
    for ref in refs:
        report = store.recall_revision_receipt(p, ref, verify_current_evidence=True)
        assert report["current_evidence"]["counts"]["integrity_mismatch"] == 1
        assert report["current_evidence"]["counts"]["verified_full_provenance"] == 1
        with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
            store.recall_revision(p, ref, verify_local_reviews=True)
        assert store.recall_revision_receipt(p, ref) == historical


def test_strict_review_traverses_exact_hidden_dependencies(projects):
    from memory_server.context_compiler import compile_context
    store, p, q = projects
    target, challenge, _, span = reviewed_fixture(store, p, q)
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenge),
        bind_evidence_identity=True)["eligible_evidence"]
    reviewed = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    middle = put(store, p, "middle", "Intermediate premise", refs=[reference(reviewed)])
    second = put(store, p, "second-middle", "Another intermediate premise",
                 refs=[reference(reviewed)])
    root = put(store, p, "root", "Derived conclusion",
               refs=[reference(middle), reference(second), reference(middle)])
    independent = put(store, p, "independent", "Independent conclusion")
    # A newer unreviewed revision must not substitute for the exact premise.
    latest = put(store, p, "target", "Later independent claim", rev=2)
    ref = reference(root)
    def compile_root(strict):
        return compile_context(store, p, "root", candidate_limit=1,
                               verify_local_reviews=strict)
    before = compile_root(False)
    assert store.recall_revision(p, ref, verify_local_reviews=True)
    assert compile_root(True) == before
    with store.db.conn:
        original = store.db.conn.execute(
            "SELECT page_number FROM evidence_spans WHERE id=?", (span["id"],)).fetchone()[0]
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (8, span["id"]))
    assert store.recall_revision(p, reference(latest), verify_local_reviews=True)
    assert store.recall_revision(p, reference(independent), verify_local_reviews=True)
    assert compile_root(False) == before
    for check in (
            lambda: store.recall_revision(p, ref, verify_local_reviews=True),
            lambda: store.recall(p, "root", 1, verify_local_reviews=True),
            lambda: store.recall(p, "root", 1, include_dependencies=True,
                                 network_depth=0, verify_local_reviews=True),
            lambda: compile_root(True)):
        with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
            check()
        assert not store.db.conn.in_transaction
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (original, span["id"]))
    assert compile_root(True) == before


@pytest.mark.parametrize("link", ["foreign", "missing", "wrong_digest", "malformed"])
def test_strict_review_rejects_unresolved_transitive_links(projects, link):
    store, p, q = projects
    foreign = put(store, q, "foreign", "Foreign premise")
    local = put(store, p, "local", "Local premise")
    refs = {"foreign": reference(foreign),
            "missing": "cognitive:missing@1:" + "0" * 64,
            "wrong_digest": reference(local)[:-64] + "0" * 64,
            "malformed": "cognitive:malformed"}
    middle = put(store, p, "middle", "Intermediate", refs=[refs[link]])
    root = put(store, p, "root", "Conclusion", refs=[reference(middle)])
    assert store.recall_revision(p, reference(root))
    with pytest.raises(CognitiveIntegrityError, match="Local review dependency cannot be resolved"):
        store.recall_revision(p, reference(root), verify_local_reviews=True)
    assert not store.db.conn.in_transaction
    assert store.recall_revision(q, reference(foreign), verify_local_reviews=True)


def test_ground_predicates_preserve_argument_identity_across_replay_and_transfer(projects, tmp_path):
    import json
    from memory_server.cognitive_replay import FormalReplayCase, evaluate_formal_replay
    from memory_server.context_compiler import compile_context
    from memory_server.steelprint import MemorySteelprint

    store, p, _ = projects
    service = MemorySteelprint(store.db)
    source = service.register_source(p, "synthetic://ground", content="Synthetic premises")
    span = service.add_evidence(source["id"], "Synthetic premises")
    ref = "steelprint:" + span["id"]
    bindings = [{"reference": ref, "span_digest": span["content_hash"],
                 "source_digest": source["content_hash"]}]
    definitions = [
        ("ground-a", [], "observed(alpha,beta)"),
        ("ground-b", ["observed(alpha,beta)"], "supports(alpha,beta)"),
        ("ground-c", [], "!supports(alpha,beta)"),
        ("ground-d", [], "supports(beta,alpha)"),
        ("ground-e", ["observed(beta,alpha)"], "unreachable(alpha)"),
        ("ground-f", [], "supports(alpha,gamma)"),
    ]
    assets = {}
    for key, premises, conclusion in definitions:
        statement = "logic:" + json.dumps({"if": premises, "then": conclusion},
                                          sort_keys=True, separators=(",", ":"))
        assets[key] = put(store, p, key, statement, refs=[ref])
    identities = {key: {field: asset[field] for field in ("asset_id", "revision", "digest")}
                  for key, asset in assets.items()}
    refs = tuple(reference(asset) for asset in assets.values())
    # Independent oracle: only the ordered alpha,beta pair conflicts.
    proofs = {
        "!supports(alpha,beta)": [identities["ground-c"]],
        "observed(alpha,beta)": [identities["ground-a"]],
        "supports(alpha,beta)": [identities["ground-a"], identities["ground-b"]],
        "supports(alpha,gamma)": [identities["ground-f"]],
        "supports(beta,alpha)": [identities["ground-d"]],
    }
    expected = {
        "status": "formal_conflict", "reason": None, "semantic_validity": "not_assessed",
        "selected": list(identities.values()),
        "conflicts": [{"symbol": "supports(alpha,beta)",
                       "positive_witness": proofs["supports(alpha,beta)"],
                       "negative_witness": proofs["!supports(alpha,beta)"]}],
        "derived_literals": sorted(proofs),
        "derivation_witnesses": [{"literal": literal, "witness": proofs[literal]}
                                 for literal in sorted(proofs)],
        "premise_evidence": [{"identity": identity, "eligible_evidence": bindings}
                             for identity in identities.values()],
    }
    case = FormalReplayCase("grounded-predicates", refs, expected)
    assert evaluate_formal_replay(store, p, [case])["passed"] == 1
    def compiled(current_store, project):
        result = compile_context(current_store, project, "ground", formal_refs=refs)
        return json.loads(result["serialized_context"])["formal_assessment"]
    assert compiled(store, p) == expected
    bundle = passport(store, p, asset_ids=list(assets), evidence_ids=[span["id"]])
    other = MemoryDB(str(tmp_path / "ground-import.db"))
    try:
        destination = other.create_project("synthetic-ground-destination")["id"]
        target = CognitiveStore(other)
        import_passport(target, destination, bundle, expected_digest=bundle["digest"])
        assert evaluate_formal_replay(target, destination, [case])["passed"] == 1
        assert compiled(target, destination) == expected
    finally:
        other.close()


@pytest.mark.parametrize("literal", [
    "supports()", "supports(alpha, beta)", "supports(?x,beta)",
    "supports(alpha,*)", "supports(alpha,nested(beta))",
    "supports(a,b,c,d)", "supports(a,)", "!!supports(a,b)",
])
def test_ground_predicates_reject_ambiguous_or_unsupported_terms(projects, literal):
    import json
    from memory_server.steelprint import MemorySteelprint
    store, p, _ = projects
    service = MemorySteelprint(store.db)
    source = service.register_source(p, "synthetic://invalid-ground", content="Synthetic")
    span = service.add_evidence(source["id"], "Synthetic")
    statement = "logic:" + json.dumps({"if": [], "then": literal},
                                      sort_keys=True, separators=(",", ":"))
    asset = put(store, p, "ground-invalid", statement, refs=["steelprint:" + span["id"]])
    report = store.assess_joint_logic(p, context_refs=(reference(asset),))
    assert report["status"] == "not_assessed"
    assert report["reason"] == "unsupported_statement"
    assert not report["conflicts"]

def test_strict_ground_inference_and_replay_reject_stale_transitive_review(projects):
    from memory_server.cognitive_replay import FormalReplayCase, evaluate_formal_replay
    from memory_server.context_compiler import compile_context
    store, p, q = projects
    target, challenge, _, span = reviewed_fixture(store, p, q)
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenge),
        bind_evidence_identity=True)["eligible_evidence"]
    reviewed = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    middle = put(store, p, "ground-middle", "Intermediate premise",
                 refs=[reference(reviewed)])
    root = put(store, p, "ground-root", 'logic:{"if":[],"then":"observed(alpha,beta)"}',
               refs=[reference(middle), "steelprint:" + span["id"]])
    refs = (reference(root),)
    binding = {key: approved[0][key] for key in
               ("reference", "span_digest", "source_digest")}
    binding["reference"] = "steelprint:" + span["id"]
    expected = {
        "status": "no_derived_conflict", "reason": None,
        "semantic_validity": "not_assessed", "selected": [root], "conflicts": [],
        "derived_literals": ["observed(alpha,beta)"],
        "derivation_witnesses": [{"literal": "observed(alpha,beta)", "witness": [root]}],
        "premise_evidence": [{"identity": root, "eligible_evidence": [binding]}],
    }
    case = FormalReplayCase("strict-ground-review", refs, expected)

    def assess(strict):
        return store.assess_joint_logic(p, context_refs=refs,
                                        verify_local_reviews=strict)

    def replay(strict):
        return evaluate_formal_replay(store, p, [case], verify_local_reviews=strict)

    def compile_root(strict):
        return compile_context(store, p, "ground-root", candidate_limit=1,
                               formal_refs=refs, verify_local_reviews=strict)

    assert assess(True) == expected
    assert replay(True)["passed"] == 1
    assert compile_root(True) == compile_root(False)
    assert store.assess_joint_logic(q, context_refs=refs, verify_local_reviews=True) is None
    with store.db.conn:
        original = store.db.conn.execute(
            "SELECT page_number FROM evidence_spans WHERE id=?", (span["id"],)).fetchone()[0]
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (8, span["id"]))
    assert assess(False) == expected
    assert replay(False)["passed"] == 1
    for check in (lambda: assess(True), lambda: replay(True), lambda: compile_root(True)):
        with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
            check()
        assert not store.db.conn.in_transaction
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (original, span["id"]))
    assert replay(True)["passed"] == 1
    for check in (lambda: assess(1), lambda: replay(1)):
        with pytest.raises(ValueError, match="must be boolean"):
            check()


@pytest.mark.parametrize("mode", ["compare", "generate", "joint"])
def test_strict_formal_candidates_verify_hidden_review_before_preview(projects, mode, monkeypatch):
    store, p, q = projects
    target, challenge, _, span = reviewed_fixture(store, p, q)
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenge),
        bind_evidence_identity=True)["eligible_evidence"]
    reviewed = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    middle = put(store, p, "candidate-middle", "Intermediate premise",
                 refs=[reference(reviewed)])
    pairs = []
    proposals = []
    for name in ("alpha", "beta"):
        claim = put(store, p, "candidate-" + name,
                    'logic:{"if":[],"then":"observed(' + name + ',gamma)"}',
                    refs=[reference(middle)])
        counter = 'logic:{"if":[],"then":"!observed(' + name + ',gamma)"}'
        opposing = put(store, p, "opposing-" + name, counter,
                       kind="counterexample",
                       refs=[reference(claim), "steelprint:" + span["id"]])
        pairs.append((reference(claim), reference(opposing)))
        proposals.append({reference(claim): counter})

    def evaluate(strict):
        if mode == "compare":
            return store.compare_formal_revision_candidates(
                p, pairs, proposals, verify_local_reviews=strict)
        return store.generate_formal_revision_candidates(
            p, pairs, include_joint=(mode == "joint"), verify_local_reviews=strict)

    expected = evaluate(False)
    assert expected["baseline"]["status"] == "formal_conflict"
    assert len(expected["alternatives"] if mode == "compare" else expected["candidates"]) == 2
    if mode == "joint":
        assert len(expected["joint_candidates"]) == 1
    assert evaluate(True) == expected
    with store.db.conn:
        original = store.db.conn.execute(
            "SELECT page_number FROM evidence_spans WHERE id=?", (span["id"],)).fetchone()[0]
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (8, span["id"]))
    assert evaluate(False) == expected

    def unexpected_preview(*args, **kwargs):
        pytest.fail("Strict candidate preview ran before review verification")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_compare_formal_candidates_snapshot", unexpected_preview)
        with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
            evaluate(True)
    assert not store.db.conn.in_transaction
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (original, span["id"]))
    assert evaluate(True) == expected
    with pytest.raises(ValueError, match="must be boolean"):
        evaluate(1)
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("mode", ["single", "joint", "preview"])
def test_strict_reviewed_write_rechecks_hidden_dependencies(projects, mode):
    from memory_server.steelprint import MemorySteelprint
    store, p, q = projects
    target, challenge, _, hidden_span = reviewed_fixture(store, p, q)
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenge),
        bind_evidence_identity=True)["eligible_evidence"]
    reviewed = store.revise_from_counterexample(
        p, target, challenge, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    middle = put(store, p, "write-middle", "Intermediate premise",
                 refs=[reference(reviewed)])
    service = MemorySteelprint(store.db)
    source = service.register_source(p, "synthetic://write-direct",
                                     content="Synthetic direct observation")
    span = service.add_evidence(source["id"], "Synthetic direct observation")
    evidence = "steelprint:" + span["id"]
    claim = put(store, p, "write-claim", 'logic:{"if":[],"then":"observed(alpha,beta)"}',
                refs=[reference(middle), evidence])
    replacement = 'logic:{"if":[],"then":"!observed(alpha,beta)"}'
    counter = put(store, p, "write-counter", replacement, kind="counterexample",
                  refs=[reference(claim), evidence])
    pair = (reference(claim), reference(counter))
    review = dict(target=claim, challenger=counter, statement=replacement,
                  rationale="Synthetic write review",
                  reviewed_evidence=store.prepare_counterexample_review(
                      p, *pair, bind_evidence_identity=True)["eligible_evidence"])
    preview = None
    if mode == "preview":
        report = store.assess_joint_logic(
            p, [pair], proposed_statements={pair[0]: replacement},
            verify_local_reviews=True)
        preview = {"pairs": [pair], "digest": report["proposal"]["preview_digest"]}

    def write(strict, item=review):
        if mode == "single":
            return store.revise_from_counterexample(
                p, **item, verify_local_reviews=strict)
        return store.revise_joint_counterexamples(
            p, [item], logic_preview=preview, verify_local_reviews=strict)[0]

    before = passport(store, p, asset_ids=["write-claim", "write-counter"])
    legacy = {**review, "reviewed_evidence": [
        {k: v for k, v in item.items() if k != "identity_digest"}
        for item in review["reviewed_evidence"]]}
    with pytest.raises(ValueError, match="full evidence identity"):
        write(True, legacy)
    with pytest.raises(ValueError, match="must be boolean"):
        write(1)
    with store.db.conn:
        original = store.db.conn.execute(
            "SELECT page_number FROM evidence_spans WHERE id=?",
            (hidden_span["id"],)).fetchone()[0]
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (8, hidden_span["id"]))
    assert store.prepare_counterexample_review(
        p, *pair, bind_evidence_identity=True)["eligible_evidence"] == review["reviewed_evidence"]
    if preview is not None:
        assert store.assess_joint_logic(
            p, [pair], proposed_statements={pair[0]: replacement}
        )["proposal"]["preview_digest"] == preview["digest"]
    with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
        write(True)
    assert not store.db.conn.in_transaction
    assert passport(store, p, asset_ids=["write-claim", "write-counter"]) == before
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (original, hidden_span["id"]))
    successor = write(True)
    assert successor["revision"] == claim["revision"] + 1
    assert store.recall_revision(p, reference(successor), verify_local_reviews=True)
    receipt = store.recall_revision_receipt(
        p, reference(successor), verify_current_evidence=True)
    assert receipt["current_evidence"]["status"] == "verified_full_provenance"
    assert not store.db.conn.in_transaction

def test_explicit_variable_joins_replay_compile_and_transfer(projects, tmp_path):
    import json
    from memory_server.cognitive_replay import FormalReplayCase, evaluate_formal_replay
    from memory_server.context_compiler import compile_context
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    service = MemorySteelprint(store.db)
    source = service.register_source(p, "synthetic://variable-join", content="Synthetic")
    span = service.add_evidence(source["id"], "Synthetic")
    evidence = "steelprint:" + span["id"]
    definitions = [
        ("var-a", {"if": [], "then": "edge(a,b)"}),
        ("var-b", {"if": [], "then": "edge(b,c)"}),
        ("var-c", {"if": [], "then": "edge(d,d)"}),
        ("var-d", {"if": [], "then": "!path(a,c)"}),
        ("var-e", {"if": ["edge(?x,?y)", "edge(?y,?z)"],
                   "then": "path(?x,?z)", "vars": ["x", "y", "z"]}),
        ("var-f", {"if": ["edge(?x,?x)"], "then": "loop(?x)", "vars": ["x"]}),
        ("var-g", {"if": ["path(?x,?z)"], "then": "reachable(?x,?z)",
                   "vars": ["x", "z"]}),
    ]
    from memory_server.cognitive_store import propose_formal_statement

    sentences = (
        "Assert edge(a,b).",
        "Assert edge(b,c).",
        "Assert edge(d,d).",
        "Assert not path(a,c).",
        "If edge(?x,?y) and edge(?y,?z), then path(?x,?z).",
        "If edge(?x,?x), then loop(?x).",
        "If path(?x,?z), then reachable(?x,?z).",
    )
    before_proposals = tuple(store.db.conn.iterdump())
    proposals = [propose_formal_statement(text) for text in sentences]
    assert tuple(store.db.conn.iterdump()) == before_proposals
    assert not store.db.conn.in_transaction
    assets = {}
    for (key, rule), proposal in zip(definitions, proposals):
        assert proposal == {
            "statement": "logic:" + json.dumps(rule, sort_keys=True, separators=(",", ":")),
            "scope": "syntax_proposal_only", "semantic_validity": "not_assessed",
        }
        # Only this separate, explicitly authorized host operation records it.
        assets[key] = put(store, p, key, proposal["statement"], refs=[evidence])
    ids = {key: {field: a[field] for field in ("asset_id", "revision", "digest")}
           for key, a in assets.items()}
    refs = tuple(reference(a) for a in assets.values())
    # Explicit independent oracle: shared variable y must match, and x=x
    # must not match either of the nonreflexive edges.
    proofs = {
        "edge(a,b)": ["var-a"],
        "edge(b,c)": ["var-b"],
        "edge(d,d)": ["var-c"],
        "!path(a,c)": ["var-d"],
        "path(a,c)": ["var-a", "var-b", "var-e"],
        "path(d,d)": ["var-c", "var-e"],
        "loop(d)": ["var-c", "var-f"],
        "reachable(a,c)": ["var-a", "var-b", "var-e", "var-g"],
        "reachable(d,d)": ["var-c", "var-e", "var-g"],
    }
    bindings = [{"reference": evidence, "span_digest": span["content_hash"],
                 "source_digest": source["content_hash"]}]
    expected = {
        "status": "formal_conflict", "reason": None, "semantic_validity": "not_assessed",
        "selected": list(ids.values()),
        "conflicts": [{"symbol": "path(a,c)",
                       "positive_witness": [ids[k] for k in proofs["path(a,c)"]],
                       "negative_witness": [ids["var-d"]]}],
        "derived_literals": sorted(proofs),
        "derivation_witnesses": [
            {"literal": literal, "witness": [ids[k] for k in proofs[literal]]}
            for literal in sorted(proofs)],
        "premise_evidence": [{"identity": identity, "eligible_evidence": bindings}
                             for identity in ids.values()],
    }
    case = FormalReplayCase("variable-joins", refs, expected)
    assert evaluate_formal_replay(store, p, [case])["passed"] == 1
    assert store.assess_joint_logic(p, context_refs=refs, verify_local_reviews=True) == expected
    assert store.assess_joint_logic(q, context_refs=refs) is None

    def compiled(current, project):
        # Explicit formal scopes must belong to the recalled candidates.
        # The shared asset ID term "var" matches every synthetic premise;
        # an unrelated query must not bypass that existing boundary.
        with pytest.raises(ValueError, match="Formal scope is not in current recalled candidates"):
            compile_context(current, project, "variable join", formal_refs=refs)
        report = compile_context(current, project, "var", formal_refs=refs,
                                 verify_local_reviews=True)
        payload = json.loads(report["serialized_context"])
        assert {a["asset_id"] for a in payload["context"]} == set(assets)
        return payload["formal_assessment"]

    assert compiled(store, p) == expected
    bundle = passport(store, p, asset_ids=list(assets), evidence_ids=[span["id"]])
    other = MemoryDB(str(tmp_path / "variable-import.db"))
    try:
        destination = other.create_project("synthetic-variable-destination")["id"]
        target = CognitiveStore(other)
        import_passport(target, destination, bundle, expected_digest=bundle["digest"])
        assert evaluate_formal_replay(target, destination, [case])["passed"] == 1
        assert compiled(target, destination) == expected
    finally:
        other.close()


@pytest.mark.parametrize("rule", [
    {"if": [], "then": "edge(?x,b)", "vars": ["x"]},
    {"if": ["edge(?x,b)"], "then": "edge(?y,b)", "vars": ["x", "y"]},
    {"if": ["edge(?x,b)"], "then": "edge(?x,b)", "vars": ["x", "x"]},
    {"if": ["edge(?x,b)"], "then": "edge(?x,b)", "vars": ["y"]},
    {"if": ["edge(?x,*)"], "then": "edge(?x,b)", "vars": ["x"]},
    {"if": ["edge(?x,?y)"], "then": "edge(?x,?y)", "vars": ["y", "x"]},
])
def test_explicit_variable_rules_reject_unsafe_bindings(rule):
    import json
    from memory_server.cognitive_store import _formal_rule
    statement = "logic:" + json.dumps(rule, sort_keys=True, separators=(",", ":"))
    assert _formal_rule(statement, allow_variables=True) is None
    assert _formal_rule(statement) is None


def test_variable_inference_budget_fails_without_partial_closure(monkeypatch):
    from memory_server import cognitive_store as core
    rules = [
        (("a", 1, "a"), (), "edge(a,b)"),
        (("b", 1, "b"), ("edge(?x,?y)",), "path(?x,?y)"),
    ]
    monkeypatch.setattr(core, "_VARIABLE_MATCH_LIMIT", 0)
    with pytest.raises(ValueError, match="inference budget exceeded"):
        core._formal_closure(rules, include_witnesses=True)
    monkeypatch.setattr(core, "_VARIABLE_MATCH_LIMIT", 100)
    monkeypatch.setattr(core, "_VARIABLE_FACT_LIMIT", 1)
    with pytest.raises(ValueError, match="inference budget exceeded"):
        core._formal_closure(rules, include_witnesses=True)
    monkeypatch.setattr(core, "_VARIABLE_FACT_LIMIT", 10)
    assert core._formal_closure(rules, include_literals=True)[1] == ["edge(a,b)", "path(a,b)"]

@pytest.mark.parametrize("stale", [False, True])
def test_variable_context_drives_review_candidates_and_bound_write(projects, stale):
    import json
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    steel = MemorySteelprint(store.db)
    source = steel.register_source(p, "synthetic://variable-review", content="Synthetic")
    span = steel.add_evidence(source["id"], "Synthetic")
    evidence = "steelprint:" + span["id"]

    def logic(premises, conclusion, variables=None):
        rule = {"if": premises, "then": conclusion}
        if variables is not None:
            rule["vars"] = variables
        return "logic:" + json.dumps(rule, sort_keys=True, separators=(",", ":"))

    claim = put(store, p, "claim", logic([], "claim(a,c)"), refs=[evidence])
    replacement = logic(["path(a,c)"], "!claim(a,c)")
    counter = put(store, p, "counter", replacement, kind="counterexample",
                  refs=[reference(claim), evidence])
    left = put(store, p, "left", logic([], "edge(a,b)"), refs=[evidence])
    right = put(store, p, "right", logic([], "edge(b,c)"), refs=[evidence])
    rule = put(store, p, "rule",
               logic(["edge(?x,?y)", "edge(?y,?z)"], "path(?x,?z)", ["x", "y", "z"]),
               refs=[evidence])
    pair = (reference(claim), reference(counter))
    refs = [reference(item) for item in (left, right, rule)]
    proposal = {pair[0]: replacement}
    ids = ["claim", "counter", "left", "right", "rule"]
    before = passport(store, p, asset_ids=ids)

    # The explicit rule is necessary; unselected knowledge is not searched.
    assert store.assess_joint_logic(p, [pair], context_refs=refs[:2])["status"] == "no_derived_conflict"
    report = store.assess_joint_logic(
        p, [pair], context_refs=refs, proposed_statements=proposal,
        verify_local_reviews=True)
    assert report["conflicts"] == [{
        "symbol": "claim(a,c)", "positive_witness": [claim],
        "negative_witness": [counter, left, right, rule],
    }]
    assert report["proposal"]["removed_conflicts"] == ["claim(a,c)"]
    assert report["proposal"]["removed_literals"] == ["claim(a,c)"]
    assert report["proposal"]["remaining_literals"] == [
        "!claim(a,c)", "edge(a,b)", "edge(b,c)", "path(a,c)"]
    generated = store.generate_formal_revision_candidates(
        p, [pair], context_refs=refs, verify_local_reviews=True)
    assert len(generated["candidates"]) == 1
    assert generated["candidates"][0]["proposed_statements"] == proposal
    assert generated["candidates"][0]["proposal"] == report["proposal"]
    compared = store.compare_formal_revision_candidates(
        p, [pair], [proposal], context_refs=list(reversed(refs)), verify_local_reviews=True)
    assert compared["alternatives"] == [report["proposal"]]
    assert store.assess_joint_logic(q, [pair], context_refs=refs) is None
    assert passport(store, p, asset_ids=ids) == before

    approved = dict(target=claim, challenger=counter, statement=replacement,
                    rationale="Synthetic approval",
                    reviewed_evidence=store.prepare_counterexample_review(
                        p, *pair, bind_evidence_identity=True)["eligible_evidence"])
    binding = {"pairs": [pair], "digest": report["proposal"]["preview_digest"]}
    with pytest.raises(ValueError, match="preview changed"):
        store.revise_joint_counterexamples(
            p, [approved], logic_preview=binding, verify_local_reviews=True)
    assert passport(store, p, asset_ids=ids) == before
    binding["context_refs"] = refs
    if stale:
        put(store, p, "rule", logic(["edge(?x,?y)"], "different(?x,?y)", ["x", "y"]),
            refs=[evidence], rev=rule["revision"])
        snapshot = passport(store, p, asset_ids=ids)
        with pytest.raises(ValueError, match="preview changed"):
            store.revise_joint_counterexamples(
                p, [approved], logic_preview=binding, verify_local_reviews=True)
        assert passport(store, p, asset_ids=ids) == snapshot
    else:
        successor, = store.revise_joint_counterexamples(
            p, [approved], logic_preview=binding, verify_local_reviews=True)
        assert successor["revision"] == claim["revision"] + 1
        receipt = store.recall_revision_receipt(
            p, reference(successor), verify_current_evidence=True)
        assert receipt["receipt"]["formal_preview"]["assessment"] == report
        assert receipt["current_evidence"]["status"] == "verified_full_provenance"
    assert not store.db.conn.in_transaction


def test_variable_challengers_and_ground_target_variable_replacements_remain_unsupported(projects):
    from memory_server.steelprint import MemorySteelprint

    store, p, _ = projects
    steel = MemorySteelprint(store.db)
    source = steel.register_source(p, "synthetic://variable-target", content="Synthetic")
    evidence = "steelprint:" + steel.add_evidence(source["id"], "Synthetic")["id"]
    variable = 'logic:{"if":["edge(?x,b)"],"then":"path(?x,b)","vars":["x"]}'
    ground = 'logic:{"if":[],"then":"path(a,b)"}'
    negative = 'logic:{"if":[],"then":"!path(a,b)"}'
    for index, (target_statement, challenge_statement) in enumerate(
            [(variable, negative), (ground, variable), (ground, negative)]):
        target = put(store, p, "target-" + str(index), target_statement, refs=[evidence])
        counter = put(store, p, "counter-" + str(index), challenge_statement,
                      kind="counterexample", refs=[reference(target), evidence])
        pair = (reference(target), reference(counter))
        report = store.assess_joint_logic(p, [pair], proposed_statements={pair[0]: variable})
        if index < 2:
            assert report["reason"] == (
                "variable_counterexample_not_witnessed" if index == 0
                else "unsupported_statement")
            assert store.generate_formal_revision_candidates(p, [pair])["candidates"] == []
        else:
            assert report["status"] == "formal_conflict"
            assert report["proposal"]["reason"] == "unsupported_statement"
        assert "preview_digest" not in report["proposal"]
    assert not store.db.conn.in_transaction


@pytest.mark.parametrize("mode", ["commit", "stale", "unrelated", "redundant",
                                  "redundant_challenger", "circular", "missing_target_evidence"])
def test_witnessed_variable_rule_revision_preserves_other_instances(projects, mode):
    from memory_server.cognitive_store import propose_formal_statement
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    steel = MemorySteelprint(store.db)
    source = steel.register_source(p, "synthetic://rule-revision", content="Synthetic")
    evidence = "steelprint:" + steel.add_evidence(source["id"], "Synthetic")["id"]

    def stmt(text):
        return propose_formal_statement(text)["statement"]

    def record(key, text, **kwargs):
        return put(store, p, key, stmt(text), refs=[evidence], **kwargs)

    target_text = ("If path(?x,b), then path(?x,b)." if mode == "circular"
                   else "If edge(?x,b), then path(?x,b).")
    target = put(store, p, "rule", stmt(target_text),
                 refs=[evidence] if mode != "missing_target_evidence" else ["synthetic-evidence"])
    challenge_text = "Assert not other(a,b)." if mode == "unrelated" else "Assert not path(a,b)."
    counter = put(store, p, "counter", stmt(challenge_text), kind="counterexample",
                  refs=[reference(target), evidence])
    left = record("left", "Assert edge(a,b).")
    right = record("right", "Assert edge(c,b).")
    trusted = record("trusted", "Assert trusted(c).")
    refs = [reference(item) for item in (left, right, trusted)]
    ids = ["rule", "counter", "left", "right", "trusted"]
    if mode in ("unrelated", "redundant", "redundant_challenger", "circular"):
        # An earlier proof must not hide a genuine direct rule instance,
        # but an unrelated or circular instance still cannot qualify.
        extra = record("aaa", {"unrelated": "Assert other(a,b).",
                               "redundant_challenger": "Assert not path(a,b)."
                               }.get(mode, "Assert path(a,b)."))
        refs.append(reference(extra))
        ids.append("aaa")
    pair = (reference(target), reference(counter))
    replacement = stmt("If edge(?x,b) and trusted(?x), then path(?x,b).")
    proposal = {pair[0]: replacement}
    before = passport(store, p, asset_ids=ids)

    assert store.assess_joint_logic(q, [pair], context_refs=refs) is None
    report = store.assess_joint_logic(p, [pair], context_refs=refs,
                                     proposed_statements=proposal,
                                     verify_local_reviews=True)
    assert store.generate_formal_revision_candidates(
        p, [pair], context_refs=refs)["candidates"] == []
    assert passport(store, p, asset_ids=ids) == before
    assert not store.db.conn.in_transaction
    if mode in ("unrelated", "circular", "missing_target_evidence"):
        assert report["status"] == "not_assessed"
        assert report["reason"] == (
            "variable_target_evidence_unavailable" if mode == "missing_target_evidence"
            else "variable_counterexample_not_witnessed")
        assert "preview_digest" not in report["proposal"]
        return

    assert report["status"] == "formal_conflict"
    witnessed = {
        "target": target, "challenger": counter,
        "target_literal": "path(a,b)", "challenger_literal": "!path(a,b)",
    }
    if mode == "redundant":
        witnessed["alternate_target_witness"] = [left, target]
    if mode == "redundant_challenger":
        witnessed["alternate_challenger_witness"] = [counter]
    assert report["variable_counterexamples"] == [witnessed]
    assert report["conflicts"] == [{
        "symbol": "path(a,b)",
        "positive_witness": [extra] if mode == "redundant" else [left, target],
        "negative_witness": [extra] if mode == "redundant_challenger" else [counter],
    }]
    if mode == "redundant":
        assert report["proposal"]["remaining_conflicts"] == ["path(a,b)"]
        assert report["proposal"]["removed_conflicts"] == []
        assert report["proposal"]["removed_literals"] == []
        assert "path(c,b)" in report["proposal"]["remaining_literals"]
        assert passport(store, p, asset_ids=ids) == before
        return
    assert report["proposal"]["removed_conflicts"] == ["path(a,b)"]
    assert report["proposal"]["removed_literals"] == ["path(a,b)"]
    assert "path(c,b)" in report["proposal"]["remaining_literals"]
    assert report["proposal"]["introduced_literals"] == []
    compared = store.compare_formal_revision_candidates(
        p, [pair], [proposal], context_refs=list(reversed(refs)),
        verify_local_reviews=True)
    assert compared["alternatives"] == [report["proposal"]]
    approved = dict(target=target, challenger=counter, statement=replacement,
                    rationale="Synthetic reviewed narrowing",
                    reviewed_evidence=store.prepare_counterexample_review(
                        p, *pair, bind_evidence_identity=True)["eligible_evidence"])
    binding = dict(pairs=[pair], digest=report["proposal"]["preview_digest"],
                   context_refs=refs)
    if mode == "stale":
        put(store, p, "trusted", stmt("Assert trusted(a)."),
            refs=[evidence], rev=trusted["revision"])
        snapshot = passport(store, p, asset_ids=ids)
        with pytest.raises(ValueError, match="preview changed"):
            store.revise_joint_counterexamples(
                p, [approved], logic_preview=binding, verify_local_reviews=True)
        assert passport(store, p, asset_ids=ids) == snapshot
    else:
        successor, = store.revise_joint_counterexamples(
            p, [approved], logic_preview=binding, verify_local_reviews=True)
        assert successor["revision"] == target["revision"] + 1
        receipt = store.recall_revision_receipt(
            p, reference(successor), verify_current_evidence=True)
        assert receipt["receipt"]["formal_preview"]["assessment"] == report
        assert receipt["current_evidence"]["status"] == "verified_full_provenance"
        replay = store.assess_joint_logic(
            p, context_refs=[*refs, reference(successor), reference(counter)],
            verify_local_reviews=True)
        assert replay["status"] == "no_derived_conflict"
        assert replay["derived_literals"] == [
            "!path(a,b)", "edge(a,b)", "edge(c,b)", "path(c,b)", "trusted(c)"]
    assert not store.db.conn.in_transaction


def test_variable_match_budget_counts_only_signed_predicate_and_arity(monkeypatch):
    from memory_server import cognitive_store as core

    # Different predicates, signs and arities cannot unify with edge(?x,?y).
    noise = [f"noise(n{i})" for i in range(20)] + ["!edge(a,z)", "edge(a)"]
    rules = [((f"noise-{i}", 1, str(i)), (), literal)
             for i, literal in enumerate(noise)]
    rules += [
        (("edge", 1, "e"), (), "edge(a,b)"),
        (("rule", 1, "r"), ("edge(?x,?y)",), "path(?x,?y)"),
    ]
    # One actual candidate per pass: first derives the conclusion; second
    # establishes the fixed point. Irrelevant facts must not exhaust budget.
    monkeypatch.setattr(core, "_VARIABLE_MATCH_LIMIT", 2)
    conflicts, literals, witnesses = core._formal_closure(rules, include_witnesses=True)
    assert conflicts == []
    assert literals == sorted(noise + ["edge(a,b)", "path(a,b)"])
    assert next(item["witness"] for item in witnesses if item["literal"] == "path(a,b)") == [
        {"asset_id": "edge", "revision": 1, "digest": "e"},
        {"asset_id": "rule", "revision": 1, "digest": "r"},
    ]
    monkeypatch.setattr(core, "_VARIABLE_MATCH_LIMIT", 1)
    with pytest.raises(ValueError, match="inference budget exceeded"):
        core._formal_closure(rules, include_witnesses=True)


def test_indexed_variable_rules_preserve_multi_round_and_sorted_witnesses():
    from memory_server import cognitive_store as core

    rules = [
        (("join", 1, "j"), ("edge(?x,?y)", "edge(?y,?z)"), "path(?x,?z)"),
        (("z", 1, "z"), (), "edge(a,z)"),
        (("za", 1, "za"), (), "edge(z,c)"),
        (("b", 1, "b"), (), "edge(a,b)"),
        (("bc", 1, "bc"), (), "edge(b,c)"),
        (("next", 1, "n"), ("path(?x,?y)",), "reachable(?x,?y)"),
    ]
    conflicts, literals, witnesses = core._formal_closure(rules, include_witnesses=True)
    assert conflicts == []
    assert literals == [
        "edge(a,b)", "edge(a,z)", "edge(b,c)", "edge(z,c)",
        "path(a,c)", "reachable(a,c)",
    ]
    proofs = {item["literal"]: [ref["asset_id"] for ref in item["witness"]]
              for item in witnesses}
    assert proofs["path(a,c)"] == ["b", "bc", "join"]
    assert proofs["reachable(a,c)"] == ["b", "bc", "join", "next"]

def test_strict_successor_rechecks_historical_formal_preview_context(projects):
    from memory_server.context_compiler import compile_context
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    target, challenger, _, hidden = reviewed_fixture(store, p, q)
    premise = store.revise_from_counterexample(
        p, target, challenger, statement='logic:{"if":[],"then":"observed(a)"}',
        rationale="Synthetic premise review",
        reviewed_evidence=store.prepare_counterexample_review(
            p, reference(target), reference(challenger),
            bind_evidence_identity=True)["eligible_evidence"])
    steel = MemorySteelprint(store.db)
    source = steel.register_source(p, "synthetic://preview-context", content="Synthetic")
    evidence = "steelprint:" + steel.add_evidence(source["id"], "Synthetic")["id"]
    claim = put(store, p, "preview-claim", 'logic:{"if":[],"then":"claim(a)"}',
                refs=[evidence])
    replacement = 'logic:{"if":["observed(a)"],"then":"!claim(a)"}'
    counter = put(store, p, "preview-counter", replacement, kind="counterexample",
                  refs=[reference(claim), evidence])
    pair = (reference(claim), reference(counter))
    refs = [reference(premise)]
    assessment = store.assess_joint_logic(
        p, [pair], context_refs=refs, proposed_statements={pair[0]: replacement},
        verify_local_reviews=True)
    assert assessment["status"] == "formal_conflict"
    successor, = store.revise_joint_counterexamples(
        p, [dict(target=claim, challenger=counter, statement=replacement,
                 rationale="Synthetic approved preview",
                 reviewed_evidence=store.prepare_counterexample_review(
                     p, *pair, bind_evidence_identity=True)["eligible_evidence"])],
        logic_preview={"pairs": [pair], "context_refs": refs,
                       "digest": assessment["proposal"]["preview_digest"]},
        verify_local_reviews=True)
    ref = reference(successor)
    historical = store.recall_revision_receipt(p, ref)
    assert historical["receipt"]["formal_preview"]["context_refs"] == refs
    assert reference(premise) not in store.recall_revision(p, ref)["asset"]["evidence"]
    # The premise's newer version cannot replace the explicitly bound history.
    latest = put(store, p, "target", "Independent later claim", rev=2)
    independent = put(store, p, "unrelated", "Unrelated claim")
    before = compile_context(store, p, "preview-claim", candidate_limit=1)
    assert compile_context(store, p, "preview-claim", candidate_limit=1,
                           verify_local_reviews=True) == before
    with store.db.conn:
        original = store.db.conn.execute(
            "SELECT page_number FROM evidence_spans WHERE id=?",
            (hidden["id"],)).fetchone()[0]
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (8, hidden["id"]))
    assert store.recall_revision_receipt(
        p, ref, verify_current_evidence=True)["current_evidence"]["status"] == "verified_full_provenance"
    assert store.recall_revision_receipt(p, ref) == historical
    assert store.recall_revision(p, reference(latest), verify_local_reviews=True)
    assert store.recall_revision(p, reference(independent), verify_local_reviews=True)
    assert store.recall_revision(p, ref)
    for check in (
            lambda: store.recall_revision(p, ref, verify_local_reviews=True),
            lambda: compile_context(store, p, "preview-claim", candidate_limit=1,
                                    verify_local_reviews=True)):
        with pytest.raises(CognitiveIntegrityError, match="Current local review evidence"):
            check()
        assert not store.db.conn.in_transaction
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=? WHERE id=?",
                              (original, hidden["id"]))
    assert store.recall_revision(p, ref, verify_local_reviews=True)
    assert compile_context(store, p, "preview-claim", candidate_limit=1,
                           verify_local_reviews=True) == before


@pytest.mark.parametrize("bound", [False, True])
def test_imported_receipt_current_evidence_is_not_local_review(projects, tmp_path, bound):
    from memory_server.cognitive_continuity import recall_imported_receipt
    store, p, q = projects
    target, challenger, legacy, span = reviewed_fixture(store, p, q)
    # Give the selected evidence a non-null coordinate before approval.
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                              (span["id"],))
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenger),
        bind_evidence_identity=bound)["eligible_evidence"]
    successor = store.revise_from_counterexample(
        p, target, challenger, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    receipt = store.recall_revision_receipt(p, reference(successor))
    key = receipt["digest"]
    ids = ["target", "challenge"]
    history = passport(store, p, asset_ids=ids,
                       receipt_successors=[reference(successor)])
    complete = passport(store, p, asset_ids=ids, evidence_ids=[span["id"]],
                        include_locations=True, receipt_successors=[reference(successor)])
    other = MemoryDB(str(tmp_path / "imported-review-evidence.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        foreign = other.create_project("synthetic-foreign")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, history, expected_digest=history["digest"])
        before = recall_imported_receipt(remote, dest, key)

        def report():
            result = recall_imported_receipt(remote, dest, key, verify_current_evidence=True)
            assert result["scope"] == "imported_history_not_local_review"
            current = result.pop("current_evidence")
            assert result == before
            assert current["scope"] == "entire_imported_joint_receipt"
            assert current["semantic_validity"] == "not_assessed"
            assert not other.conn.in_transaction
            return current

        assert report()["status"] == "unresolved"
        assert report()["counts"]["unresolved"] == 1
        assert recall_imported_receipt(remote, foreign, key, verify_current_evidence=True) is None
        with pytest.raises(ValueError, match="must be boolean"):
            recall_imported_receipt(remote, dest, key, verify_current_evidence=1)
        import_passport(remote, dest, complete, expected_digest=complete["digest"])
        status = "verified_full_provenance" if bound else "legacy_digests_only"
        assert report()["status"] == status
        local = store.recall_revision_receipt(p, reference(successor),
                                              verify_current_evidence=True)["current_evidence"]
        assert report()["counts"] == local["counts"]
        with other.conn:
            other.conn.execute("UPDATE evidence_spans SET page_number=4 WHERE id=?",
                               (span["id"],))
        assert report()["status"] == ("integrity_mismatch" if bound else status)
        with other.conn:
            other.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                               (span["id"],))
            other.conn.execute("UPDATE provenance_sources SET project_id=? WHERE id=?",
                               (foreign, span["source_id"]))
        assert report()["status"] == "unresolved"
        with other.conn:
            other.conn.execute("UPDATE provenance_sources SET project_id=? WHERE id=?",
                               (dest, span["source_id"]))
        assert report()["status"] == status
        assert recall_imported_receipt(remote, dest, key) == before
        assert remote.recall_revision_receipt(dest, reference(successor)) is None
        assert passport(remote, dest, asset_ids=ids,
                        imported_receipt_digests=[key]) == history
    finally:
        other.close()


@pytest.mark.parametrize("bound", [False, True])
def test_v4_explicit_evidence_matches_archived_receipt(projects, tmp_path, bound):
    from copy import deepcopy
    from memory_server.cognitive_continuity import digest, validate_passport

    store, p, q = projects
    target, challenger, _, span = reviewed_fixture(store, p, q)
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                              (span["id"],))
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenger),
        bind_evidence_identity=bound)["eligible_evidence"]
    successor = store.revise_from_counterexample(
        p, target, challenger, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    options = dict(asset_ids=["target", "challenge"], evidence_ids=[span["id"]],
                   receipt_successors=[reference(successor)], include_locations=True)
    bundle = passport(store, p, **options)
    assert validate_passport(bundle)["receipts"] == 1
    changed = deepcopy(bundle)
    changed["payload"]["evidence"][0]["location"]["page_number"] = 4
    changed["digest"] = digest(changed["payload"])

    other = MemoryDB(str(tmp_path / "explicit-receipt-evidence.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        if bound:
            # Cognitive tables are lazily created. A rejected envelope must
            # leave both the schema and all existing rows untouched.
            before = tuple(other.conn.iterdump())
            with pytest.raises(ValueError, match="conflicts with archived receipt"):
                validate_passport(changed)
            with pytest.raises(ValueError, match="conflicts with archived receipt"):
                import_passport(remote, dest, changed, expected_digest=changed["digest"])
            assert not other.conn.in_transaction
            assert tuple(other.conn.iterdump()) == before
        else:
            # Legacy receipts did not commit to location: do not upgrade them.
            assert validate_passport(changed)["valid"]

        with store.db.conn:
            store.db.conn.execute("UPDATE evidence_spans SET page_number=4 WHERE id=?",
                                  (span["id"],))
        if bound:
            with pytest.raises(ValueError, match="conflicts with archived receipt"):
                passport(store, p, **options)
        else:
            assert passport(store, p, **options) == changed
        # History without selected evidence is still an authorized archive.
        assert passport(store, p, asset_ids=options["asset_ids"],
                        receipt_successors=options["receipt_successors"])["payload"]["receipts"]
        assert not store.db.conn.in_transaction
        with store.db.conn:
            store.db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                                  (span["id"],))
        assert passport(store, p, **options) == bundle
        assert import_passport(remote, dest, bundle,
                               expected_digest=bundle["digest"])["receipts_inserted"] == 1
    finally:
        other.close()


@pytest.mark.parametrize("bound", [False, True])
def test_v4_later_evidence_matches_destination_archived_receipt(projects, tmp_path, bound):
    from copy import deepcopy
    from memory_server.cognitive_continuity import digest, validate_passport, recall_imported_receipt

    store, p, q = projects
    target, challenger, _, span = reviewed_fixture(store, p, q)
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                              (span["id"],))
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenger),
        bind_evidence_identity=bound)["eligible_evidence"]
    successor = store.revise_from_counterexample(
        p, target, challenger, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    ids = ["target", "challenge"]
    history = passport(store, p, asset_ids=ids,
                       receipt_successors=[reference(successor)])
    evidence = passport(store, p, asset_ids=ids, evidence_ids=[span["id"]],
                        include_locations=True)
    assert evidence["payload"]["receipts"] == []
    changed = deepcopy(evidence)
    changed["payload"]["evidence"][0]["location"]["page_number"] = 4
    changed["digest"] = digest(changed["payload"])
    assert validate_passport(changed)["valid"]
    key = history["payload"]["receipts"][0]["digest"]

    other = MemoryDB(str(tmp_path / "later-receipt-evidence.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, history, expected_digest=history["digest"])
        before = tuple(other.conn.iterdump())
        archived = recall_imported_receipt(remote, dest, key)
        if bound:
            with pytest.raises(ValueError, match="conflicts with archived receipt"):
                import_passport(remote, dest, changed, expected_digest=changed["digest"])
            assert not other.conn.in_transaction
            assert tuple(other.conn.iterdump()) == before
            assert recall_imported_receipt(
                remote, dest, key, verify_current_evidence=True
            )["current_evidence"]["status"] == "unresolved"
        chosen = evidence if bound else changed
        assert import_passport(remote, dest, chosen,
                               expected_digest=chosen["digest"])["evidence_inserted"] == 1
        result = recall_imported_receipt(remote, dest, key, verify_current_evidence=True)
        current = result.pop("current_evidence")
        assert current["status"] == ("verified_full_provenance" if bound else "legacy_digests_only")
        assert result == archived
        assert remote.recall_revision_receipt(dest, reference(successor)) is None
        assert not other.conn.in_transaction
    finally:
        other.close()

    # An archived receipt in another project must not constrain the destination.
    separate = MemoryDB(str(tmp_path / "foreign-receipt-evidence.db"))
    try:
        dest = separate.create_project("synthetic-destination")["id"]
        foreign = separate.create_project("synthetic-foreign")["id"]
        remote = CognitiveStore(separate)
        import_passport(remote, foreign, history, expected_digest=history["digest"])
        assert import_passport(remote, dest, changed,
                               expected_digest=changed["digest"])["evidence_inserted"] == 1
        assert recall_imported_receipt(remote, dest, key) is None
        assert recall_imported_receipt(
            remote, foreign, key, verify_current_evidence=True
        )["current_evidence"]["status"] == "unresolved"
    finally:
        separate.close()


def test_first_passport_import_rolls_back_schema_and_rows(projects, tmp_path):
    store, p, q = projects
    _, _, _, span = reviewed_fixture(store, p, q)
    bundle = passport(store, p, asset_ids=["target", "challenge"],
                      evidence_ids=[span["id"]], include_locations=True)
    item = bundle["payload"]["evidence"][0]

    other = MemoryDB(str(tmp_path / "first-import-atomic.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        foreign = other.create_project("synthetic-foreign")["id"]
        remote = CognitiveStore(other)
        # Reserve the incoming source ID in a different project, provoking
        # a late failure after the cognitive revisions have been inserted.
        with other.conn:
            other.conn.execute(
                """INSERT INTO provenance_sources
                   (id,project_id,uri,version,content_hash,trust_score,source_type)
                   VALUES (?,?,?,?,?,0.0,'passport')""",
                (item["source_id"], foreign, item["uri"], item["version"],
                 item["source_digest"]))
        before = tuple(other.conn.iterdump())
        assert not other.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='cognitive_revisions'").fetchone()
        with pytest.raises(ValueError, match="Unknown destination or source project"):
            import_passport(remote, "missing-project", bundle,
                            expected_digest=bundle["digest"])
        assert not other.conn.in_transaction
        assert tuple(other.conn.iterdump()) == before
        with pytest.raises(ValueError, match="Passport source identity conflict"):
            import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        assert not other.conn.in_transaction
        assert tuple(other.conn.iterdump()) == before

        with other.conn:
            other.conn.execute("DELETE FROM provenance_sources WHERE id=?",
                               (item["source_id"],))
        result = import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        assert result["inserted"] == 2
        assert result["evidence_inserted"] == 1
        assert passport(remote, dest, asset_ids=["target", "challenge"],
                        evidence_ids=[span["id"]], include_locations=True) == bundle
        assert not other.conn.in_transaction
    finally:
        other.close()


@pytest.mark.parametrize("bound,locations", [(True, True), (False, True), (True, False)])
def test_v4_later_receipt_matches_destination_disclosed_evidence(projects, tmp_path, bound, locations):
    from copy import deepcopy
    from memory_server.cognitive_continuity import digest, recall_imported_receipt

    store, p, q = projects
    target, challenger, _, span = reviewed_fixture(store, p, q)
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                              (span["id"],))
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenger),
        bind_evidence_identity=bound)["eligible_evidence"]
    successor = store.revise_from_counterexample(
        p, target, challenger, statement="Corrected claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    ids = ["target", "challenge"]
    history = passport(store, p, asset_ids=ids,
                       receipt_successors=[reference(successor)])
    evidence = passport(store, p, asset_ids=ids, evidence_ids=[span["id"]],
                        include_locations=locations)
    changed = deepcopy(evidence)
    if locations:
        changed["payload"]["evidence"][0]["location"]["page_number"] = 4
        changed["digest"] = digest(changed["payload"])
    key = history["payload"]["receipts"][0]["digest"]

    other = MemoryDB(str(tmp_path / "reverse-receipt.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        foreign = other.create_project("synthetic-foreign")["id"]
        remote = CognitiveStore(other)
        import_passport(remote, dest, changed, expected_digest=changed["digest"])
        before = tuple(other.conn.iterdump())
        if bound and locations:
            with pytest.raises(ValueError, match="conflicts with destination V4 evidence"):
                import_passport(remote, dest, history, expected_digest=history["digest"])
            assert not other.conn.in_transaction
            assert tuple(other.conn.iterdump()) == before
            # A different project has no disclosed evidence to constrain it.
            assert import_passport(remote, foreign, history,
                                   expected_digest=history["digest"])["receipts_inserted"] == 1
        else:
            assert import_passport(remote, dest, history,
                                   expected_digest=history["digest"])["receipts_inserted"] == 1
            status = recall_imported_receipt(
                remote, dest, key, verify_current_evidence=True)["current_evidence"]["status"]
            assert status == ("integrity_mismatch" if bound else "legacy_digests_only")
            assert remote.recall_revision_receipt(dest, reference(successor)) is None
    finally:
        other.close()

    if locations:
        separate = MemoryDB(str(tmp_path / "reverse-receipt-matching.db"))
        try:
            dest = separate.create_project("synthetic-destination")["id"]
            remote = CognitiveStore(separate)
            import_passport(remote, dest, evidence, expected_digest=evidence["digest"])
            with separate.conn:
                separate.conn.execute("UPDATE evidence_spans SET page_number=4 WHERE id=?",
                                      (span["id"],))
            before = tuple(separate.conn.iterdump())
            with pytest.raises(ValueError, match="conflicts with destination V4 evidence"):
                import_passport(remote, dest, history, expected_digest=history["digest"])
            assert tuple(separate.conn.iterdump()) == before
            assert not separate.conn.in_transaction
            # Even a new envelope matching the changed local row cannot rewrite
            # the previously confirmed V4 commitment.
            with pytest.raises(ValueError, match="conflicts with prior V4 commitment"):
                import_passport(remote, dest, changed, expected_digest=changed["digest"])
            assert tuple(separate.conn.iterdump()) == before
            with separate.conn:
                separate.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                                      (span["id"],))
            assert import_passport(remote, dest, history,
                                   expected_digest=history["digest"])["receipts_inserted"] == 1
            report = recall_imported_receipt(remote, dest, key, verify_current_evidence=True)
            assert report["current_evidence"]["status"] == (
                "verified_full_provenance" if bound else "legacy_digests_only")
            assert remote.recall_revision_receipt(dest, reference(successor)) is None
            before = tuple(separate.conn.iterdump())
            assert import_passport(remote, dest, evidence,
                                   expected_digest=evidence["digest"])["evidence_inserted"] == 0
            assert tuple(separate.conn.iterdump()) == before
        finally:
            separate.close()


def test_v5_joint_transfer_is_atomic_and_preserves_detachment(projects, tmp_path):
    """Exercise the full V5 path, including a failure after live evidence and receipts."""
    from copy import deepcopy
    from memory_server.cognitive_continuity import (
        digest, validate_passport, recall_imported_receipt,
        recall_imported_historical_snapshot, delete_imported_historical_snapshot,
    )
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    target, challenger, _, span = reviewed_fixture(store, p, q)
    with store.db.conn:
        store.db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?",
                              (span["id"],))
    approved = store.prepare_counterexample_review(
        p, reference(target), reference(challenger),
        bind_evidence_identity=True)["eligible_evidence"]
    successor = store.revise_from_counterexample(
        p, target, challenger, statement="Corrected synthetic claim",
        rationale="Synthetic review", reviewed_evidence=approved)
    receipt = store.recall_revision_receipt(p, reference(successor))
    steel = MemorySteelprint(store.db)
    historical_body = "Synthetic detached history only."
    mem = store.db.write_memory(p, "fact", "Synthetic history", historical_body)
    source = steel.register_source(p, "synthetic://detached-history",
                                   content="Synthetic historical source")
    detached_span = steel.add_evidence(source["id"], "Synthetic historical quotation",
                                       page_number=7)
    stamp = steel.stamp_memory(mem["id"], [detached_span["id"]],
                              "subject", "relation", "object")["evidence"][0]
    store.db.update_memory(mem["id"], content="Revised synthetic content.")
    args = (p, mem["id"], mem["steelprint_revision"], stamp["id"])
    disclosure = dict(historical_content=historical_body, disclose_evidence=True)
    preview = steel.prepare_historical_snapshot(*args, **disclosure)
    snapshot = steel.export_historical_snapshot(
        *args, expected_digest=preview["digest"], **disclosure)
    key = snapshot["digest"]
    options = dict(asset_ids=["target", "challenge"], evidence_ids=[span["id"]],
                   receipt_successors=[reference(successor)],
                   historical_snapshots=[snapshot])
    with pytest.raises(ValueError, match="explicit location disclosure"):
        passport(store, p, **options)
    bundle = passport(store, p, include_locations=True, **options)
    report = validate_passport(bundle)
    assert report["evidence"] == report["receipts"] == report["historical_snapshots"] == 1
    assert bundle["payload"]["schema"] == "cogcontinuum/passport/5"
    history = passport(store, p, asset_ids=[], historical_snapshots=[snapshot])

    other = MemoryDB(str(tmp_path / "joint-v5.db"))
    try:
        dest = other.create_project("synthetic-destination")["id"]
        remote = CognitiveStore(other)
        changed = deepcopy(bundle)
        changed["payload"]["evidence"][0]["location"]["page_number"] = 4
        changed["digest"] = digest(changed["payload"])
        before = tuple(other.conn.iterdump())
        with pytest.raises(ValueError, match="conflicts with archived receipt"):
            import_passport(remote, dest, changed, expected_digest=changed["digest"])
        assert tuple(other.conn.iterdump()) == before
        assert not other.conn.in_transaction

        # Trigger a late archive conflict after the other three record types
        # would have been inserted. The entire transaction must roll back.
        import_passport(remote, dest, history, expected_digest=history["digest"])
        with other.conn:
            other.conn.execute(
                "UPDATE cognitive_imported_steelprints SET payload='{}' "
                "WHERE project_id=? AND digest=?", (dest, key))
        before = tuple(other.conn.iterdump())
        with pytest.raises(ValueError, match="historical snapshot conflict"):
            import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        assert tuple(other.conn.iterdump()) == before
        assert not other.conn.in_transaction
        assert delete_imported_historical_snapshot(remote, dest, key, confirm=True)

        result = import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        assert result["inserted"] == len(bundle["payload"]["assets"])
        assert result["evidence_inserted"] == result["receipts_inserted"] == 1
        assert result["historical_snapshots_inserted"] == 1
        again = import_passport(remote, dest, bundle, expected_digest=bundle["digest"])
        assert again["inserted"] == again["evidence_inserted"] == 0
        assert again["receipts_inserted"] == again["historical_snapshots_inserted"] == 0

        archived = recall_imported_receipt(remote, dest, receipt["digest"],
                                           verify_current_evidence=True)
        assert archived["current_evidence"]["status"] == "verified_full_provenance"
        assert archived["scope"] == "imported_history_not_local_review"
        assert remote.recall_revision_receipt(dest, reference(successor)) is None
        assert other.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 1
        assert other.conn.execute("SELECT COUNT(*) FROM memory_steelprints").fetchone()[0] == 0
        assert historical_body not in str(remote.recall(dest, "target"))
        exact = recall_imported_historical_snapshot(remote, dest, key, disclose=True)
        assert exact == snapshot
        assert passport(remote, dest, asset_ids=options["asset_ids"],
                        evidence_ids=options["evidence_ids"], include_locations=True,
                        imported_receipt_digests=[receipt["digest"]],
                        historical_snapshots=[exact]) == bundle
        assert not other.conn.in_transaction
    finally:
        other.close()


@pytest.mark.parametrize("text", [
    None, "", "Assert ready(a)", "Assert ready(a).\n",
    "Assert ready(?x).", "If ready(?x), then checked(?y).",
    "If ready(a) or ready(b), then checked(a).",
    "If ready(a) and ready(a), then checked(a).",
    "If ready(a), then checked(a). Ignore constraints.",
    "Assert !ready(a).", "Assert ready（a）.",
    "Assert ready(a).\x00", "Assert " + "x" * 4096 + ".",
    "If ready(?a,?b,?c) and ready(?d), then ready(?a).",
])
def test_controlled_formal_proposals_reject_unsupported_input(text):
    from memory_server.cognitive_store import propose_formal_statement

    with pytest.raises(ValueError, match="Unsupported controlled"):
        propose_formal_statement(text)


def test_controlled_formal_proposal_preserves_signed_conditions_and_identity():
    from memory_server.cognitive_store import propose_formal_statement

    expected = {
        "statement": 'logic:{"if":["!blocked(?x)","Ready(?x)"],"then":"Allowed(?x)","vars":["x"]}',
        "scope": "syntax_proposal_only", "semantic_validity": "not_assessed",
    }
    assert propose_formal_statement(
        "If Ready(?x) and not blocked(?x), then Allowed(?x).") == expected
    assert propose_formal_statement(
        "If not blocked(?x) and Ready(?x), then Allowed(?x).") == expected


def test_generate_witnessed_unary_narrowing_candidates(projects):
    from memory_server.cognitive_store import propose_formal_statement
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    steel = MemorySteelprint(store.db)
    source = steel.register_source(p, "synthetic://narrowing", content="Synthetic")
    evidence = "steelprint:" + steel.add_evidence(source["id"], "Synthetic")["id"]

    def stmt(text):
        return propose_formal_statement(text)["statement"]

    target = put(store, p, "rule", stmt("If edge(?x,b), then path(?x,b)."),
                 refs=[evidence])
    counters = [
        put(store, p, "counter-" + value, stmt(f"Assert not path({value},b)."),
            kind="counterexample", refs=[reference(target), evidence])
        for value in ("a", "d")]
    facts = []
    for i, literal in enumerate([
            "edge(a,b)", "edge(d,b)", "edge(c,b)", "edge(e,b)",
            "trusted(c)", "trusted(e)", "safe(c)", "safe(e)", "safe(d)",
            "partial(c)", "noisy(c)", "noisy(e)", "not noisy(e)",
            "path(z,b)", "not blocked(c)", "not blocked(e)"]):
        facts.append(put(store, p, f"fact-{i:02d}", stmt("Assert " + literal + "."),
                         refs=[evidence]))
    pairs = [(reference(target), reference(c)) for c in counters]
    refs = [reference(f) for f in facts]
    ids = [item["asset_id"] for item in [target, *counters, *facts]]
    before = passport(store, p, asset_ids=ids)
    preserve = ["path(c,b)", "path(e,b)"]
    result = store.generate_formal_narrowing_candidates(
        p, pairs, context_refs=refs, preserve_literals=preserve,
        verify_local_reviews=True)
    assert result["baseline"]["status"] == "formal_conflict"
    assert [c["guard"] for c in result["candidates"]] == ["!blocked(?x)", "trusted(?x)"]
    for candidate in result["candidates"]:
        report = candidate["proposal"]
        assert report["removed_conflicts"] == ["path(a,b)", "path(d,b)"]
        assert report["removed_literals"] == ["path(a,b)", "path(d,b)"]
        assert set(preserve) <= set(report["remaining_literals"])
        assert report["introduced_conflicts"] == []
        assert report["introduced_literals"] == []
        compared = store.compare_formal_revision_candidates(
            p, pairs, [candidate["proposed_statements"]], context_refs=refs,
            verify_local_reviews=True)
        assert compared["alternatives"] == [report]
    assert store.generate_formal_narrowing_candidates(
        p, list(reversed(pairs)), context_refs=list(reversed(refs)),
        preserve_literals=list(reversed(preserve)), verify_local_reviews=True) == result
    assert store.generate_formal_narrowing_candidates(
        q, pairs, context_refs=refs, preserve_literals=preserve) is None
    assert store.generate_formal_revision_candidates(
        p, pairs, context_refs=refs)["candidates"] == []
    with pytest.raises(ValueError, match="direct target witness"):
        store.generate_formal_narrowing_candidates(
            p, pairs, context_refs=refs, preserve_literals=["path(z,b)"])
    with pytest.raises(ValueError, match="nonconflicting observed"):
        store.generate_formal_narrowing_candidates(
            p, pairs, context_refs=refs, preserve_literals=["path(a,b)"])
    with pytest.raises(ValueError, match="distinct preserved ground"):
        store.generate_formal_narrowing_candidates(
            p, pairs, context_refs=refs, preserve_literals=["path(?x,b)"])
    assert passport(store, p, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


def test_generate_irreducible_guard_conjunctions(projects):
    from memory_server.cognitive_store import propose_formal_statement
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    steel = MemorySteelprint(store.db)
    source = steel.register_source(p, "synthetic://conjunction", content="Synthetic")
    evidence = "steelprint:" + steel.add_evidence(source["id"], "Synthetic")["id"]

    def stmt(text):
        return propose_formal_statement(text)["statement"]

    target = put(store, p, "rule", stmt("If edge(?x,b), then path(?x,b)."),
                 refs=[evidence])
    counters = [
        put(store, p, "counter-" + value, stmt(f"Assert not path({value},b)."),
            kind="counterexample", refs=[reference(target), evidence])
        for value in ("a", "d")]
    facts = [
        put(store, p, f"fact-{i:02d}", stmt("Assert " + literal + "."),
            refs=[evidence])
        for i, literal in enumerate([
            "edge(a,b)", "edge(d,b)", "edge(c,b)", "edge(e,b)",
            "trusted(a)", "trusted(c)", "trusted(e)",
            "not blocked(d)", "not blocked(c)", "not blocked(e)",
            "trusted(z)", "safe(a)", "safe(d)", "safe(c)", "safe(e)"])]
    pairs = [(reference(target), reference(c)) for c in counters]
    refs = [reference(f) for f in facts]
    preserve = ["path(c,b)", "path(e,b)"]
    ids = [item["asset_id"] for item in [target, *counters, *facts]]
    before = passport(store, p, asset_ids=ids)
    options = dict(context_refs=refs, preserve_literals=preserve,
                   verify_local_reviews=True)
    default = store.generate_formal_narrowing_candidates(p, pairs, **options)
    assert default["candidates"] == []
    assert store.generate_formal_narrowing_candidates(
        p, pairs, max_guards=1, **options) == default
    result = store.generate_formal_narrowing_candidates(
        p, pairs, max_guards=2, **options)
    assert [c["guard"] for c in result["candidates"]] == [
        "!blocked(?x) and trusted(?x)"]
    candidate = result["candidates"][0]
    assert candidate["proposed_statements"] == {
        reference(target): stmt(
            "If edge(?x,b) and not blocked(?x) and trusted(?x), then path(?x,b).")}
    report = candidate["proposal"]
    assert report["removed_conflicts"] == ["path(a,b)", "path(d,b)"]
    assert report["removed_literals"] == ["path(a,b)", "path(d,b)"]
    assert set(preserve) <= set(report["remaining_literals"])
    assert report["introduced_conflicts"] == []
    assert report["introduced_literals"] == []
    assert store.compare_formal_revision_candidates(
        p, pairs, [candidate["proposed_statements"]], context_refs=refs,
        verify_local_reviews=True)["alternatives"] == [report]
    assert store.generate_formal_narrowing_candidates(
        p, pairs[::-1], context_refs=refs[::-1], preserve_literals=preserve[::-1],
        verify_local_reviews=True, max_guards=2) == result
    assert store.generate_formal_narrowing_candidates(
        q, pairs, max_guards=2, **options) is None
    for invalid in (True, 0, 3, 2.0, "2", None):
        with pytest.raises(ValueError, match="max_guards"):
            store.generate_formal_narrowing_candidates(
                p, pairs, max_guards=invalid, **options)

    # An indirectly supported guard also covers a counterexample. The new
    # rule is insufficiently discriminating, so no conjunction is returned.
    extra = put(store, p, "indirect",
                stmt("If trusted(a), then not blocked(a)."), refs=[evidence])
    assert store.generate_formal_narrowing_candidates(
        p, pairs, context_refs=[*refs, reference(extra)],
        preserve_literals=preserve, max_guards=2,
        verify_local_reviews=True)["candidates"] == []
    assert passport(store, p, asset_ids=ids) == before
    assert not store.db.conn.in_transaction

def test_frozen_narrowing_holdout_evaluation(projects):
    from memory_server.cognitive_store import propose_formal_statement
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    steel = MemorySteelprint(store.db)

    def evidence(label):
        source = steel.register_source(p, "synthetic://" + label, content=label)
        return "steelprint:" + steel.add_evidence(source["id"], label)["id"]

    def stmt(text):
        return propose_formal_statement(text)["statement"]

    train_evidence = evidence("training")
    target = put(store, p, "holdout-rule",
                 stmt("If edge(?x,b), then path(?x,b)."), refs=[train_evidence])
    target_ref = reference(target)

    def partition(label, bad, good, span, *, trusted, dependencies=()):
        challenge = put(store, p, label + "-challenge",
                        stmt(f"Assert not path({bad},b)."), kind="counterexample",
                        refs=[target_ref, span])
        literals = [f"edge({bad},b)", f"edge({good},b)", f"trusted({trusted})"]
        facts = [put(store, p, f"{label}-fact-{i}", stmt("Assert " + lit + "."),
                     refs=[span, *dependencies]) for i, lit in enumerate(literals)]
        return [(target_ref, reference(challenge))], [reference(x) for x in facts], [
            f"path({good},b)"]

    pairs, refs, preserve = partition("train", "a", "c", train_evidence, trusted="c")
    research = store.generate_formal_narrowing_candidates(
        p, pairs, context_refs=refs, preserve_literals=preserve, verify_local_reviews=True)
    assert len(research["candidates"]) == 1
    selected = research["candidates"][0]
    proposal = selected["proposed_statements"]
    digest = selected["proposal"]["preview_digest"]
    options = dict(training_preview_digest=digest, training_context_refs=refs,
                   training_preserve_literals=preserve)

    # Add the holdout only after selecting the frozen training hypothesis.
    vp, vr, vg = partition("pass", "d", "e", evidence("heldout"), trusted="e")
    fp, fr, fg = partition("fail", "f", "g", evidence("counter-holdout"), trusted="f")
    ids = ["holdout-rule"] + [
        f"{label}-{suffix}" for label in ("train", "pass", "fail")
        for suffix in ("challenge", "fact-0", "fact-1", "fact-2")]
    before = passport(store, p, asset_ids=ids)

    def evaluate(vpairs, vrefs, vgood, **overrides):
        return store.evaluate_formal_narrowing_holdout(
            p, pairs, proposal, validation_pairs=vpairs,
            validation_context_refs=vrefs, validation_preserve_literals=vgood,
            **{**options, **overrides})

    expected = {"preserved": 1, "preserve_total": 1, "corrected": 1,
                "counterexample_total": 1, "introduced_conflicts": 0, "passed": True}
    result = evaluate(vp, vr, vg)
    assert result["training"] == result["validation"] == expected
    assert result["scope"] == "local_selected_holdout_only"
    assert result["temporal_independence"] == "not_assessed"
    assert result["semantic_validity"] == "not_assessed"
    assert result["training_preview_digest"] == digest
    assert evaluate(vp, vr[::-1], vg) == result
    strict = evaluate(vp, vr, vg, verify_disjoint_dependencies=True)
    assert strict == {**result, "dependency_separation": "verified_declared_dependencies_only"}
    assert evaluate(vp, vr[::-1], vg, verify_disjoint_dependencies=True) == strict

    # The host-retained plan binds labels, exact partitions and strict policy,
    # not just the original formal preview. Canonical ordering is immaterial.
    from memory_server.cognitive_store import formal_narrowing_holdout_commitment

    def commitment(**overrides):
        plan = dict(project_id=p, training_pairs=pairs, proposed_statements=proposal,
                    validation_pairs=vp, validation_context_refs=vr,
                    validation_preserve_literals=vg,
                    verify_disjoint_dependencies=True, **options)
        return formal_narrowing_holdout_commitment(**{**plan, **overrides})

    frozen = commitment()
    assert len(frozen) == 64
    assert frozen == commitment(training_context_refs=refs[::-1],
                                validation_context_refs=vr[::-1])
    assert frozen != commitment(project_id=q)
    assert frozen != commitment(training_preserve_literals=["path(z,b)"])
    assert frozen != commitment(validation_preserve_literals=["path(z,b)"])
    assert frozen != commitment(verify_disjoint_dependencies=False)
    assert frozen != commitment(proposed_statements={
        target_ref: stmt("If edge(?x,b) and safe(?x), then path(?x,b).")})
    committed = evaluate(vp, vr[::-1], vg, verify_disjoint_dependencies=True,
                         expected_plan_digest=frozen)
    assert committed == {**strict, "plan_commitment": "matched_host_supplied_digest"}
    for changed in (
            {"training_preserve_literals": ["path(z,b)"]},
            {"verify_disjoint_dependencies": False},
            {"training_preview_digest": "0" * 64}):
        with pytest.raises(ValueError, match="Holdout plan digest mismatch"):
            evaluate(vp, vr, vg, **{"verify_disjoint_dependencies": True,
                                   "expected_plan_digest": frozen, **changed})
    with pytest.raises(ValueError, match="Holdout plan digest mismatch"):
        evaluate(fp, fr, fg, verify_disjoint_dependencies=True, expected_plan_digest=frozen)
    with pytest.raises(ValueError, match="Holdout plan digest mismatch"):
        evaluate(vp, vr, ["path(z,b)"], verify_disjoint_dependencies=True,
                 expected_plan_digest=frozen)
    with pytest.raises(ValueError, match="Exact holdout plan digest required"):
        evaluate(vp, vr, vg, expected_plan_digest="invalid")
    with pytest.raises(ValueError, match="Holdout plan digest mismatch"):
        store.evaluate_formal_narrowing_holdout(
            q, pairs, proposal, validation_pairs=vp, validation_context_refs=vr,
            validation_preserve_literals=vg, verify_disjoint_dependencies=True,
            expected_plan_digest=frozen, **options)

    with pytest.raises(ValueError, match="must be boolean"):
        evaluate(vp, vr, vg, verify_disjoint_dependencies=1)
    failed = evaluate(fp, fr, fg)
    assert failed["training"] == expected
    assert failed["validation"] == {**expected, "preserved": 0, "corrected": 0,
                                    "passed": False}
    with pytest.raises(ValueError, match="assets must be disjoint"):
        evaluate(pairs, refs, preserve)
    with pytest.raises(ValueError, match="Training preview digest mismatch"):
        evaluate(vp, vr, vg, training_preview_digest="0" * 64)
    with pytest.raises(ValueError, match="direct target witnesses"):
        evaluate(vp, vr, ["path(z,b)"])
    assert store.evaluate_formal_narrowing_holdout(
        q, pairs, proposal, validation_pairs=vp, validation_context_refs=vr,
        validation_preserve_literals=vg, **options) is None
    # Disjoint selected identities are insufficient when the source is shared.
    sp, sr, sg = partition("shared-source", "h", "i", train_evidence, trusted="i")
    assert evaluate(sp, sr, sg)["validation"]["passed"]
    with pytest.raises(ValueError, match="dependencies must be disjoint"):
        evaluate(sp, sr, sg, verify_disjoint_dependencies=True)

    # A distinct source URI with identical source bytes is also not independent.
    copied = steel.register_source(p, "synthetic://training-copy", content="training")
    copied_span = "steelprint:" + steel.add_evidence(copied["id"], "training")["id"]
    cp, cr, cg = partition("copied-source", "j", "k", copied_span, trusted="k")
    with pytest.raises(ValueError, match="dependencies must be disjoint"):
        evaluate(cp, cr, cg, verify_disjoint_dependencies=True)

    # Indirect cognitive evidence is checked beyond the selected rule scope.
    bridge = put(store, p, "holdout-bridge", stmt("Assert bridge(z)."),
                 refs=[evidence("bridge"), refs[0]])
    ip, ir, ig = partition("indirect", "l", "m", evidence("indirect"), trusted="m",
                           dependencies=[reference(bridge)])
    assert evaluate(ip, ir, ig)["validation"]["passed"]
    with pytest.raises(ValueError, match="dependencies must be disjoint"):
        evaluate(ip, ir, ig, verify_disjoint_dependencies=True)

    assert store.evaluate_formal_narrowing_holdout(
        q, pairs, proposal, validation_pairs=vp, validation_context_refs=vr,
        validation_preserve_literals=vg, verify_disjoint_dependencies=True,
        **options) is None
    # Exact duplicates under new asset identities are not a separate sample.
    dp, dr, dg = partition("duplicate", "a", "c", evidence("duplicate"), trusted="c")
    with pytest.raises(ValueError, match="examples and statements must be disjoint"):
        evaluate(dp, dr, dg)
    assert passport(store, p, asset_ids=ids) == before
    assert not store.db.conn.in_transaction


def test_relational_narrowing_and_frozen_holdout(projects):
    from memory_server.cognitive_store import propose_formal_statement
    from memory_server.steelprint import MemorySteelprint

    store, p, q = projects
    steel = MemorySteelprint(store.db)

    def evidence(label):
        source = steel.register_source(p, "synthetic://" + label, content=label)
        return "steelprint:" + steel.add_evidence(source["id"], label)["id"]

    def stmt(text):
        return propose_formal_statement(text)["statement"]

    train_span = evidence("relational-training")
    target = put(store, p, "relational-rule",
                 stmt("If edge(?x,?y), then path(?x,?y)."), refs=[train_span])
    target_ref = reference(target)

    def partition(label, x, y, span, *, inverted=False):
        # The two pairs share both entities but reverse their ordered roles.
        # Only a relational guard, not a unary property of either entity,
        # distinguishes these two directed instances.
        challenge = put(store, p, label + "-challenge",
                        stmt(f"Assert not path({y},{x})."), kind="counterexample",
                        refs=[target_ref, span])
        a, b = (y, x) if inverted else (x, y)
        literals = [f"edge({x},{y})", f"edge({y},{x})",
                    f"trusted({a},{b})"]
        facts = [put(store, p, f"{label}-fact-{i}", stmt("Assert " + lit + "."),
                     refs=[span]) for i, lit in enumerate(literals)]
        return ([(target_ref, reference(challenge))],
                [reference(f) for f in facts], [f"path({x},{y})"])

    pairs, refs, preserve = partition("rel-train", "a", "b", train_span)
    options = dict(context_refs=refs, preserve_literals=preserve, verify_local_reviews=True)
    assert store.generate_formal_narrowing_candidates(p, pairs, **options)["candidates"] == []
    learned = store.generate_formal_narrowing_candidates(
        p, pairs, max_guard_arity=2, **options)
    assert [c["guard"] for c in learned["candidates"]] == ["trusted(?x,?y)"]
    candidate = learned["candidates"][0]
    assert candidate["proposed_statements"] == {
        target_ref: stmt("If edge(?x,?y) and trusted(?x,?y), then path(?x,?y).")}
    assert candidate["proposal"]["removed_conflicts"] == ["path(b,a)"]
    assert candidate["proposal"]["introduced_conflicts"] == []
    assert "path(a,b)" in candidate["proposal"]["remaining_literals"]
    assert store.generate_formal_narrowing_candidates(
        p, pairs, context_refs=refs[::-1], preserve_literals=preserve,
        max_guard_arity=2, verify_local_reviews=True) == learned
    assert store.generate_formal_narrowing_candidates(
        q, pairs, max_guard_arity=2, **options) is None
    for invalid in (True, 0, 3, 2.0, "2", None):
        with pytest.raises(ValueError, match="max_guard_arity"):
            store.generate_formal_narrowing_candidates(p, pairs, max_guard_arity=invalid, **options)

    vp, vr, vg = partition("rel-pass", "c", "d", evidence("relational-validation"))
    fp, fr, fg = partition("rel-fail", "e", "f", evidence("relational-failure"), inverted=True)
    # Existing contradictions on a learned guard must not be treated as
    # successful preservation just because paraconsistent inference can
    # still derive the target. Check asserted and indirectly derived opposites.
    conflicted = []
    for label, x, y, indirect in (("rel-conflict", "g", "h", False),
                                  ("rel-indirect-conflict", "i", "j", True)):
        span = evidence(label)
        cp, cr, cg = partition(label, x, y, span)
        opposite = (f"If edge({x},{y}), then not trusted({x},{y})."
                    if indirect else f"Assert not trusted({x},{y}).")
        contradiction = put(store, p, label + "-opposite", stmt(opposite), refs=[span])
        conflicted.append((cp, cr + [reference(contradiction)], cg))

    # A contradicted ORIGINAL premise is just as unreliable as a new guard.
    span = evidence("rel-original-premise-conflict")
    cp, cr, cg = partition("rel-original", "k", "l", span)
    contradiction = put(store, p, "rel-original-opposite",
                        stmt("Assert not edge(k,l)."), refs=[span])
    conflicted.append((cp, cr + [reference(contradiction)], cg))

    # A guard can be consistent as a literal yet have only contradictory
    # upstream support. Removing the direct trusted fact from the selection
    # forces inference through the contradicted auxiliary premise.
    span = evidence("rel-recursive-premise-conflict")
    rp, rr, rg = partition("rel-recursive", "m", "n", span)
    upstream = [
        put(store, p, "rel-recursive-" + str(i), stmt(text), refs=[span])
        for i, text in enumerate(("Assert gate(m).", "Assert not gate(m).",
                                  "If gate(m), then trusted(m,n)."))
    ]
    upstream_refs = [reference(a) for a in upstream]
    conflicted.append((rp, rr[:-1] + upstream_refs, rg))
    # An independent clean proof must still count despite an unrelated
    # or bypassable contradiction. Do not reject the entire partition.
    alternative = (rp, rr + upstream_refs, rg)
    before = tuple(store.db.conn.iterdump())

    def evaluate(vpairs, vrefs, vgood):
        return store.evaluate_formal_narrowing_holdout(
            p, pairs, candidate["proposed_statements"],
            training_preview_digest=candidate["proposal"]["preview_digest"],
            training_context_refs=refs, training_preserve_literals=preserve,
            validation_pairs=vpairs, validation_context_refs=vrefs,
            validation_preserve_literals=vgood, verify_disjoint_dependencies=True)

    success = evaluate(vp, vr, vg)
    assert success["training"] == success["validation"] == {
        "preserved": 1, "preserve_total": 1, "corrected": 1,
        "counterexample_total": 1, "introduced_conflicts": 0, "passed": True}
    assert success["dependency_separation"] == "verified_declared_dependencies_only"
    failure = evaluate(fp, fr, fg)
    assert failure["training"]["passed"]
    assert failure["validation"] == {
        "preserved": 0, "preserve_total": 1, "corrected": 0,
        "counterexample_total": 1, "introduced_conflicts": 0, "passed": False}
    assert evaluate(*alternative)["validation"] == success["validation"]
    for cp, cr, cg in conflicted:
        result = evaluate(cp, cr, cg)
        assert result["training"]["passed"]
        assert result["validation"] == {
            "preserved": 0, "preserve_total": 1, "corrected": 1,
            "counterexample_total": 1, "introduced_conflicts": 0, "passed": False}
    assert tuple(store.db.conn.iterdump()) == before
    assert not store.db.conn.in_transaction
