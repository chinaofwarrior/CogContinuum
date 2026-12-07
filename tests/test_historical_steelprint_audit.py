"""Historical Steelprint audits use synthetic, explicitly provided bodies."""

import pytest

from memory_server.db import MemoryDB
from memory_server.steelprint import MemorySteelprint, _hash, _stamp_digest


@pytest.mark.parametrize("mode", ["bound", "revision", "baseline"])
def test_historical_stamp_audit_without_retention(tmp_path, mode):
    db = MemoryDB(str(tmp_path / "historical.db"))
    try:
        p = db.create_project("synthetic-origin")["id"]
        q = db.create_project("synthetic-foreign")["id"]
        steel = MemorySteelprint(db)
        memory = db.write_memory(p, "fact", "Synthetic fact", "Original synthetic content.")
        mid, body = memory["id"], memory["content"]
        rev = memory["steelprint_revision"]
        source = steel.register_source(p, "synthetic://source", content="Synthetic source")
        span = steel.add_evidence(source["id"], "Synthetic quotation", page_number=3)
        item = steel.stamp_memory(mid, [span["id"]], "subject", "relation", "object")["evidence"][0]
        sid = item["id"]
        claim = ("subject", "relation", "object", "supports")
        if mode != "bound":
            digest = (_stamp_digest(mid, rev, body, span["id"], span["content_hash"], *claim)
                      if mode == "revision" else
                      _hash(mid, body, span["id"], span["content_hash"], *claim))
            with db.conn:
                db.conn.execute("UPDATE memory_steelprints SET steelprint_hash=? WHERE id=?",
                                (digest, sid))

        def audit(content=body, project=p, revision=rev, stamp_id=sid):
            return steel.audit_historical_stamp(project, mid, revision, stamp_id,
                                               historical_content=content)

        assert audit()["status"] == "unresolved"  # active stamp is not historical
        assert steel.get_memory_steelprint(mid)["evidence"]
        db.update_memory(mid, content="Revised synthetic content.")
        assert steel.get_memory_steelprint(mid)["evidence"] == []
        expected = "verified_full_provenance" if mode == "bound" else "legacy_digests_only"
        before = tuple(db.conn.execute("SELECT * FROM memory_steelprints WHERE id=?", (sid,)).fetchone())
        changes = db.conn.total_changes
        assert audit() == {"scope": "historical_stamp_not_active", "status": expected,
                           "semantic_validity": "not_assessed"}
        assert audit(content="Wrong synthetic content.")["status"] == "integrity_mismatch"
        assert audit(project=q)["status"] == "unresolved"
        assert audit(revision=rev+1)["status"] == "unresolved"
        assert audit(stamp_id="absent")["status"] == "unresolved"
        with pytest.raises(ValueError, match="Invalid historical stamp"):
            audit(revision=True)
        assert db.conn.total_changes == changes
        assert not db.conn.in_transaction

        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET page_number=4 WHERE id=?", (span["id"],))
        assert audit()["status"] == ("integrity_mismatch" if mode == "bound" else expected)
        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?", (span["id"],))
            db.conn.execute("UPDATE provenance_sources SET project_id=? WHERE id=?", (q, source["id"]))
        assert audit()["status"] == "unresolved"
        with db.conn:
            db.conn.execute("UPDATE provenance_sources SET project_id=? WHERE id=?", (p, source["id"]))
        assert audit()["status"] == expected
        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET quoted_text='Tampered' WHERE id=?", (span["id"],))
        assert audit()["status"] == "integrity_mismatch"
        assert tuple(db.conn.execute("SELECT * FROM memory_steelprints WHERE id=?", (sid,)).fetchone()) == before
        assert steel.get_memory_steelprint(mid)["evidence"] == []
        assert db.get_memory(mid)["content"] == "Revised synthetic content."
    finally:
        db.close()


