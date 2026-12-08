"""Synthetic end-to-end regressions for the local consent entry point."""
import json
import os
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest
from memory_server import passport_cli as cli
from memory_server.cognitive_continuity import passport
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB


@pytest.fixture
def local(tmp_path, monkeypatch, capsys):
    path = tmp_path / "memory.db"
    db = MemoryDB(str(path))
    source = db.create_project("synthetic-source")["id"]
    target = db.create_project("synthetic-target")["id"]
    store = CognitiveStore(db)
    store.put(source, "chosen", "method", "Synthetic first", "Example", ["reference"])
    store.put(source, "chosen", "method", "Synthetic second", "Example", ["reference"], 1)
    store.put(source, "unselected", "method", "Excluded fixture", "Example", ["reference"])
    bundle = passport(store, source, asset_ids=["chosen"])
    db.close()
    # Pytest replaces sys.stdin/stdout between fixture setup and test call.
    # Isolate only the CLI's view of terminal detection, not global streams.
    class TestTerminal:
        stdin = SimpleNamespace(isatty=lambda: True)
        stdout = SimpleNamespace(isatty=lambda: True)

        @property
        def stderr(self):
            return sys.stderr

    monkeypatch.setattr(cli, "sys", TestTerminal())
    return path, source, target, bundle, tmp_path / "transfer.json"


def export_args(local):
    path, source, _, _, output = local
    return ["--db", str(path), "export", "--project-id", source,
            "--asset-id", "chosen", "--file", str(output)]


def import_args(local):
    path, _, target, _, output = local
    return ["--db", str(path), "import", "--project-id", target, "--file", str(output)]


def approve(monkeypatch, action, bundle):
    monkeypatch.setattr("builtins.input", lambda _: action + " " + bundle["digest"])


def test_local_round_trip_and_no_overwrite(local, monkeypatch, capsys):
    path, _, target, bundle, output = local
    approve(monkeypatch, "export", bundle)
    assert cli.main(export_args(local)) == 0
    assert json.loads(output.read_text()) == bundle
    if os.name == "posix":
        assert stat.S_IMODE(output.stat().st_mode) & 0o077 == 0
    preview = capsys.readouterr().out
    assert "Synthetic first" in preview and "Synthetic second" in preview
    assert "Excluded fixture" not in preview
    assert cli.main(export_args(local)) == 2
    approve(monkeypatch, "import", bundle)
    assert cli.main(import_args(local)) == 0
    db = MemoryDB(str(path))
    try:
        assert passport(CognitiveStore(db), target, asset_ids=["chosen"]) == bundle
    finally:
        db.close()
    assert cli.main(import_args(local)) == 0


def test_cancel_and_noninteractive_fail_closed(local, monkeypatch):
    _, _, _, bundle, output = local
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert cli.main(export_args(local)) == 1
    assert not output.exists()
    approve(monkeypatch, "export", bundle)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    assert cli.main(export_args(local)) == 2
    assert not output.exists()


def test_import_cancellation_and_exact_preview_snapshot(local, monkeypatch):
    path, _, target, bundle, output = local
    output.write_text(json.dumps(bundle))
    monkeypatch.setattr("builtins.input", lambda _: "import " + "0" * 64)
    assert cli.main(import_args(local)) == 1
    db = MemoryDB(str(path))
    try:
        with pytest.raises(ValueError):
            passport(CognitiveStore(db), target, asset_ids=["chosen"])
    finally:
        db.close()

    def change_file_after_preview(_):
        output.write_text("{}")
        return "import " + bundle["digest"]

    monkeypatch.setattr("builtins.input", change_file_after_preview)
    assert cli.main(import_args(local)) == 0
    db = MemoryDB(str(path))
    try:
        assert passport(CognitiveStore(db), target, asset_ids=["chosen"]) == bundle
    finally:
        db.close()


def test_export_race_never_overwrites(local, monkeypatch):
    _, _, _, bundle, output = local

    def occupy_destination(_):
        output.write_text("existing")
        return "export " + bundle["digest"]

    monkeypatch.setattr("builtins.input", occupy_destination)
    assert cli.main(export_args(local)) == 2
    assert output.read_text() == "existing"


