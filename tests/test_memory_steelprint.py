from __future__ import annotations

import pytest

from memory_server.db import MemoryDB
from memory_server.steelprint import MemorySteelprint


def _setup(tmp_path):
    db = MemoryDB(str(tmp_path / "memory.db"))
    project = db.create_project("steelprint-test")
    service = MemorySteelprint(db)
    source = service.register_source(
        project_id=project["id"],
        uri="file:///docs/api-spec.pdf",
        title="API specification",
        version="1.0",
        content="The API requires authentication for every request.",
    )
    evidence = service.add_evidence(
        source_id=source["id"],
        quoted_text="The API requires authentication for every request.",
        page_number=7,
        paragraph_number=3,
        section_title="Authentication",
    )
    return db, project, service, source, evidence


def test_provenance_chain_preserves_exact_locator_and_hash(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    memory = db.write_memory(
        project_id=project["id"],
        memory_type="api_contract",
        title="Authentication required",
        content="Every API request requires authentication.",
    )

    stamped = service.stamp_memory(
        memory["id"],
        [evidence["id"]],
        claim_subject="API request",
        claim_predicate="requires",
        claim_object="authentication",
    )

    assert stamped["steelprinted"] is True
    assert stamped["evidence"][0]["page_number"] == 7
    assert stamped["evidence"][0]["paragraph_number"] == 3
    assert stamped["evidence"][0]["uri"] == "file:///docs/api-spec.pdf"
    assert len(stamped["evidence"][0]["steelprint_hash"]) == 64
    db.close()


def test_conflicting_claims_are_detected(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    allow = db.write_memory(
        project_id=project["id"], memory_type="fact", title="Feature",
        content="Remote access is enabled.",
    )
    deny = db.write_memory(
        project_id=project["id"], memory_type="fact", title="Feature override",
        content="Remote access is disabled.",
    )
    service.stamp_memory(
        allow["id"], [evidence["id"]],
        claim_subject="remote access", claim_predicate="state",
        claim_object="enabled",
    )
    result = service.stamp_memory(
        deny["id"], [evidence["id"]],
        claim_subject="remote access", claim_predicate="state",
        claim_object="disabled",
    )

    assert result["conflicts"]
    assert service.list_conflicts(project["id"])[0]["severity"] == 0.9
    db.close()


def test_strict_answer_policy_requires_supported_citation_per_claim(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    supported = service.verify_answer(
        project_id=project["id"],
        question="Does the API require authentication?",
        answer="The API requires authentication for every request.",
        claims=[{
            "text": "The API requires authentication for every request.",
            "factual": True,
            "evidence_ids": [evidence["id"]],
        }],
        policy="strict",
    )
    unsupported = service.verify_answer(
        project_id=project["id"],
        question="Does the API require authentication?",
        answer="The API allows anonymous access.",
        claims=[{
            "text": "The API allows anonymous access.",
            "factual": True,
            "evidence_ids": [],
        }],
        policy="strict",
    )

    assert supported["status"] == "grounded"
    assert supported["citation_coverage"] == 1.0
    assert unsupported["status"] == "refused"
    assert unsupported["allowed"] is False
    db.close()


def test_strict_policy_catches_answer_sentence_omitted_from_claim_map(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    result = service.verify_answer(
        project_id=project["id"],
        question="What does the API require?",
        answer=(
            "The API requires authentication for every request. "
            "Anonymous access is enabled."
        ),
        claims=[{
            "sentence_index": 0,
            "text": "The API requires authentication for every request.",
            "evidence_ids": [evidence["id"]],
        }],
        policy="strict",
    )

    assert result["status"] == "refused"
    assert result["citation_coverage"] == 0.5
    assert result["verification"]["unsupported_claims"] == 1
    db.close()


def test_chinese_claim_support_uses_cjk_bigrams(tmp_path):
    db = MemoryDB(str(tmp_path / "memory.db"))
    project = db.create_project("steelprint-zh")
    service = MemorySteelprint(db)
    source = service.register_source(
        project["id"], "file:///产品规范.pdf", content="所有接口请求必须经过身份验证。"
    )
    evidence = service.add_evidence(
        source["id"], "所有接口请求必须经过身份验证。", page_number=2
    )

    result = service.verify_answer(
        project["id"], "接口是否需要验证？", "接口请求必须经过身份验证。",
        claims=[{
            "text": "接口请求必须经过身份验证。",
            "evidence_ids": [evidence["id"]],
        }],
    )

    assert result["status"] == "grounded"
    db.close()


def test_hallucination_evaluation_reports_quantitative_metrics(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    result = service.evaluate(
        project["id"],
        "steelprint-baseline",
        [
            {
                "id": "supported",
                "question": "Authentication?",
                "answer": "The API requires authentication for every request.",
                "claims": [{
                    "text": "The API requires authentication for every request.",
                    "evidence_ids": [evidence["id"]],
                }],
                "expected_supported": True,
            },
            {
                "id": "unsupported",
                "question": "Anonymous access?",
                "answer": "Anonymous access is enabled.",
                "claims": [{
                    "text": "Anonymous access is enabled.",
                    "evidence_ids": [],
                }],
                "expected_supported": False,
            },
        ],
    )

    assert result["metrics"]["cases"] == 2
    assert result["metrics"]["decision_accuracy"] == 1.0
    assert result["metrics"]["refusal_rate"] == 0.5
    assert service.list_evaluations(project["id"])[0]["name"] == "steelprint-baseline"
    db.close()


@pytest.mark.parametrize("invalid_kind", ["foreign", "missing", "damaged"])
def test_steelprint_rejects_unavailable_evidence(tmp_path, invalid_kind):
    db, project, service, source, local = _setup(tmp_path)
    pid = project["id"]
    text = "The API requires authentication for every request."
    foreign_project = db.create_project("synthetic-foreign")["id"]
    foreign_source = service.register_source(
        foreign_project, "synthetic://foreign", content=text)
    foreign = service.add_evidence(foreign_source["id"], text)
    damaged = service.add_evidence(source["id"], "Synthetic original quote")
    with db.conn:
        db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                        (text, damaged["id"]))
    invalid = {"foreign": foreign["id"], "missing": "missing-synthetic",
               "damaged": damaged["id"]}[invalid_kind]
    memory = db.write_memory(project_id=pid, memory_type="fact",
                             title="Synthetic test", content=text)
    with pytest.raises(ValueError, match="Evidence unavailable"):
        service.stamp_memory(memory["id"], [local["id"], invalid])
    assert db.conn.execute(
        "SELECT COUNT(*) FROM memory_steelprints WHERE memory_id=?",
        (memory["id"],)).fetchone()[0] == 0

    for ids in ([invalid], [local["id"], invalid]):
        result = service.verify_answer(pid, "Authentication?", text,
            claims=[{"text": text, "evidence_ids": ids}])
        assert result["status"] == "refused"
        assert result["claims"][0]["status"] == "unsupported"
        assert result["claims"][0]["support_score"] == 0.0
        assert result["citation_coverage"] == float(local["id"] in ids)
        assert invalid not in result["claims"][0]["evidence_ids"]
    assert db.conn.execute(
        "SELECT COUNT(*) FROM answer_citations WHERE evidence_id=?",
        (invalid,)).fetchone()[0] == 0

    valid = service.verify_answer(pid, "Authentication?", text,
        claims=[{"text": text, "evidence_ids": [local["id"]]}])
    assert valid["status"] == "grounded"
    assert service.stamp_memory(memory["id"], [local["id"]])["steelprinted"]
    with db.conn:
        db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                        ("Synthetic changed quote", local["id"]))
    assert service.get_memory_steelprint(memory["id"])["evidence"] == []
    db.close()


@pytest.mark.parametrize("defect", ["bad_source_digest", "blank_quote", "binary_locator"])
def test_steelprint_consumers_reject_nonportable_evidence(tmp_path, defect):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        text = evidence["quoted_text"]
        a = db.write_memory(project_id=pid, memory_type="fact",
                            title="Synthetic A", content=text)
        b = db.write_memory(project_id=pid, memory_type="fact",
                            title="Synthetic B", content="Synthetic opposite")
        for memory, value in ((a, "enabled"), (b, "disabled")):
            service.stamp_memory(memory["id"], [evidence["id"]],
                                 claim_subject="synthetic feature",
                                 claim_predicate="state", claim_object=value)
        assert service.list_conflicts(pid)
        assert service.get_memory_steelprint(a["id"])["evidence"]
        assert service.verify_answer(pid, "Authentication?", text,
            claims=[{"text": text, "evidence_ids": [evidence["id"]]}],
            )["claims"][0]["support_score"] > 0
        with db.conn:
            if defect == "bad_source_digest":
                db.conn.execute("UPDATE provenance_sources SET content_hash=? WHERE id=?",
                                ("not-a-digest", source["id"]))
            elif defect == "blank_quote":
                import hashlib
                blank = "   "
                db.conn.execute("UPDATE evidence_spans SET quoted_text=?,content_hash=? WHERE id=?",
                                (blank, hashlib.sha256(blank.encode("utf-8")).hexdigest(), evidence["id"]))
            else:
                db.conn.execute("UPDATE evidence_spans SET locator=? WHERE id=?",
                                (b"synthetic binary locator", evidence["id"]))
        assert service.get_memory_steelprint(a["id"])["evidence"] == []
        assert service.get_memory_steelprint(b["id"])["evidence"] == []
        assert service.list_conflicts(pid) == []
        with pytest.raises(ValueError, match="Evidence unavailable"):
            service.stamp_memory(a["id"], [evidence["id"]])
        result = service.verify_answer(pid, "Authentication?", text,
            claims=[{"text": text, "evidence_ids": [evidence["id"]]}])
        assert result["status"] == "refused"
        assert result["claims"][0]["status"] == "unsupported"
        assert result["claims"][0]["support_score"] == 0.0
        assert result["citation_coverage"] == 0.0
        # Invalidating a live view must not erase historical stamps.
        assert db.conn.execute(
            "SELECT COUNT(*) FROM memory_steelprints WHERE memory_id IN (?,?)",
            (a["id"], b["id"])).fetchone()[0] == 2
        assert not db.conn.in_transaction
    finally:
        db.close()


def test_legacy_cross_project_stamp_does_not_expose_foreign_quote(tmp_path):
    db, project, service, source, local = _setup(tmp_path)
    foreign_project = db.create_project("synthetic-foreign")["id"]
    foreign_source = service.register_source(foreign_project, "synthetic://foreign")
    foreign = service.add_evidence(foreign_source["id"], "Foreign synthetic quote")
    memory = db.write_memory(project_id=project["id"], memory_type="fact",
                             title="Synthetic", content="Synthetic")
    service.stamp_memory(memory["id"], [local["id"]])
    # Simulate an existing legacy row without weakening current write checks.
    with db.conn:
        db.conn.execute("UPDATE memory_steelprints SET evidence_id=? WHERE memory_id=?",
                        (foreign["id"], memory["id"]))
    assert service.get_memory_steelprint(memory["id"])["evidence"] == []
    db.close()

@pytest.mark.parametrize("claimed_index", [0, 1, "1"])
def test_sentence_index_cannot_hide_unverified_answer_text(tmp_path, claimed_index):
    db, project, service, source, evidence = _setup(tmp_path)
    supported = "The API requires authentication for every request."
    unsupported = "Anonymous access is enabled."
    # The supported claim must not stand in for different answer text,
    # even if its index is in range.
    result = service.verify_answer(
        project["id"], "Authentication?", supported + " " + unsupported,
        claims=[{"sentence_index": claimed_index, "text": supported,
                 "evidence_ids": [evidence["id"]]}],
    )
    assert result["status"] == "refused"
    assert result["citation_coverage"] == 0.5
    assert result["verification"]["unsupported_claims"] == 1
    assert any(c["text"] == unsupported and c["status"] == "unsupported"
               for c in result["claims"])

    # A matching claim still works with or without an explicit index.
    valid = service.verify_answer(
        project["id"], "Authentication?", supported,
        claims=[{"sentence_index": 0, "text": supported,
                 "evidence_ids": [evidence["id"]]}],
    )
    assert valid["status"] == "grounded"
    db.close()


def test_contradiction_score_uses_only_opposing_evidence(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    text = "The API requires authentication for every request."
    opposing = service.add_evidence(
        source["id"], "The API does not require authentication."
    )
    alone = service.verify_answer(
        project["id"], "Authentication?", text,
        claims=[{"text": text, "evidence_ids": [opposing["id"]]}],
    )
    mixed = service.verify_answer(
        project["id"], "Authentication?", text,
        claims=[{"text": text, "evidence_ids": [evidence["id"], opposing["id"]]}],
    )
    assert alone["claims"][0]["status"] == "contradicted"
    assert mixed["claims"][0]["status"] == "contradicted"
    assert mixed["status"] == "refused"
    assert alone["claims"][0]["support_score"] == 0.0
    assert mixed["claims"][0]["support_score"] > alone["claims"][0]["support_score"]
    assert mixed["claims"][0]["contradiction_score"] == alone["claims"][0]["contradiction_score"]
    assert 0.25 <= mixed["claims"][0]["contradiction_score"] < 0.8
    db.close()


@pytest.mark.parametrize("invalid_kind", ["foreign", "damaged", "inactive"])
def test_open_conflict_requires_two_live_local_evidence_spans(tmp_path, invalid_kind):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    text = evidence["quoted_text"]
    other = service.add_evidence(source["id"], "Remote access is disabled.")
    a = db.write_memory(project_id=pid, memory_type="fact", title="Allow",
                        content="Remote access is enabled.")
    b = db.write_memory(project_id=pid, memory_type="fact", title="Deny",
                        content="Remote access is disabled.")
    for memory, span, value in ((a, evidence, "enabled"), (b, other, "disabled")):
        service.stamp_memory(memory["id"], [span["id"]],
                             claim_subject="remote access", claim_predicate="state",
                             claim_object=value)
    opened = service.list_conflicts(pid)
    assert len(opened) == 1
    conflict_id = opened[0]["id"]

    def verify():
        return service.verify_answer(pid, "Authentication?", text,
            claims=[{"text": text, "evidence_ids": [evidence["id"]]}])

    assert verify()["claims"][0]["status"] == "conflicted"
    if invalid_kind == "foreign":
        foreign = db.create_project("synthetic-foreign")["id"]
        foreign_source = service.register_source(foreign, "synthetic://foreign")
        foreign_span = service.add_evidence(foreign_source["id"], other["quoted_text"])
        with db.conn:
            db.conn.execute("UPDATE memory_steelprints SET evidence_id=? WHERE memory_id=?",
                            (foreign_span["id"], b["id"]))
    elif invalid_kind == "damaged":
        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                            ("Tampered synthetic span", other["id"]))
    else:
        with db.conn:
            db.conn.execute("UPDATE memories SET status='archived' WHERE id=?", (b["id"],))

    assert service.detect_conflicts(pid) == []
    assert service.list_conflicts(pid) == []
    assert verify()["status"] == "grounded"
    # A stale open record is not deleted or silently marked resolved.
    assert db.conn.execute("SELECT status FROM memory_conflicts WHERE id=?",
                           (conflict_id,)).fetchone()[0] == "open"
    with db.conn:
        if invalid_kind == "foreign":
            db.conn.execute("UPDATE memory_steelprints SET evidence_id=? WHERE memory_id=?",
                            (other["id"], b["id"]))
        elif invalid_kind == "damaged":
            db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                            (other["quoted_text"], other["id"]))
        else:
            db.conn.execute("UPDATE memories SET status='active' WHERE id=?", (b["id"],))
    assert service.list_conflicts(pid)[0]["id"] == conflict_id
    assert verify()["claims"][0]["status"] == "conflicted"
    service.resolve_conflict(conflict_id)
    assert service.list_conflicts(pid) == []
    assert service.list_conflicts(pid, status="resolved")[0]["id"] == conflict_id
    assert verify()["status"] == "grounded"
    db.close()


def test_unrelated_stamp_on_conflicted_memory_does_not_penalize_citation(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    a = db.write_memory(project_id=pid, memory_type="fact", title="Allow",
                        content="Remote access is enabled.")
    b = db.write_memory(project_id=pid, memory_type="fact", title="Deny",
                        content="Remote access is disabled.")
    for memory, value in ((a, "enabled"), (b, "disabled")):
        span = service.add_evidence(source["id"], "Remote access is " + value + ".")
        service.stamp_memory(memory["id"], [span["id"]],
                             claim_subject="remote access", claim_predicate="state",
                             claim_object=value)
    service.stamp_memory(a["id"], [evidence["id"]],
                         claim_subject="authentication", claim_predicate="required",
                         claim_object="true")
    assert len(service.list_conflicts(pid)) == 1
    text = evidence["quoted_text"]
    result = service.verify_answer(pid, "Authentication?", text,
        claims=[{"text": text, "evidence_ids": [evidence["id"]]}])
    assert result["status"] == "grounded"
    assert result["claims"][0]["status"] == "supported"
    db.close()


@pytest.mark.parametrize("label", [False, None, 0, "", "false"])
def test_strict_policy_does_not_trust_caller_factual_exemptions(tmp_path, label):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    unsupported = "Anonymous access is permitted."
    supported = evidence["quoted_text"]
    result = service.verify_answer(
        pid, "Authentication?", supported + " " + unsupported,
        claims=[
            {"text": supported, "evidence_ids": [evidence["id"]]},
            {"text": unsupported, "factual": label, "evidence_ids": []},
        ],
    )
    assert result["status"] == "refused"
    assert not result["allowed"]
    assert result["citation_coverage"] == 0.5
    assert result["verification"]["factual_claims"] == 2
    assert result["claims"][1]["factual"] is True
    assert result["claims"][1]["status"] == "unsupported"
    stored = db.conn.execute(
        "SELECT factual FROM answer_claims WHERE id=?",
        (result["claims"][1]["claim_id"],),
    ).fetchone()
    assert stored[0] == 1
    db.close()


def test_strict_label_cannot_hide_contradiction_and_non_strict_opt_out_remains(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    text = "The API does not require authentication for every request."
    result = service.verify_answer(
        pid, "Authentication?", text,
        claims=[{"text": text, "factual": False, "evidence_ids": [evidence["id"]]}],
    )
    assert result["status"] == "refused"
    assert result["claims"][0]["status"] == "contradicted"
    supported = evidence["quoted_text"]
    valid = service.verify_answer(
        pid, "Authentication?", supported,
        claims=[{"text": supported, "factual": False, "evidence_ids": [evidence["id"]]}],
    )
    assert valid["status"] == "grounded"
    assert valid["claims"][0]["factual"] is True
    for policy in ("balanced", "permissive"):
        editorial = service.verify_answer(
            pid, "Greeting?", "Welcome.",
            claims=[{"text": "Welcome.", "factual": False}], policy=policy,
        )
        assert editorial["claims"][0]["status"] == "not_factual"
        assert editorial["verification"]["factual_claims"] == 0
    db.close()


def test_revision_invalidates_stamps_without_reviving_on_content_restore(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    text = evidence["quoted_text"]
    m = db.write_memory(project_id=project["id"], memory_type="fact",
                        title="API rule", content=text)
    mid = m["id"]
    def stamp():
        return service.stamp_memory(mid, [evidence["id"]],
            claim_subject="API", claim_predicate="authentication", claim_object="required"
        )["evidence"][0]
    first = stamp()
    assert stamp()["id"] == first["id"]
    db.update_memory(mid, importance=0.9)
    assert service.get_memory_steelprint(mid)["evidence"][0]["id"] == first["id"]
    db.update_memory(mid, content="Authentication is optional.")
    assert service.get_memory_steelprint(mid)["evidence"] == []
    db.update_memory(mid, content=text)
    assert service.get_memory_steelprint(mid)["evidence"] == []
    second = stamp()
    assert second["id"] != first["id"]
    assert second["memory_revision"] == first["memory_revision"] + 2
    assert db.conn.execute("SELECT COUNT(*) FROM memory_steelprints WHERE memory_id=?",
                           (mid,)).fetchone()[0] == 2
    with db.conn:
        db.conn.execute("UPDATE memory_steelprints SET claim_object=? WHERE id=?",
                        ("optional", second["id"]))
    assert service.get_memory_steelprint(mid)["evidence"] == []
    db.close()


def test_new_memory_revision_does_not_inherit_conflict_resolution(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    a = db.write_memory(project_id=pid, memory_type="fact", title="Allow",
                        content="Remote access is enabled.")
    b = db.write_memory(project_id=pid, memory_type="fact", title="Deny",
                        content="Remote access is disabled.")
    other = service.add_evidence(source["id"], b["content"])
    def stamp(memory, span, value):
        service.stamp_memory(memory["id"], [span["id"]],
            claim_subject="remote access", claim_predicate="state", claim_object=value)
    stamp(a, evidence, "enabled")
    stamp(b, other, "disabled")
    first = service.list_conflicts(pid)[0]
    service.resolve_conflict(first["id"])
    assert not service.list_conflicts(pid)
    db.update_memory(b["id"], content="Remote access is disabled under the new policy.")
    assert not service.detect_conflicts(pid)
    stamp(b, other, "disabled")
    current = service.list_conflicts(pid)
    assert len(current) == 1 and current[0]["id"] != first["id"]
    assert service.list_conflicts(pid, status="resolved")[0]["id"] == first["id"]
    assert service.verify_answer(pid, "Authentication?", evidence["quoted_text"],
        claims=[{"text": evidence["quoted_text"], "evidence_ids": [evidence["id"]]}]
    )["claims"][0]["status"] == "conflicted"
    db.close()


@pytest.mark.parametrize("stale", [False, True])
def test_legacy_steelprint_schema_migrates_existing_rows(tmp_path, stale):
    from memory_server.steelprint import _hash

    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    a = db.write_memory(project_id=pid, memory_type="fact", title="Allow",
                        content="Remote access is enabled.")
    b = db.write_memory(project_id=pid, memory_type="fact", title="Deny",
                        content="Remote access is disabled.")
    for m, value in ((a, "enabled"), (b, "disabled")):
        service.stamp_memory(m["id"], [evidence["id"]],
            claim_subject="remote access", claim_predicate="state", claim_object=value)
        with db.conn:
            db.conn.execute("UPDATE memory_steelprints SET steelprint_hash=? WHERE memory_id=?",
                (_hash(m["id"], m["content"], evidence["id"], evidence["content_hash"],
                       "remote access", "state", value, "supports"), m["id"]))
    old = service.list_conflicts(pid)[0]
    db_path = db.db_path
    # Reconstruct the exact pre-version table constraints, retaining populated rows.
    with db.conn:
        for table, columns, old_unique, new_unique in (
            ("memory_steelprints", ("memory_revision",),
             "claim_object, memory_revision)", "claim_object)"),
            ("memory_conflicts", ("memory_revision_a", "memory_revision_b", "stamp_id_a", "stamp_id_b"),
             "claim_predicate, memory_revision_a, memory_revision_b, stamp_id_a, stamp_id_b)", "claim_predicate)"),
        ):
            sql = db.conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
            sql = "\n".join(line for line in sql.splitlines()
                            if not any(line.strip().startswith(c + " ") for c in columns))
            sql = sql.replace(old_unique, new_unique)
            fields = [row["name"] for row in db.conn.execute(f"PRAGMA table_info({table})")
                      if row["name"] not in columns]
            names = ", ".join(fields)
            db.conn.execute(f"ALTER TABLE {table} RENAME TO old_{table}")
            db.conn.execute(sql)
            db.conn.execute(f"INSERT INTO {table} ({names}) SELECT {names} FROM old_{table}")
            db.conn.execute(f"DROP TABLE old_{table}")
        db.conn.execute("DROP TRIGGER trg_steelprint_memory_revision")
        if stale:
            db.conn.execute("UPDATE memories SET content=? WHERE id=?",
                            ("Changed before migration.", a["id"]))
    db.close()
    db = MemoryDB(db_path)
    service = MemorySteelprint(db)
    if stale:
        assert not service.list_conflicts(pid)
        assert not service.get_memory_steelprint(a["id"])["evidence"]
        service.stamp_memory(a["id"], [evidence["id"]],
            claim_subject="remote access", claim_predicate="state", claim_object="enabled")
        assert service.get_memory_steelprint(a["id"])["evidence"][0]["memory_revision"] == 1
        assert service.list_conflicts(pid)[0]["id"] != old["id"]
    else:
        assert service.list_conflicts(pid)[0]["id"] != old["id"]
        assert service.list_conflicts(pid, status="legacy")[0]["id"] == old["id"]
        assert len(service.get_memory_steelprint(a["id"])["evidence"]) == 1
    assert not db.conn.execute("PRAGMA foreign_key_check").fetchall()
    db.update_memory(a["id"], content="Revised remote access rule.")
    assert not service.list_conflicts(pid)
    assert not service.get_memory_steelprint(a["id"])["evidence"]
    db.close()


def test_grounding_failure_rolls_back_answer_claims_and_citations(tmp_path, monkeypatch):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    sentence = evidence["quoted_text"]
    claim = {"text": sentence, "evidence_ids": [evidence["id"]]}
    tables = ("grounded_answers", "answer_claims", "answer_citations")
    def counts():
        return tuple(db.conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                     for table in tables)

    service.verify_answer(pid, "Authentication?", sentence, claims=[claim])
    before = counts()
    original = service._verify_claim
    calls = 0

    def fail_on_second(text, spans):
        nonlocal calls
        calls += 1
        if calls == 2:
            assert counts() == tuple(n + 1 for n in before)
            raise RuntimeError("Synthetic verification failure")
        return original(text, spans)

    with monkeypatch.context() as patch:
        patch.setattr(service, "_verify_claim", fail_on_second)
        with pytest.raises(RuntimeError, match="Synthetic verification failure"):
            service.verify_answer(pid, "Authentication?", sentence + " " + sentence,
                                  claims=[claim, claim])
    assert calls == 2
    assert not db.conn.in_transaction
    assert counts() == before
    assert service.verify_answer(pid, "Authentication?", sentence, claims=[claim])["allowed"]
    assert counts() == tuple(n + 1 for n in before)
    assert not db.conn.execute("PRAGMA foreign_key_check").fetchall()
    db.close()


def test_grounding_cannot_commit_or_rollback_host_transaction(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    sentence = evidence["quoted_text"]
    db.conn.execute("BEGIN")
    db.conn.execute("UPDATE provenance_sources SET title=? WHERE id=?",
                    ("Synthetic pending change", source["id"]))
    with pytest.raises(ValueError, match="requires its own transaction"):
        service.verify_answer(pid, "Authentication?", sentence,
                              claims=[{"text": sentence, "evidence_ids": [evidence["id"]]}])
    assert db.conn.in_transaction
    assert service.get_source(source["id"])["title"] == "Synthetic pending change"
    assert db.conn.execute("SELECT COUNT(*) FROM grounded_answers").fetchone()[0] == 0
    db.conn.rollback()
    assert service.get_source(source["id"])["title"] == source["title"]
    db.close()


@pytest.mark.parametrize("claim,quote", [
    ("The service retains audit records for 50 days.",
     "The service retains audit records for 30 days."),
    ("The service charges a fixed fee of 5%.",
     "The service charges a fixed fee of 5 dollars."),
    ("The sensor reports a temperature of -5 degrees.",
     "The sensor reports a temperature of 5 degrees."),
    ("The service retains audit records for 30 days and 12 hours.",
     "The service retains audit records for 30 days."),
])
def test_quantitative_claim_requires_literal_quantities_in_supporting_span(tmp_path, claim, quote):
    db, project, service, source, _ = _setup(tmp_path)
    pid = project["id"]
    wrong = service.add_evidence(source["id"], quote)
    good = service.add_evidence(source["id"], claim)
    def verify(ids):
        return service.verify_answer(pid, "Synthetic quantitative claim?", claim,
            claims=[{"text": claim, "evidence_ids": ids}])
    rejected = verify([wrong["id"]])
    assert rejected["status"] == "refused"
    assert rejected["citation_coverage"] == 1.0
    assert rejected["claims"][0]["support_score"] == 0.0
    assert rejected["claims"][0]["status"] == "weak"
    supported = verify([wrong["id"], good["id"]])
    assert supported["status"] == "grounded"
    assert supported["claims"][0]["support_score"] == 0.8
    db.close()


def test_opposing_evidence_below_contradiction_threshold_cannot_supply_support(tmp_path):
    db, project, service, source, _ = _setup(tmp_path)
    low = service.register_source(project["id"], "synthetic://low-trust",
                                  trust_score=0.1)
    opposing = service.add_evidence(low["id"], "The API does not require authentication.")
    text = "The API requires authentication."
    result = service.verify_answer(project["id"], "Authentication?", text,
        claims=[{"text": text, "evidence_ids": [opposing["id"]]}])
    assert result["status"] == "refused"
    assert result["claims"][0]["support_score"] == 0.0
    assert result["claims"][0]["contradiction_score"] == 0.0
    db.close()

def _atomic_conflict_fixture(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    a = db.write_memory(project_id=pid, memory_type="fact",
                        title="Remote rule A", content="Remote access is enabled.")
    b = db.write_memory(project_id=pid, memory_type="fact",
                        title="Remote rule B", content="Remote access is disabled.")
    service.stamp_memory(a["id"], [evidence["id"]], claim_subject="remote access",
                         claim_predicate="state", claim_object="enabled")
    return db, pid, service, source, evidence, b


def test_stamp_and_conflict_detection_rollback_together(tmp_path, monkeypatch):
    db, pid, service, source, evidence, b = _atomic_conflict_fixture(tmp_path)
    original = service._detect_conflicts_in_transaction

    def stamp():
        return service.stamp_memory(b["id"], [evidence["id"]],
                                    claim_subject="remote access",
                                    claim_predicate="state", claim_object="disabled")

    def fail_after_detection(*args, **kwargs):
        assert db.conn.in_transaction
        assert len(service.get_memory_steelprint(b["id"])["evidence"]) == 1
        assert original(*args, **kwargs)
        assert db.conn.execute("SELECT COUNT(*) FROM memory_conflicts").fetchone()[0] == 1
        raise RuntimeError("Synthetic failure after conflict insertion")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_detect_conflicts_in_transaction", fail_after_detection)
        with pytest.raises(RuntimeError, match="Synthetic failure"):
            stamp()
    assert not db.conn.in_transaction
    assert not service.get_memory_steelprint(b["id"])["evidence"]
    assert db.conn.execute("SELECT COUNT(*) FROM memory_steelprints").fetchone()[0] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM memory_conflicts").fetchone()[0] == 0
    assert stamp()["conflicts"]
    assert len(service.list_conflicts(pid)) == 1
    assert not db.conn.execute("PRAGMA foreign_key_check").fetchall()
    db.close()


def test_standalone_conflict_scan_rolls_back_partial_insert(tmp_path, monkeypatch):
    db, pid, service, source, evidence, b = _atomic_conflict_fixture(tmp_path)
    service.stamp_memory(b["id"], [evidence["id"]], claim_subject="remote access",
                         claim_predicate="state", claim_object="disabled")
    candidates = service._live_conflict_candidates(pid)
    assert candidates
    with db.conn:
        db.conn.execute("DELETE FROM memory_conflicts")

    def broken_scan(*args, **kwargs):
        yield candidates[0]
        assert db.conn.execute("SELECT COUNT(*) FROM memory_conflicts").fetchone()[0] == 1
        raise RuntimeError("Synthetic partial scan")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_live_conflict_candidates", broken_scan)
        with pytest.raises(RuntimeError, match="Synthetic partial scan"):
            service.detect_conflicts(pid)
    assert not db.conn.in_transaction
    assert db.conn.execute("SELECT COUNT(*) FROM memory_conflicts").fetchone()[0] == 0
    assert service.detect_conflicts(pid)
    assert len(service.list_conflicts(pid)) == 1
    db.close()


@pytest.mark.parametrize("operation", ["stamp", "detect", "resolve"])
def test_conflict_writes_preserve_host_transaction(tmp_path, operation):
    db, pid, service, source, evidence, b = _atomic_conflict_fixture(tmp_path)
    service.stamp_memory(b["id"], [evidence["id"]], claim_subject="remote access",
                         claim_predicate="state", claim_object="disabled")
    conflict = service.list_conflicts(pid)[0]
    db.conn.execute("BEGIN")
    db.conn.execute("UPDATE provenance_sources SET title=? WHERE id=?",
                    ("Synthetic pending change", source["id"]))
    with pytest.raises(ValueError, match="requires its own transaction"):
        if operation == "stamp":
            service.stamp_memory(b["id"], [evidence["id"]], claim_subject="other",
                                 claim_predicate="state", claim_object="enabled")
        elif operation == "detect":
            service.detect_conflicts(pid)
        else:
            service.resolve_conflict(conflict["id"])
    assert db.conn.in_transaction
    assert service.get_source(source["id"])["title"] == "Synthetic pending change"
    assert len(service.get_memory_steelprint(b["id"])["evidence"]) == 1
    assert service.list_conflicts(pid)[0]["id"] == conflict["id"]
    db.conn.rollback()
    assert service.get_source(source["id"])["title"] == source["title"]
    assert service.resolve_conflict(conflict["id"])["status"] == "resolved"
    db.close()


def test_same_revision_new_stamp_pair_requires_independent_review(tmp_path):
    db, pid, service, source, evidence, b = _atomic_conflict_fixture(tmp_path)
    first_span = service.add_evidence(source["id"], "Remote access is disabled.")
    second_span = service.add_evidence(source["id"], "Remote access is disabled by policy.")
    def stamp(span):
        return service.stamp_memory(b["id"], [span["id"]],
            claim_subject="remote access", claim_predicate="state", claim_object="disabled")
    stamp(first_span)
    first = service.list_conflicts(pid)[0]
    assert first["stamp_id_a"] and first["stamp_id_b"]
    service.resolve_conflict(first["id"])
    assert not service.list_conflicts(pid)
    stamp(second_span)
    current = service.list_conflicts(pid)
    assert len(current) == 1 and current[0]["id"] != first["id"]
    assert service._conflict_key(current[0]) != service._conflict_key(first)
    assert service._evidence_conflict_score(pid, [first_span["id"]]) == 0
    assert service._evidence_conflict_score(pid, [second_span["id"]]) == 0.9
    assert service._evidence_conflict_score(pid, [evidence["id"]]) == 0.9
    service.detect_conflicts(pid)
    assert service.list_conflicts(pid)[0]["id"] == current[0]["id"]
    assert service.list_conflicts(pid, status="resolved")[0]["id"] == first["id"]
    with db.conn:
        db.conn.execute("UPDATE evidence_spans SET quoted_text=? WHERE id=?",
                        ("Damaged synthetic span", second_span["id"]))
    assert not service.list_conflicts(pid)
    assert service._evidence_conflict_score(pid, [evidence["id"]]) == 0
    db.close()


def test_versioned_conflict_migration_preserves_review_without_inheriting_it(tmp_path):
    db, pid, service, source, evidence, b = _atomic_conflict_fixture(tmp_path)
    other = service.add_evidence(source["id"], "Remote access is disabled.")
    service.stamp_memory(b["id"], [other["id"]], claim_subject="remote access",
                         claim_predicate="state", claim_object="disabled")
    old = service.list_conflicts(pid)[0]
    service.resolve_conflict(old["id"], status="dismissed")
    db_path = db.db_path
    with db.conn:
        sql = db.conn.execute("SELECT sql FROM sqlite_master WHERE name='memory_conflicts'").fetchone()[0]
        columns = ("stamp_id_a", "stamp_id_b")
        sql = "\n".join(line for line in sql.splitlines()
                        if not any(line.strip().startswith(c + " ") for c in columns))
        sql = sql.replace(", stamp_id_a, stamp_id_b)", ")")
        fields = ", ".join(row["name"] for row in db.conn.execute("PRAGMA table_info(memory_conflicts)")
                           if row["name"] not in columns)
        db.conn.execute("ALTER TABLE memory_conflicts RENAME TO old_memory_conflicts")
        db.conn.execute(sql)
        db.conn.execute(f"INSERT INTO memory_conflicts ({fields}) SELECT {fields} FROM old_memory_conflicts")
        db.conn.execute("DROP TABLE old_memory_conflicts")
    db.close()
    db = MemoryDB(db_path)
    service = MemorySteelprint(db)
    legacy = service.list_conflicts(pid, status="legacy")
    assert len(legacy) == 1 and legacy[0]["id"] == old["id"]
    assert legacy[0]["status"] == "dismissed"
    current = service.list_conflicts(pid)
    assert len(current) == 1 and current[0]["id"] != old["id"]
    assert current[0]["stamp_id_a"] and current[0]["stamp_id_b"]
    assert service._evidence_conflict_score(pid, [other["id"]]) == 0.9
    current_id = current[0]["id"]
    assert not db.conn.execute("PRAGMA foreign_key_check").fetchall()
    db.close()
    db = MemoryDB(db_path)
    service = MemorySteelprint(db)
    assert service.list_conflicts(pid)[0]["id"] == current_id
    assert len(service.list_conflicts(pid, status="legacy")) == 1
    db.close()


@pytest.mark.parametrize("operation", ["source", "duplicate_source", "evidence", "evaluate"])
def test_ingestion_and_evaluation_preserve_host_transaction(tmp_path, operation):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    db.conn.execute("BEGIN")
    db.conn.execute("UPDATE provenance_sources SET title=? WHERE id=?",
                    ("Synthetic pending title", source["id"]))
    with pytest.raises(ValueError, match="requires its own transaction"):
        if operation == "source":
            service.register_source(pid, "synthetic://new")
        elif operation == "duplicate_source":
            service.register_source(pid, source["uri"], version=source["version"],
                                    content_hash=source["content_hash"])
        elif operation == "evidence":
            service.add_evidence(source["id"], "Synthetic evidence")
        else:
            service.evaluate(pid, "Synthetic evaluation", [])
    assert db.conn.in_transaction
    assert service.get_source(source["id"])["title"] == "Synthetic pending title"
    db.conn.rollback()
    assert service.get_source(source["id"])["title"] == source["title"]
    assert db.conn.execute("SELECT COUNT(*) FROM provenance_sources").fetchone()[0] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 1
    assert not service.list_evaluations(pid)
    db.close()


@pytest.mark.parametrize("operation", ["source", "evidence"])
def test_ingestion_rolls_back_if_result_read_fails(tmp_path, monkeypatch, operation):
    db, project, service, source, evidence = _setup(tmp_path)
    def fail(*args, **kwargs):
        assert db.conn.in_transaction
        raise RuntimeError("Synthetic result read failure")
    with monkeypatch.context() as patch:
        if operation == "source":
            patch.setattr(service, "get_source", fail)
            with pytest.raises(RuntimeError, match="Synthetic result"):
                service.register_source(project["id"], "synthetic://new")
        else:
            patch.setattr(service, "get_evidence", fail)
            with pytest.raises(RuntimeError, match="Synthetic result"):
                service.add_evidence(source["id"], "Synthetic new evidence")
    assert not db.conn.in_transaction
    assert db.conn.execute("SELECT COUNT(*) FROM provenance_sources").fetchone()[0] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 1
    assert service.register_source(project["id"], "synthetic://new")["id"]
    assert service.add_evidence(source["id"], "Synthetic new evidence")["id"]
    db.close()


def test_evaluation_rolls_back_all_cases_on_final_insert_failure(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    pid = project["id"]
    text = evidence["quoted_text"]
    cases = [{"id": str(i), "answer": text,
              "claims": [{"text": text, "evidence_ids": [evidence["id"]]}]}
             for i in range(2)]
    service.verify_answer(pid, "Existing answer?", text)
    tables = ("grounded_answers", "answer_claims", "answer_citations",
              "hallucination_evaluations")
    def counts():
        return tuple(db.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                     for t in tables)
    before = counts()
    with db.conn:
        db.conn.execute("""CREATE TRIGGER synthetic_eval_failure
            BEFORE INSERT ON hallucination_evaluations
            BEGIN SELECT RAISE(ABORT, 'synthetic evaluation failure'); END""")
    with pytest.raises(Exception, match="synthetic evaluation failure"):
        service.evaluate(pid, "Synthetic batch", cases)
    assert not db.conn.in_transaction
    assert counts() == before
    with db.conn:
        db.conn.execute("DROP TRIGGER synthetic_eval_failure")
    result = service.evaluate(pid, "Synthetic batch", cases)
    assert result["metrics"]["cases"] == 2
    assert result["metrics"]["decision_accuracy"] == 1.0
    assert counts() == tuple(a + b for a, b in zip(before, (2, 2, 2, 1)))
    assert not db.conn.execute("PRAGMA foreign_key_check").fetchall()
    db.close()


@pytest.mark.parametrize("fields", [
    {"content_hash": "not-a-digest"},
    {"content_hash": "A" * 64},
    {"content_hash": b"a" * 64},
    {"content": b"synthetic bytes"},
    {"uri": b"synthetic://binary"},
    {"version": b"binary version"},
])
def test_source_ingestion_rejects_invalid_integrity_metadata(tmp_path, fields):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        args = {"uri": "synthetic://new", "content": "Synthetic content"}
        args.update(fields)
        with pytest.raises(ValueError, match="Source content|Invalid source metadata"):
            service.register_source(project["id"], **args)
        assert not db.conn.in_transaction
        assert db.conn.execute("SELECT COUNT(*) FROM provenance_sources").fetchone()[0] == 1
        # A valid explicit digest and duplicate identity still work.
        same = service.register_source(project["id"], source["uri"],
                                       version=source["version"],
                                       content_hash=source["content_hash"])
        assert same["id"] == source["id"]
    finally:
        db.close()


@pytest.mark.parametrize("fields", [
    {"quoted_text": b"synthetic bytes"},
    {"locator": b"binary locator"},
    {"quoted_text": "   "},
])
def test_evidence_ingestion_rejects_invalid_integrity_metadata(tmp_path, fields):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        args = {"quoted_text": "Synthetic quote", "locator": "p. 2"}
        args.update(fields)
        with pytest.raises(ValueError, match="must be text|cannot be empty"):
            service.add_evidence(source["id"], **args)
        assert not db.conn.in_transaction
        assert db.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 1
        valid = service.add_evidence(source["id"], "  Synthetic quote  ", locator="p. 2")
        assert valid["quoted_text"] == "Synthetic quote"
        assert service._project_evidence(project["id"], valid["id"])
    finally:
        db.close()


def test_evidence_ingestion_rejects_damaged_legacy_source_without_deletion(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        with db.conn:
            db.conn.execute("UPDATE provenance_sources SET content_hash=? WHERE id=?",
                            ("not-a-digest", source["id"]))
        with pytest.raises(ValueError, match="Invalid source metadata"):
            service.add_evidence(source["id"], "Synthetic new evidence")
        assert not db.conn.in_transaction
        assert db.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 1
        assert service.get_source(source["id"])["content_hash"] == "not-a-digest"
        assert not service._project_evidence(project["id"], evidence["id"])
        with db.conn:
            db.conn.execute("UPDATE provenance_sources SET content_hash=? WHERE id=?",
                            (source["content_hash"], source["id"]))
        assert service.add_evidence(source["id"], "Synthetic new evidence")["id"]
        assert service._project_evidence(project["id"], evidence["id"])
    finally:
        db.close()


@pytest.mark.parametrize("claim", [
    "The synthetic rate is 0.5%.",
    "The synthetic sensor reports -1.25 degrees.",
    "The synthetic threshold is 1.2e-3 units.",
    "The synthetic protocol uses version 1.2.3.",
    "合成传感器的读数为3.14。",
])
def test_numeric_sentence_boundaries_preserve_supported_claim(tmp_path, claim):
    db, project, service, source, _ = _setup(tmp_path)
    try:
        evidence = service.add_evidence(source["id"], claim)
        result = service.verify_answer(
            project["id"], "Synthetic question?", claim,
            claims=[{"text": claim, "evidence_ids": [evidence["id"]]}],
            policy="strict",
        )
        assert result["status"] == "grounded"
        assert result["citation_coverage"] == 1.0
        assert len(result["claims"]) == 1
        assert result["claims"][0]["support_score"] == 0.8
    finally:
        db.close()


@pytest.mark.parametrize("first, second", [
    ("The synthetic rate is 0.5%.", "A second synthetic assertion is unverified."),
    ("合成传感器的读数为3.14。", "第二条陈述没有证据。"),
    ("The synthetic protocol uses version 1.2.3.", "Another assertion is unverified."),
])
def test_numeric_sentence_boundaries_do_not_hide_uncited_claim(tmp_path, first, second):
    db, project, service, source, _ = _setup(tmp_path)
    try:
        evidence = service.add_evidence(source["id"], first)
        result = service.verify_answer(
            project["id"], "Synthetic question?", first + " " + second,
            claims=[{"text": first, "evidence_ids": [evidence["id"]]}],
            policy="strict",
        )
        assert result["status"] == "refused"
        assert result["citation_coverage"] == 0.5
        assert [claim["text"] for claim in result["claims"]] == [first, second]
        assert result["claims"][1]["status"] == "unsupported"
    finally:
        db.close()


def test_decimal_sentence_coverage_does_not_weaken_numeric_support(tmp_path):
    db, project, service, source, _ = _setup(tmp_path)
    try:
        claim = "The synthetic rate is 0.5%."
        wrong = service.add_evidence(source["id"], "The synthetic rate is 0.6%.")
        result = service.verify_answer(
            project["id"], "Synthetic question?", claim,
            claims=[{"text": claim, "evidence_ids": [wrong["id"]]}],
            policy="strict",
        )
        assert len(result["claims"]) == 1
        assert result["status"] == "refused"
        assert result["claims"][0]["support_score"] == 0.0
    finally:
        db.close()

@pytest.mark.parametrize("claim, quote", [
    ("The synthetic input is 5 and output is 9.",
     "The synthetic input is 9 and output is 5."),
    ("The synthetic input is 5 and output is 5.",
     "The synthetic input is 5 and output is 9."),
    ("The synthetic input is -1.25 and output is 2.5.",
     "The synthetic input is 2.5 and output is -1.25."),
    ("合成输入为3.14，输出为2.71。",
     "合成输入为2.71，输出为3.14。"),
])
def test_quantitative_evidence_cannot_reorder_or_reuse_literals(tmp_path, claim, quote):
    db, project, service, source, _ = _setup(tmp_path)
    try:
        wrong = service.add_evidence(source["id"], quote)
        good = service.add_evidence(source["id"], claim)
        def verify(ids):
            return service.verify_answer(
                project["id"], "Synthetic quantitative claim?", claim,
                claims=[{"text": claim, "evidence_ids": ids}], policy="strict",
            )
        rejected = verify([wrong["id"]])
        assert rejected["status"] == "refused"
        assert rejected["claims"][0]["support_score"] == 0.0
        assert rejected["claims"][0]["status"] == "weak"
        assert rejected["citation_coverage"] == 1.0
        accepted = verify([wrong["id"], good["id"]])
        assert accepted["status"] == "grounded"
        assert accepted["claims"][0]["support_score"] == 0.8
    finally:
        db.close()


def test_quantitative_evidence_allows_additional_ordered_context(tmp_path):
    db, project, service, source, _ = _setup(tmp_path)
    try:
        claim = "The synthetic input is 5 and output is 9."
        quote = "Trial 17: The synthetic input is 5 and output is 9 after 2 seconds."
        evidence = service.add_evidence(source["id"], quote)
        result = service.verify_answer(
            project["id"], "Synthetic quantitative claim?", claim,
            claims=[{"text": claim, "evidence_ids": [evidence["id"]]}], policy="strict",
        )
        assert result["status"] == "grounded"
        assert result["claims"][0]["support_score"] == 0.8
    finally:
        db.close()


@pytest.mark.parametrize("claim, quote, expected_status, expected_claim_status", [
    ("The synthetic input is 5.",
     "The synthetic input is 5. No moonlight.", "grounded", "supported"),
    ("The synthetic input is 5.",
     "No moonlight. The synthetic input is 5.", "grounded", "supported"),
    ("The synthetic input is 5 and output is 9.",
     "The synthetic input is 5. An unrelated sensor reads 9.", "refused", "weak"),
    ("The synthetic input is 5.",
     "The synthetic input is 5. The synthetic input is not 5.", "refused", "contradicted"),
    ("合成输入为3.14。",
     "合成输入为3.14。没有月光。", "grounded", "supported"),
])
def test_lexical_grounding_is_sentence_scoped(
    tmp_path, claim, quote, expected_status, expected_claim_status,
):
    db, project, service, source, _ = _setup(tmp_path)
    try:
        evidence = service.add_evidence(source["id"], quote)
        result = service.verify_answer(
            project["id"], "Synthetic claim?", claim,
            claims=[{"text": claim, "evidence_ids": [evidence["id"]]}],
            policy="strict",
        )
        assert result["status"] == expected_status
        verified = result["claims"][0]
        assert verified["status"] == expected_claim_status
        assert result["citation_coverage"] == 1.0
        if expected_claim_status == "supported":
            assert verified["support_score"] == 0.8
            assert verified["contradiction_score"] == 0.0
        elif expected_claim_status == "weak":
            assert verified["support_score"] == 0.0
        else:
            assert verified["support_score"] == 0.8
            assert verified["contradiction_score"] >= 0.25
        assert service.get_evidence(evidence["id"])["quoted_text"] == quote
    finally:
        db.close()


@pytest.mark.parametrize("location", [
    {"page_number": True}, {"paragraph_number": 1.5},
    {"line_start": "3"}, {"line_end": -1},
    {"char_end": 2**63}, {"section_title": b"invalid"},
    {"section_title": None}, {"line_start": 4, "line_end": 3},
    {"char_start": 4, "char_end": 3},
])
def test_location_ingestion_rejects_invalid_values_before_sqlite(tmp_path, location):
    db, project, service, source, _ = _setup(tmp_path)
    try:
        before = db.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0]
        with pytest.raises(ValueError, match="location|section title"):
            service.add_evidence(source["id"], "Synthetic invalid location", **location)
        assert db.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == before
        assert not db.conn.in_transaction
        valid = service.add_evidence(source["id"], "Synthetic valid location",
                                     page_number=0, paragraph_number=None,
                                     section_title="Synthetic section",
                                     line_start=0, line_end=0,
                                     char_start=0, char_end=2**63 - 1)
        assert valid["page_number"] == 0
        assert valid["paragraph_number"] is None
        assert valid["char_end"] == 2**63 - 1
    finally:
        db.close()


@pytest.mark.parametrize("fields", [
    {"page_number": 1.5}, {"char_end": -1}, {"section_title": b"invalid"},
    {"line_start": 4, "line_end": 3}, {"char_start": 4, "char_end": 3},
])
def test_invalid_stored_location_is_unusable_without_erasing_history(tmp_path, fields):
    from memory_server.cognitive_store import CognitiveStore

    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid, eid = project["id"], evidence["id"]
        memory = db.write_memory(project_id=pid, memory_type="fact",
                                 title="Synthetic memory", content=evidence["quoted_text"])
        mid = memory["id"]
        stamp = service.stamp_memory(mid, [eid])["evidence"][0]
        assert "char_start" not in stamp and "char_end" not in stamp
        store = CognitiveStore(db)
        asset = store.put(pid, "synthetic-location", "method",
                          evidence["quoted_text"], "Synthetic rationale", ["steelprint:" + eid])
        ref = "cognitive:{asset_id}@{revision}:{digest}".format(**asset)

        def exact():
            return store.recall_revision(pid, ref)["asset"]["evidence_details"][0]

        def verify():
            return service.verify_answer(
                pid, "Synthetic question?", evidence["quoted_text"],
                claims=[{"text": evidence["quoted_text"], "evidence_ids": [eid]}],
                policy="strict",
            )

        assert exact()["status"] == "registered_local_span"
        assert "page_number" not in exact() and "location" not in exact()
        assert verify()["status"] == "grounded"
        assignments = ", ".join(key + "=?" for key in fields)
        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET " + assignments + " WHERE id=?",
                            (*fields.values(), eid))
        assert exact() == {"reference": "steelprint:" + eid, "status": "integrity_mismatch"}
        assert store.recall(pid, "synthetic-location")["context"][0]["evidence_details"] == [exact()]
        assert service.get_memory_steelprint(mid)["evidence"] == []
        with pytest.raises(ValueError, match="Evidence unavailable"):
            service.stamp_memory(mid, [eid])
        assert not db.conn.in_transaction
        refused = verify()
        assert refused["status"] == "refused"
        assert refused["citation_coverage"] == 0.0
        assert refused["claims"][0]["support_score"] == 0.0
        assert db.conn.execute("SELECT COUNT(*) FROM memory_steelprints WHERE memory_id=?",
                               (mid,)).fetchone()[0] == 1
        assert service.get_evidence(eid)["quoted_text"] == evidence["quoted_text"]

        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET " + assignments + " WHERE id=?",
                            (*(evidence[key] for key in fields), eid))
        assert exact()["status"] == "registered_local_span"
        assert service.get_memory_steelprint(mid)["evidence"][0]["id"] == stamp["id"]
        assert verify()["status"] == "grounded"
        assert not db.conn.in_transaction
    finally:
        db.close()


@pytest.mark.parametrize("table, field, changed", [
    ("provenance_sources", "content_hash", "a" * 64),
    ("provenance_sources", "uri", "file:///synthetic/replacement.pdf"),
    ("provenance_sources", "version", "2.0"),
    ("evidence_spans", "locator", "synthetic replacement"),
    ("evidence_spans", "page_number", 8),
    ("evidence_spans", "section_title", "Synthetic replacement"),
    ("evidence_spans", "char_start", 1),
])
def test_new_stamp_binds_valid_provenance_and_location(tmp_path, table, field, changed):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid, eid = project["id"], evidence["id"]
        memory = db.write_memory(project_id=pid, memory_type="fact",
                                 title="Synthetic memory", content=evidence["quoted_text"])
        mid = memory["id"]
        stamp = service.stamp_memory(mid, [eid])["evidence"][0]
        other = service.add_evidence(source["id"], "Synthetic additional evidence.")
        original = source if table == "provenance_sources" else evidence
        original_value = db.conn.execute(
            f"SELECT {field} FROM {table} WHERE id=?", (original["id"],)
        ).fetchone()[0]
        assert original_value != changed
        with db.conn:
            db.conn.execute(f"UPDATE {table} SET {field}=? WHERE id=?",
                            (changed, original["id"]))
        # The span remains structurally valid; its historical stamp does not.
        assert service._project_evidence(pid, eid)
        assert service.get_memory_steelprint(mid)["evidence"] == []
        with pytest.raises(ValueError, match="Existing stamp"):
            service.stamp_memory(mid, [other["id"], eid])
        assert not db.conn.in_transaction
        assert db.conn.execute("SELECT COUNT(*) FROM memory_steelprints WHERE memory_id=?",
                               (mid,)).fetchone()[0] == 1
        with db.conn:
            db.conn.execute(f"UPDATE {table} SET {field}=? WHERE id=?",
                            (original_value, original["id"]))
        restored = service.stamp_memory(mid, [eid])["evidence"][0]
        assert restored["id"] == stamp["id"]
        assert restored["steelprint_hash"] == stamp["steelprint_hash"]
        assert "char_start" not in restored and "source_content_hash" not in restored
    finally:
        db.close()


def test_revision_bound_legacy_stamp_remains_readable_without_rebinding(tmp_path):
    from memory_server.steelprint import _stamp_digest

    db, project, service, source, evidence = _setup(tmp_path)
    try:
        memory = db.write_memory(project_id=project["id"], memory_type="fact",
                                 title="Synthetic memory", content=evidence["quoted_text"])
        mid, eid = memory["id"], evidence["id"]
        stamp = service.stamp_memory(mid, [eid])["evidence"][0]
        legacy = _stamp_digest(mid, memory["steelprint_revision"], memory["content"],
                               eid, evidence["content_hash"], "", "", "", "supports")
        assert stamp["steelprint_hash"] != legacy
        with db.conn:
            db.conn.execute("UPDATE memory_steelprints SET steelprint_hash=? WHERE id=?",
                            (legacy, stamp["id"]))
        restored = service.stamp_memory(mid, [eid])["evidence"][0]
        assert restored["id"] == stamp["id"]
        assert restored["steelprint_hash"] == legacy
    finally:
        db.close()


def test_strict_confidence_cannot_be_inflated_by_unrelated_claim_metadata(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        text = "The synthetic sensor reads 5."
        weak_source = service.register_source(
            pid, "synthetic://low-trust", content=text, trust_score=0.35)
        weak = service.add_evidence(weak_source["id"], text)
        claim = {"text": text, "evidence_ids": [weak["id"]]}
        unrelated = {"text": evidence["quoted_text"], "evidence_ids": [evidence["id"]]}
        baseline = service.verify_answer(pid, "Sensor?", text, claims=[claim])
        padded = service.verify_answer(
            pid, "Sensor?", text, claims=[unrelated, claim, unrelated, unrelated])
        assert baseline["claims"][0]["status"] == "supported"
        assert baseline["confidence"] == 0.6425
        assert baseline["status"] == padded["status"] == "refused"
        assert baseline["confidence"] == padded["confidence"]
        assert padded["verification"]["factual_claims"] == 1
        assert [c["text"] for c in padded["claims"]] == [text]
        assert padded["claims"][0]["evidence_ids"] == [weak["id"]]
    finally:
        db.close()


def test_strict_duplicate_metadata_does_not_reweight_answer_sentences(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        text = "The synthetic sensor reads 5."
        weak_source = service.register_source(
            pid, "synthetic://low-trust", content=text, trust_score=0.35)
        weak = service.add_evidence(weak_source["id"], text)
        low = {"text": text, "evidence_ids": [weak["id"]]}
        high = {"text": evidence["quoted_text"], "evidence_ids": [evidence["id"]]}
        answer = text + " " + high["text"]
        baseline = service.verify_answer(
            pid, "Synthetic?", answer, claims=[low, high], min_confidence=0.8)
        padded = service.verify_answer(
            pid, "Synthetic?", answer, claims=[high, high, high, low],
            min_confidence=0.8)
        assert baseline["status"] == padded["status"] == "refused"
        assert baseline["confidence"] == padded["confidence"] == round(0.45 + 0.55 * ((0.35 + 0.8) / 2), 4)
        assert padded["verification"]["factual_claims"] == 2
        assert [c["text"] for c in padded["claims"]] == [text, high["text"]]
        assert [c["sentence_index"] for c in padded["claims"]] == [0, 1]
    finally:
        db.close()


def test_strict_duplicate_metadata_keeps_opposing_citations(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        text = evidence["quoted_text"]
        opposing = service.add_evidence(
            source["id"], "The API does not require authentication for every request.")
        claims = [{"text": text, "evidence_ids": [evidence["id"]]},
                  {"text": text, "evidence_ids": [opposing["id"]]}]
        result = service.verify_answer(pid, "Authentication?", text, claims=claims)
        assert result["status"] == "refused"
        assert len(result["claims"]) == 1
        assert result["claims"][0]["status"] == "contradicted"
        assert result["claims"][0]["evidence_ids"] == [evidence["id"], opposing["id"]]
        assert result["verification"]["factual_claims"] == 1
    finally:
        db.close()


@pytest.mark.parametrize("answer", ["", "   ", "..."])
def test_strict_empty_answer_never_counts_as_grounded(tmp_path, answer):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        for claims in (None, [{"text": evidence["quoted_text"],
                               "evidence_ids": [evidence["id"]]}]):
            result = service.verify_answer(
                pid, "Synthetic?", answer, claims=claims,
                min_coverage=0.0, min_confidence=0.0)
            assert result["status"] == "refused"
            assert not result["allowed"]
            assert result["confidence"] == result["citation_coverage"] == 0.0
            assert result["claims"] == []
            assert result["verification"]["mean_support"] == 0.0
    finally:
        db.close()


def test_strict_claim_mapping_does_not_casefold_unit_symbols(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        quote = "The synthetic output is 5 mW."
        span = service.add_evidence(source["id"], quote)
        result = service.verify_answer(
            pid, "Output?", "The synthetic output is 5 MW.",
            claims=[{"text": quote, "evidence_ids": [span["id"]]}])
        assert result["status"] == "refused"
        assert result["claims"][0]["text"] == "The synthetic output is 5 MW."
        assert result["claims"][0]["evidence_ids"] == []
        assert result["citation_coverage"] == 0.0
    finally:
        db.close()


def test_strict_repeated_answer_sentences_cannot_inflate_confidence(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        low = "The synthetic sensor reads 5."
        low_source = service.register_source(
            pid, "synthetic://repeat-low-trust", content=low, trust_score=0.35)
        low_span = service.add_evidence(low_source["id"], low)
        high = evidence["quoted_text"]
        claims = [{"text": low, "evidence_ids": [low_span["id"]]},
                  {"text": high, "evidence_ids": [evidence["id"]]}]
        baseline = service.verify_answer(pid, "Synthetic?", low + " " + high,
                                         claims=claims, min_confidence=0.8)
        repeated = service.verify_answer(
            pid, "Synthetic?", " ".join([low, high, high, high, high]),
            claims=claims, min_confidence=0.8)
        assert baseline["status"] == repeated["status"] == "refused"
        assert baseline["confidence"] == repeated["confidence"] == round(0.45 + 0.55 * ((0.35 + 0.8) / 2), 4)
        assert repeated["verification"]["factual_claims"] == 5
        assert repeated["verification"]["score_factual_claims"] == 2
        assert repeated["verification"]["score_cited_claims"] == 2
        assert [c["sentence_index"] for c in repeated["claims"]] == list(range(5))
        assert len(repeated["claims"]) == 5
        assert db.conn.execute(
            "SELECT COUNT(*) FROM answer_claims WHERE answer_id=?",
            (repeated["answer_id"],)).fetchone()[0] == 5
    finally:
        db.close()


def test_strict_repeated_answer_sentences_cannot_inflate_coverage(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        high = evidence["quoted_text"]
        missing = "A synthetic sensor reads 9."
        claims = [{"text": high, "evidence_ids": [evidence["id"]]}]
        result = service.verify_answer(
            pid, "Synthetic?", " ".join([high, high, missing, high]),
            claims=claims)
        assert result["status"] == "refused"
        assert result["citation_coverage"] == 0.5
        assert result["verification"]["factual_claims"] == 4
        assert result["verification"]["cited_claims"] == 3
        assert result["verification"]["score_factual_claims"] == 2
        assert result["verification"]["score_cited_claims"] == 1
        assert result["verification"]["unsupported_claims"] == 1
    finally:
        db.close()


def test_strict_distinct_scoring_preserves_case_and_collapses_whitespace(tmp_path):
    db, project, service, source, evidence = _setup(tmp_path)
    try:
        pid = project["id"]
        lower = "The synthetic output is 5 mW."
        upper = "The synthetic output is 5 MW."
        span = service.add_evidence(source["id"], lower)
        result = service.verify_answer(
            pid, "Output?", lower + " " + lower.replace(" ", "  ") + " " + upper,
            claims=[{"text": lower, "evidence_ids": [span["id"]]}])
        assert result["status"] == "refused"
        assert result["citation_coverage"] == 0.5
        assert result["verification"]["factual_claims"] == 3
        assert result["verification"]["score_factual_claims"] == 2
        assert result["verification"]["score_cited_claims"] == 1
        assert not result["claims"][-1]["evidence_ids"]
    finally:
        db.close()