def test_authorized_detached_historical_snapshot(tmp_path):
    from copy import deepcopy
    from memory_server.steelprint import (
        validate_historical_snapshot, _historical_snapshot_digest,
    )

    db = MemoryDB(str(tmp_path / "snapshot.db"))
    try:
        p = db.create_project("synthetic-origin")["id"]
        q = db.create_project("synthetic-foreign")["id"]
        steel = MemorySteelprint(db)
        memory = db.write_memory(p, "fact", "Synthetic fact", "Original synthetic content.")
        mid, body, rev = memory["id"], memory["content"], memory["steelprint_revision"]
        source = steel.register_source(p, "synthetic://source", content="Synthetic source")
        span = steel.add_evidence(source["id"], "Synthetic quotation", page_number=3)
        item = steel.stamp_memory(mid, [span["id"]], "subject", "relation", "object")["evidence"][0]
        sid = item["id"]
        args = dict(historical_content=body, disclose_evidence=True)

        with pytest.raises(ValueError, match="unavailable"):
            steel.prepare_historical_snapshot(p, mid, rev, sid, **args)
        db.update_memory(mid, content="Revised synthetic content.")
        before = tuple(db.conn.iterdump())
        with pytest.raises(ValueError, match="disclosure"):
            steel.prepare_historical_snapshot(
                p, mid, rev, sid, historical_content=body, disclose_evidence=False)
        with pytest.raises(ValueError, match="unavailable"):
            steel.prepare_historical_snapshot(q, mid, rev, sid, **args)
        with pytest.raises(ValueError, match="full provenance"):
            steel.prepare_historical_snapshot(
                p, mid, rev, sid, historical_content="Wrong body", disclose_evidence=True)

        preview = steel.prepare_historical_snapshot(p, mid, rev, sid, **args)
        assert set(preview) == {"digest", "scope"}
        with pytest.raises(ValueError, match="digest mismatch"):
            steel.export_historical_snapshot(p, mid, rev, sid, expected_digest="0"*64, **args)
        bundle = steel.export_historical_snapshot(
            p, mid, rev, sid, expected_digest=preview["digest"], **args)
        assert bundle["payload"]["content"] == body
        assert bundle["payload"]["evidence"]["quoted_text"] == "Synthetic quotation"
        assert bundle["payload"]["evidence"]["page_number"] == 3
        assert bundle["payload"]["stamp_digest"] == item["steelprint_hash"]
        assert validate_historical_snapshot(bundle, expected_digest=preview["digest"]) == {
            "scope": "detached_history_not_active",
            "status": "verified_full_provenance",
            "semantic_validity": "not_assessed",
        }
        assert tuple(db.conn.iterdump()) == before
        assert not db.conn.in_transaction
        assert steel.get_memory_steelprint(mid)["evidence"] == []

        changed = deepcopy(bundle)
        changed["payload"]["evidence"]["page_number"] = 4
        changed["digest"] = _historical_snapshot_digest(changed["payload"])
        with pytest.raises(ValueError, match="digest mismatch"):
            validate_historical_snapshot(changed, expected_digest=preview["digest"])
        with pytest.raises(ValueError, match="full provenance"):
            validate_historical_snapshot(changed, expected_digest=changed["digest"])
        malformed = deepcopy(bundle)
        malformed["payload"]["revision"] = True
        with pytest.raises(ValueError, match="identity"):
            validate_historical_snapshot(malformed, expected_digest=preview["digest"])

        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET page_number=4 WHERE id=?", (span["id"],))
        with pytest.raises(ValueError, match="full provenance"):
            steel.export_historical_snapshot(
                p, mid, rev, sid, expected_digest=preview["digest"], **args)
        with db.conn:
            db.conn.execute("UPDATE evidence_spans SET page_number=3 WHERE id=?", (span["id"],))
            db.conn.execute("UPDATE memory_steelprints SET steelprint_hash=? WHERE id=?", (
                _stamp_digest(mid, rev, body, span["id"], span["content_hash"],
                              "subject", "relation", "object", "supports"), sid))
        with pytest.raises(ValueError, match="full provenance"):
            steel.prepare_historical_snapshot(p, mid, rev, sid, **args)
        assert steel.audit_historical_stamp(
            p, mid, rev, sid, historical_content=body)["status"] == "legacy_digests_only"
    finally:
        db.close()

    # Verification needs neither the originating database nor an active stamp.
    assert validate_historical_snapshot(
        bundle, expected_digest=preview["digest"])["status"] == "verified_full_provenance"