def test_export_sync_failure_leaves_no_partial_transfer(local, monkeypatch):
    _, _, _, bundle, output = local
    approve(monkeypatch, "export", bundle)

    def fail_sync(_):
        raise OSError("synthetic sync failure")

    monkeypatch.setattr(cli.os, "fsync", fail_sync)
    assert cli.main(export_args(local)) == 2
    assert not output.exists()
    assert not list(output.parent.glob(".passport-*"))


def test_export_publishes_complete_bytes_without_replacing_racing_file(local, monkeypatch):
    _, _, _, bundle, output = local
    approve(monkeypatch, "export", bundle)
    operation = "rename" if os.name == "nt" else "link"
    publish = getattr(cli.os, operation)
    observed = []

    def race(staged, destination):
        assert destination == output
        assert not output.exists()
        assert json.loads(staged.read_text(encoding="utf-8")) == bundle
        if os.name == "posix":
            assert stat.S_IMODE(staged.stat().st_mode) & 0o077 == 0
        observed.append(True)
        output.write_text("racing file", encoding="utf-8")
        publish(staged, destination)

    monkeypatch.setattr(cli.os, operation, race)
    assert cli.main(export_args(local)) == 2
    assert observed == [True]
    assert output.read_text(encoding="utf-8") == "racing file"
    assert not list(output.parent.glob(".passport-*"))


def test_export_unsupported_publication_fails_closed(local, monkeypatch):
    _, _, _, bundle, output = local
    approve(monkeypatch, "export", bundle)
    operation = "rename" if os.name == "nt" else "link"
    observed = []

    def fail_publication(staged, destination):
        assert destination == output
        assert not output.exists()
        assert json.loads(staged.read_text(encoding="utf-8")) == bundle
        observed.append(True)
        raise OSError("synthetic unsupported publication")

    monkeypatch.setattr(cli.os, operation, fail_publication)
    assert cli.main(export_args(local)) == 2
    assert observed == [True]
    assert not output.exists()
    assert not list(output.parent.glob(".passport-*"))


def test_duplicate_keys_and_terminal_controls(local):
    _, _, _, bundle, output = local
    output.write_text('{"digest":"duplicate",' + json.dumps(bundle)[1:])
    assert cli.main(import_args(local)) == 2
    preview = cli._display({"text": "测试\x1b[31m\u202e"})
    assert "测试" in preview
    assert "\x1b" not in preview and "\u202e" not in preview
    assert "\\u202e" in preview


def test_export_uses_reviewed_revision_even_if_source_advances(local, monkeypatch):
    path, source, _, bundle, output = local

    def advance_after_preview(_):
        db = MemoryDB(str(path))
        try:
            CognitiveStore(db).put(source, "chosen", "method", "Newer fixture",
                                   "Example", ["reference"], 2)
        finally:
            db.close()
        return "export " + bundle["digest"]

    monkeypatch.setattr("builtins.input", advance_after_preview)
    assert cli.main(export_args(local)) == 0
    assert json.loads(output.read_text()) == bundle


def test_export_refuses_existing_symlink(local, monkeypatch, tmp_path):
    _, _, _, bundle, output = local
    existing = tmp_path / "existing.txt"
    existing.write_text("untouched")
    try:
        output.symlink_to(existing)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    approve(monkeypatch, "export", bundle)
    assert cli.main(export_args(local)) == 2
    assert existing.read_text() == "untouched"


@pytest.mark.parametrize("action", ["export", "import"])
def test_real_cli_refuses_piped_consent(local, action):
    _, _, _, bundle, output = local
    if action == "import":
        output.write_text(json.dumps(bundle), encoding="utf-8")
    args = export_args(local) if action == "export" else import_args(local)
    result = subprocess.run(
        [sys.executable, "-m", "memory_server.passport_cli", *args],
        input=action + " " + bundle["digest"] + "\n", text=True,
        capture_output=True, timeout=30,
    )
    assert result.returncode == 2
    assert "requires a trusted interactive local terminal" in result.stderr
    assert "Synthetic first" not in result.stdout
    if action == "export":
        assert not output.exists()
    else:
        path, _, target, _, _ = local
        db = MemoryDB(str(path))
        try:
            with pytest.raises(ValueError):
                passport(CognitiveStore(db), target, asset_ids=["chosen"])
        finally:
            db.close()


def test_explicit_evidence_is_previewed_and_requires_exact_consent(local, monkeypatch, capsys):
    from memory_server.steelprint import MemorySteelprint
    path, source, _, _, output = local
    db = MemoryDB(str(path))
    try:
        store = CognitiveStore(db)
        steel = MemorySteelprint(db)
        provenance = steel.register_source(source, "synthetic://cli", content="Synthetic source")
        span = steel.add_evidence(provenance["id"], "Synthetic selected quote")
        store.put(source, "chosen", "method", "Synthetic third", "Example",
                  ["steelprint:" + span["id"]], 2)
        bundle = passport(store, source, asset_ids=["chosen"], evidence_ids=[span["id"]])
    finally:
        db.close()
    args = export_args(local) + ["--evidence-id", span["id"]]
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert cli.main(args) == 1
    assert not output.exists()
    assert "Synthetic selected quote" in capsys.readouterr().out
    approve(monkeypatch, "export", bundle)
    assert cli.main(args) == 0
    assert json.loads(output.read_text()) == bundle


def test_archived_receipt_reexport_requires_fresh_consent(local, monkeypatch, capsys):
    from memory_server.cognitive_continuity import import_passport
    from memory_server.steelprint import MemorySteelprint

    path, source, target, _, output = local
    db = MemoryDB(str(path))
    try:
        store = CognitiveStore(db)
        steel = MemorySteelprint(db)
        provenance = steel.register_source(source, "synthetic://receipt", content="Synthetic source")
        span = steel.add_evidence(provenance["id"], "Synthetic review evidence")
        original = store.put(source, "reviewed", "method", "Synthetic original",
                             "Example", ["reference"])
        exact = lambda i: "cognitive:{asset_id}@{revision}:{digest}".format(**i)
        challenge = store.put(source, "challenge", "counterexample", "Synthetic counterexample",
                              "Example", [exact(original), span["id"]])
        review, = store.prepare_joint_review(source, [(exact(original), exact(challenge))])["reviews"]
        successor, = store.revise_joint_counterexamples(source, [
            dict(target=original, challenger=challenge, statement="Synthetic revised",
                 rationale="Explicit synthetic review", reviewed_evidence=review["eligible_evidence"])])
        bundle = passport(store, source, asset_ids=["reviewed", "challenge"],
                          receipt_successors=[exact(successor)])
        import_passport(store, target, bundle, expected_digest=bundle["digest"])
        receipt_digest = bundle["payload"]["receipts"][0]["digest"]
    finally:
        db.close()
    args = ["--db", str(path), "export", "--project-id", target,
            "--asset-id", "reviewed", "--asset-id", "challenge", "--file", str(output),
            "--imported-receipt-digest", receipt_digest]
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert cli.main(args) == 1
    assert not output.exists()
    preview = capsys.readouterr().out
    assert receipt_digest in preview and source in preview
    assert "Synthetic review evidence" not in preview
    approve(monkeypatch, "export", bundle)
    assert cli.main(args) == 0
    assert json.loads(output.read_text()) == bundle


def test_structured_location_cli_requires_fresh_exact_consent(local, monkeypatch, capsys):
    from memory_server.steelprint import MemorySteelprint
    path, source, _, _, output = local
    db = MemoryDB(str(path))
    try:
        store = CognitiveStore(db)
        steel = MemorySteelprint(db)
        provenance = steel.register_source(source, "synthetic://location-cli", content="Synthetic source")
        span = steel.add_evidence(provenance["id"], "Synthetic selected quote",
                                  page_number=3, section_title="Synthetic selected section")
        store.put(source, "chosen", "method", "Synthetic third", "Example",
                  ["steelprint:" + span["id"]], 2)
        selection = dict(asset_ids=["chosen"], evidence_ids=[span["id"]])
        legacy = passport(store, source, **selection)
        bundle = passport(store, source, **selection, include_locations=True)
    finally:
        db.close()
    args = export_args(local) + ["--evidence-id", span["id"], "--include-locations"]
    approve(monkeypatch, "export", legacy)
    assert cli.main(args) == 1
    assert not output.exists()
    assert "Synthetic selected section" in capsys.readouterr().out
    approve(monkeypatch, "export", bundle)
    assert cli.main(args) == 0
    assert json.loads(output.read_text()) == bundle