def test_passport_detached_history_archive(tmp_path):
    from copy import deepcopy
    from memory_server.cognitive_continuity import (
        passport, import_passport, validate_passport, digest,
        recall_imported_historical_snapshot, delete_imported_historical_snapshot,
    )
    from memory_server.cognitive_store import CognitiveStore, CognitiveIntegrityError
    from memory_server.steelprint import _historical_snapshot_digest

    origin = MemoryDB(str(tmp_path / "origin.db"))
    try:
        p = origin.create_project("synthetic-origin")["id"]
        steel = MemorySteelprint(origin)
        mem = origin.write_memory(p, "fact", "Synthetic history", "Original synthetic content.")
        mid, body, rev = mem["id"], mem["content"], mem["steelprint_revision"]
        source = steel.register_source(p, "synthetic://history", content="Synthetic source")
        span = steel.add_evidence(source["id"], "Synthetic quotation", page_number=3)
        stamp = steel.stamp_memory(mid, [span["id"]], "subject", "relation", "object")["evidence"][0]
        origin.update_memory(mid, content="Revised synthetic content.")
        args = dict(historical_content=body, disclose_evidence=True)
        preview = steel.prepare_historical_snapshot(p, mid, rev, stamp["id"], **args)
        snapshot = steel.export_historical_snapshot(
            p, mid, rev, stamp["id"], expected_digest=preview["digest"], **args)
        store = CognitiveStore(origin)
        store.put(p, "method", "method", "Synthetic rule", "Synthetic rationale", ["synthetic-ref"])
        ordinary = passport(store, p, asset_ids=["method"])
        assert "historical_snapshots" not in ordinary["payload"]
        bundle = passport(store, p, asset_ids=["method"], historical_snapshots=[snapshot])
        assert validate_passport(bundle)["historical_snapshots"] == 1
        with pytest.raises(ValueError, match="Duplicate historical snapshot"):
            passport(store, p, asset_ids=[], historical_snapshots=[snapshot, snapshot])
        only_history = passport(store, p, asset_ids=[], historical_snapshots=[snapshot])
    finally:
        origin.close()

    dest = MemoryDB(str(tmp_path / "destination.db"))
    try:
        q = dest.create_project("synthetic-destination")["id"]
        other = dest.create_project("synthetic-other")["id"]
        store = CognitiveStore(dest)
        key = snapshot["digest"]
        before = tuple(dest.conn.iterdump())
        with pytest.raises(ValueError, match="confirmed digest"):
            import_passport(store, q, bundle, expected_digest="0"*64)
        damaged = deepcopy(bundle)
        inner = damaged["payload"]["historical_snapshots"][0]
        inner["payload"]["evidence"]["page_number"] = 4
        inner["digest"] = _historical_snapshot_digest(inner["payload"])
        damaged["digest"] = digest(damaged["payload"])
        with pytest.raises(ValueError, match="full provenance"):
            import_passport(store, q, damaged, expected_digest=damaged["digest"])
        assert tuple(dest.conn.iterdump()) == before
        assert not dest.conn.in_transaction
        result = import_passport(store, q, only_history, expected_digest=only_history["digest"])
        assert result["historical_snapshots_inserted"] == 1 and result["inserted"] == 0
        assert import_passport(store, q, only_history,
                               expected_digest=only_history["digest"])["historical_snapshots_inserted"] == 0
        with pytest.raises(ValueError, match="disclosure"):
            recall_imported_historical_snapshot(store, q, key)
        with pytest.raises(ValueError, match="unavailable"):
            recall_imported_historical_snapshot(store, other, key, disclose=True)
        assert recall_imported_historical_snapshot(store, q, key, disclose=True) == snapshot
        assert passport(store, q, asset_ids=[], historical_snapshots=[
            recall_imported_historical_snapshot(store, q, key, disclose=True)]) == only_history
        assert dest.conn.execute("SELECT COUNT(*) FROM memory_steelprints").fetchone()[0] == 0
        assert dest.conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 0

        # History enters model context only by exact, explicit selection.
        import json
        from memory_server.context_compiler import compile_context, ContextBudgetError
        from memory_server.cognitive_replay import ReplayCase, evaluate_replay
        expected = {
            "snapshot_digest": key, "revision": rev, "content": body,
            "claim": ["subject", "relation", "object", "supports"],
            "scope": "detached_history_not_active",
            "integrity": "verified_full_provenance", "semantic_validity": "not_assessed",
        }
        plain = compile_context(store, q, "synthetic", candidate_limit=0)
        assert body not in plain["serialized_context"]
        before_context = tuple(dest.conn.iterdump())
        with pytest.raises(ValueError, match="disclosure"):
            compile_context(store, q, "synthetic", historical_digests=[key])
        with pytest.raises(ValueError, match="duplicate"):
            compile_context(store, q, "synthetic", historical_digests=[key, key],
                            disclose_history=True)
        with pytest.raises(ValueError, match="unavailable"):
            compile_context(store, other, "synthetic", historical_digests=[key],
                            disclose_history=True)
        for fmt in ("json", "chat_messages"):
            kwargs = dict(candidate_limit=0, historical_digests=[key],
                          disclose_history=True, output_format=fmt)
            compiled = compile_context(store, q, "synthetic", **kwargs)
            data = json.loads(compiled["serialized_context"])
            if fmt == "chat_messages":
                assert data[0]["role"] == "user"
                data = json.loads(data[0]["content"])
            assert data["historical_snapshots"] == [expected]
            assert not data["context"] and not data["constraints"]
            assert data["history_base_schema"] == "cogcontinuum/context/1"
            assert data["schema"] == "cogcontinuum/context/6"
            assert "Synthetic quotation" not in compiled["serialized_context"]
            assert "synthetic://history" not in compiled["serialized_context"]
            assert compile_context(store, q, "synthetic", max_bytes=compiled["bytes"],
                                   **kwargs) == compiled
            with pytest.raises(ContextBudgetError):
                compile_context(store, q, "synthetic", max_bytes=compiled["bytes"] - 1,
                                **kwargs)
            case = ReplayCase("historical-" + fmt, "synthetic", (), (), (),
                              candidate_limit=0, output_format=fmt,
                              historical_digests=(key,), historical_snapshots=(expected,))
            report = evaluate_replay(store, q, [case])
            assert report["passed"] == 1 and report["results"][0]["checks"]["historical_projection_exact"]
            wrong = dict(expected, content="Wrong synthetic content.")
            wrong_case = ReplayCase("wrong-" + fmt, "synthetic", (), (), (),
                                    candidate_limit=0, output_format=fmt,
                                    historical_digests=(key,), historical_snapshots=(wrong,))
            assert evaluate_replay(store, q, [wrong_case])["failed"] == 1
            assert body not in str(report)

            from dataclasses import replace
            from memory_server.cognitive_replay import (
                BehaviorCase, prepare_behavior_pair, evaluate_behavior,
                pin_behavior_plan, compare_pinned_behavior,
            )
            behavior = BehaviorCase(case.case_id, "understanding", "a", "explain", (),
                                    expected_historical_citations=(key,))
            pair = prepare_behavior_pair(
                behavior, "Which synthetic record is historical?",
                (("a", "Historical record"), ("b", "Current record")), case, compiled,
                expected_context_digest=compiled["digest"])
            baseline = json.loads(pair["baseline"]["serialized_messages"])
            inherited = json.loads(pair["inherited"]["serialized_messages"])
            assert inherited[-1] == baseline[0]
            assert key not in pair["baseline"]["serialized_messages"]
            assert key in pair["inherited"]["serialized_messages"]
            assert "historical_citations" in baseline[0]["content"]
            assert "Synthetic quotation" not in pair["inherited"]["serialized_messages"]
            with pytest.raises(ValueError, match="independent verification"):
                prepare_behavior_pair(
                    replace(behavior, expected_historical_citations=("f"*64,)),
                    "Synthetic question", (("a", "One"), ("b", "Two")), case, compiled,
                    expected_context_digest=compiled["digest"])
            answer = dict(case_id=case.case_id, choice="a", decision="explain",
                          citations=[], historical_citations=[key])
            raw = json.dumps(answer)
            checks = evaluate_behavior([behavior], {case.case_id: raw})
            assert checks["passed"] == 1
            assert checks["results"][0]["checks"]["historical_citations_exact"]
            for bad in ([], ["f"*64], [key, key], [True]):
                assert evaluate_behavior([behavior], {
                    case.case_id: json.dumps(dict(answer, historical_citations=bad))
                })["failed"] == 1
            pins = {case.case_id: {arm: pair[arm]["digest"]
                                   for arm in ("baseline", "inherited")}}
            plan = pin_behavior_plan([behavior], pins)
            observations = {
                "baseline": {case.case_id: {"request_digest": pins[case.case_id]["baseline"],
                                            "response": json.dumps(dict(answer, historical_citations=[]))}},
                "inherited": {case.case_id: {"request_digest": pins[case.case_id]["inherited"],
                                             "response": raw}},
            }
            comparison = compare_pinned_behavior(
                [behavior], pins, observations["baseline"], observations["inherited"],
                expected_plan_digest=plan)
            assert comparison["overall"]["metrics"]["answer_decision"]["both_pass"] == 1
            assert comparison["overall"]["metrics"]["citations_exact"]["inherited_only"] == 1
            assert key not in str(comparison) and body not in str(comparison)
            with pytest.raises(ValueError, match="approved digest"):
                compare_pinned_behavior(
                    [replace(behavior, expected_historical_citations=())], pins,
                    observations["baseline"], observations["inherited"],
                    expected_plan_digest=plan)
        assert tuple(dest.conn.iterdump()) == before_context
        assert not dest.conn.in_transaction

        # An existing damaged archive cannot be overwritten by an import.
        with dest.conn:
            dest.conn.execute("UPDATE cognitive_imported_steelprints SET payload='{}' "
                              "WHERE project_id=? AND digest=?", (q, key))
        before = tuple(dest.conn.iterdump())
        with pytest.raises(CognitiveIntegrityError, match="archive integrity"):
            recall_imported_historical_snapshot(store, q, key, disclose=True)
        with pytest.raises(CognitiveIntegrityError, match="archive integrity"):
            compile_context(store, q, "synthetic", historical_digests=[key],
                            disclose_history=True)
        with pytest.raises(ValueError, match="historical snapshot conflict"):
            import_passport(store, q, bundle, expected_digest=bundle["digest"])
        assert tuple(dest.conn.iterdump()) == before  # includes rollback of new cognitive asset
        assert not dest.conn.in_transaction

        with pytest.raises(ValueError, match="deletion"):
            delete_imported_historical_snapshot(store, q, key)
        assert not delete_imported_historical_snapshot(store, other, key, confirm=True)
        assert delete_imported_historical_snapshot(store, q, key, confirm=True)
        assert not delete_imported_historical_snapshot(store, q, key, confirm=True)
        with pytest.raises(ValueError, match="unavailable"):
            recall_imported_historical_snapshot(store, q, key, disclose=True)
        assert import_passport(store, q, bundle,
                               expected_digest=bundle["digest"])["historical_snapshots_inserted"] == 1
        assert passport(store, q, asset_ids=["method"]) == ordinary
        # Independently authorized copy must survive deletion of the first project.
        assert import_passport(store, other, only_history,
                               expected_digest=only_history["digest"])["historical_snapshots_inserted"] == 1
        assert dest.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with dest.conn:
            # create_project creates an empty default wing with a restrictive FK.
            # Remove only that fixture's wing before deleting its parent.
            assert dest.conn.execute("DELETE FROM wings WHERE project_id=?", (q,)).rowcount == 1
            assert dest.conn.execute("DELETE FROM projects WHERE id=?", (q,)).rowcount == 1
        assert dest.conn.execute("SELECT COUNT(*) FROM cognitive_imported_steelprints "
                                 "WHERE project_id=?", (q,)).fetchone()[0] == 0
        assert recall_imported_historical_snapshot(store, other, key, disclose=True) == snapshot
        assert not dest.conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        dest.close()
