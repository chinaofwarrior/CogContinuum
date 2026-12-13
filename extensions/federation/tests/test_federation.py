from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sqlite3
import os
import stat
import hashlib
import json

import pytest

from cogcontinuum_federation.identity import new_key, private_bytes, load_private, public_hex, subject_id
from cogcontinuum_federation.ledger import FederationLedger
from cogcontinuum_federation.protocol import canonical, digest, inspect, make_payload, seal, verify
from cogcontinuum_federation.ownership import CommitmentCoordinator
from memory_server.cognitive_continuity import passport, PassportRevisionConflict
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB
from memory_server.steelprint import MemorySteelprint
from memory_server.cognitive_replay import ReplayCase, evaluate_replay
from memory_server.context_compiler import compile_context


def ref(asset):
    return "cognitive:{asset_id}@{revision}:{digest}".format(**asset)


@pytest.fixture
def nodes(tmp_path):
    ka, kb = new_key(), new_key()
    a = FederationLedger(tmp_path / "a-ledger.db", public_hex(ka))
    b = FederationLedger(tmp_path / "b-ledger.db", public_hex(kb))
    left, right = MemoryDB(str(tmp_path / "a-core.db")), MemoryDB(str(tmp_path / "b-core.db"))
    try:
        sa, sb = CognitiveStore(left), CognitiveStore(right)
        p = left.create_project("source")["id"]
        q = right.create_project("destination")["id"]
        other = right.create_project("unrelated")["id"]
        channel = "a" * 64
        a.authorize(sa, channel=channel, peer_key=public_hex(kb), project=p, direction="send")
        b.authorize(sb, channel=channel, peer_key=public_hex(ka), project=q, direction="receive")
        yield ka, kb, a, b, sa, sb, p, q, other, channel
    finally:
        left.close()
        right.close()


def put(store, project, name="method", value="Synthetic method", revision=0):
    return store.put(project, name, "method", value, "Synthetic rationale",
                     ["synthetic-ref"], expected_revision=revision)


def send(key, ledger, store, channel, **selection):
    prepared = ledger.prepare_send(store, channel, **selection)
    raw = ledger.publish(key, store, channel, approved_digest=prepared["approval"], **selection)
    return prepared, raw


def receive(ledger, raw):
    prepared = ledger.prepare_receive(raw)
    return ledger.receive(raw, approved_digest=prepared["approval"])


def apply(ledger, store, channel, identity):
    prepared = ledger.prepare_apply(store, channel, identity)
    return ledger.apply(store, channel, identity, approved_digest=prepared["approval"])


def test_signed_file_exchange_restart_replay_and_scope(nodes, tmp_path):
    ka, kb, a, b, sa, sb, p, q, other, channel = nodes
    assert public_hex(load_private(private_bytes(ka))) == public_hex(ka)
    old = put(sa, p)
    secret = put(sa, p, "unselected")
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    path = tmp_path / "exchange.json"
    path.write_bytes(raw)
    # New ledger objects, independently persisted files; the transport is file
    # delivery, not an automatic network connection.
    a = FederationLedger(a.path, public_hex(ka))
    b = FederationLedger(b.path, public_hex(kb))
    assert a.read_outbound(channel, first["event_id"],
                           approved_digest=first["approval"]) == raw
    pending = receive(b, path.read_bytes())
    assert pending["status"] == "pending"
    assert sb.recall_revision(q, ref(old)) is None
    assert receive(b, raw) == pending
    assert apply(b, sb, channel, first["event_id"])["import"]["inserted"] == 1
    assert apply(b, sb, channel, first["event_id"])["status"] == "already_applied"
    assert receive(b, raw)["status"] == "applied"
    assert sb.recall_revision(q, ref(old)) is not None
    assert sb.recall_revision(q, ref(secret)) is None
    assert sb.recall_revision(other, ref(old)) is None
    new = put(sa, p, value="Synthetic corrected method", revision=1)
    second, packet = send(ka, a, sa, channel, asset_ids=["method"])
    assert second["payload"]["previous"] == first["event_id"]
    receive(b, packet)
    assert apply(b, sb, channel, second["event_id"])["import"]["inserted"] == 1
    assert sb.recall_revision(q, ref(old))["current"]["digest"] == new["digest"]


def test_tampering_unknown_peer_wrong_recipient_and_approval(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    bundle = passport(sa, p, asset_ids=["method"])
    prepared = a.prepare_send(sa, channel, asset_ids=["method"])
    with pytest.raises(ValueError, match="unapproved"):
        a.publish(ka, sa, channel, asset_ids=["method"], approved_digest="0"*64)
    _, raw = send(ka, a, sa, channel, asset_ids=["method"])
    with pytest.raises(ValueError):
        a.publish(ka, sa, channel, asset_ids=["method"], approved_digest=prepared["approval"])
    changed = deepcopy(inspect(raw))
    changed["payload"]["bundle"]["payload"]["assets"][0]["payload"]["statement"] = "Changed"
    changed["payload"]["bundle"]["digest"] = digest(changed["payload"]["bundle"]["payload"])
    changed["event_id"] = digest(changed["payload"])
    with pytest.raises(ValueError):
        b.prepare_receive(canonical(changed))
    # A pinned, authorized sender can sign a malformed Passport body.
    # Its valid event signature must still not bypass the core validator.
    malformed = make_payload(a.subject, b.subject, channel, 1, None,
                             changed["payload"]["bundle"])
    with pytest.raises(ValueError):
        b.prepare_receive(seal(ka, malformed))
    with pytest.raises(ValueError, match="Pinned origin"):
        verify(raw, public_hex(kb))
    unknown = make_payload(subject_id(public_hex(ka)), b.subject, "b"*64, 1, None, bundle)
    with pytest.raises(ValueError, match="No active"):
        b.prepare_receive(seal(ka, unknown))
    wrong = make_payload(a.subject, subject_id(public_hex(new_key())), channel, 1, None, bundle)
    with pytest.raises(ValueError, match="recipient"):
        b.prepare_receive(seal(ka, wrong))
    with pytest.raises(ValueError, match="Unapproved"):
        b.receive(raw, approved_digest="0"*64)
    with pytest.raises(ValueError):
        FederationLedger(a.path, public_hex(kb))
    assert sb.recall(q, "method")["context"] == []


def test_causal_gap_fork_and_apply_order(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    first, raw1 = send(ka, a, sa, channel, asset_ids=["method"])
    put(sa, p, value="Revision two", revision=1)
    second, raw2 = send(ka, a, sa, channel, asset_ids=["method"])
    with pytest.raises(ValueError, match="causal parent"):
        receive(b, raw2)
    receive(b, raw1)
    receive(b, raw2)
    with pytest.raises(ValueError, match="Earlier"):
        b.prepare_apply(sb, channel, second["event_id"])
    fork = make_payload(a.subject, b.subject, channel, 1, None, second["payload"]["bundle"])
    with pytest.raises(ValueError, match="Conflicting"):
        receive(b, seal(ka, fork))
    apply(b, sb, channel, first["event_id"])
    apply(b, sb, channel, second["event_id"])


def test_revocation_is_durable_and_stops_pending_import(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    old = put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw)
    approval = b.prepare_apply(sb, channel, first["event_id"])["approval"]
    b.revoke(channel)
    b = FederationLedger(b.path, public_hex(kb))
    with pytest.raises(ValueError, match="No active"):
        b.apply(sb, channel, first["event_id"], approved_digest=approval)
    with pytest.raises(ValueError, match="No active"):
        receive(b, raw)
    with pytest.raises(ValueError, match="reuse"):
        b.authorize(sb, channel=channel, peer_key=public_hex(ka), project=q, direction="receive")
    assert sb.recall_revision(q, ref(old)) is None
    a.revoke(channel)
    with pytest.raises(ValueError, match="No active"):
        a.read_outbound(channel, first["event_id"], approved_digest=first["approval"])


def test_core_conflict_rolls_back_and_keeps_disagreement(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    new = put(sa, p, "a-new")
    remote = put(sa, p, "z-conflict", "Source version")
    local = put(sb, q, "z-conflict", "Independent local version")
    first, raw = send(ka, a, sa, channel, asset_ids=["a-new", "z-conflict"])
    receive(b, raw)
    reviewed = b.prepare_apply(sb, channel, first["event_id"])
    before = list(sb.db.conn.iterdump())
    with pytest.raises(PassportRevisionConflict, match="revision conflict") as preview:
        b.preview_apply(sb, channel, first["event_id"], approved_digest=reviewed["preview_approval"])
    assert list(sb.db.conn.iterdump()) == before
    assert not sb.db.conn.in_transaction
    assert preview.value.local_ref == ref(local)
    assert preview.value.incoming_ref == ref(remote)
    assert str(preview.value) == "Passport revision conflict"
    with pytest.raises(PassportRevisionConflict, match="revision conflict") as actual:
        apply(b, sb, channel, first["event_id"])
    assert actual.value.local_ref == preview.value.local_ref
    assert actual.value.incoming_ref == preview.value.incoming_ref
    assert list(sb.db.conn.iterdump()) == before
    assert sb.recall_revision(q, ref(new)) is None
    assert sb.recall_revision(q, ref(local)) is not None
    assert receive(b, raw)["status"] == "pending"


def test_crash_window_recovery_reuses_idempotent_core_import(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    old = put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw)
    # Force the final federation journal update to fail after the core commits.
    with sqlite3.connect(b.path) as c:
        c.execute("""CREATE TRIGGER fail_receipt BEFORE UPDATE OF applied ON events
            BEGIN SELECT RAISE(ABORT,'synthetic crash window'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        apply(b, sb, channel, first["event_id"])
    assert sb.recall_revision(q, ref(old)) is not None
    assert receive(b, raw)["status"] == "pending"
    review = b.prepare_apply(sb, channel, first["event_id"])
    with pytest.raises(ValueError, match="Uncertain prior import"):
        b.prepare_decline(sb, channel, first["event_id"],
                          approved_preview_digest=review["preview_approval"])
    with sqlite3.connect(b.path) as c:
        c.execute("DROP TRIGGER fail_receipt")
    assert apply(b, sb, channel, first["event_id"])["import"]["unchanged"] == 1


def test_concurrent_outbound_approval_only_one_winner(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    approval = a.prepare_send(sa, channel, asset_ids=["method"])["approval"]
    def attempt(_):
        try:
            a.publish(ka, sa, channel, asset_ids=["method"], approved_digest=approval)
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == [False, True]


def test_single_authority_fences_commitment_handoff(tmp_path):
    c = CommitmentCoordinator(tmp_path / "coordinator.db")
    a, b = "a"*64, "b"*64
    assert c.initialize("task", a) == 1
    assert c.commit("task", owner=a, epoch=1, action_id="1"*64,
                    payload_digest="2"*64) == "committed"
    assert c.handoff("task", expected_owner=a, expected_epoch=1, successor=b) == 2
    c = CommitmentCoordinator(tmp_path / "coordinator.db")
    with pytest.raises(ValueError, match="Stale"):
        c.commit("task", owner=a, epoch=1, action_id="3"*64, payload_digest="4"*64)
    with pytest.raises(ValueError, match="Stale"):
        c.handoff("task", expected_owner=a, expected_epoch=1, successor=b)
    assert c.commit("task", owner=b, epoch=2, action_id="1"*64,
                    payload_digest="2"*64) == "already_committed"
    with pytest.raises(ValueError, match="Conflicting"):
        c.commit("task", owner=b, epoch=2, action_id="1"*64, payload_digest="5"*64)
    assert c.commit("task", owner=b, epoch=2, action_id="3"*64,
                    payload_digest="4"*64) == "committed"


@pytest.mark.parametrize("disappear_after_check", [False, True])
def test_authority_operations_never_recreate_missing_database(
        tmp_path, monkeypatch, disappear_after_check):
    from cogcontinuum_federation import ledger

    path = tmp_path / "authority.db"
    backup = tmp_path / "authority-preserved.db"
    pub = public_hex(new_key())
    owner = subject_id(pub)
    authority = CommitmentCoordinator(path)
    authority.initialize("task", owner)
    authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    authority = CommitmentCoordinator.open_existing(path)
    original = path.read_bytes()
    if disappear_after_check:
        check = ledger._private_database_file

        def disappear(path_arg, *, create=True):
            check(path_arg, create=create)
            assert not create
            path.rename(backup)

        with monkeypatch.context() as m:
            m.setattr(ledger, "_private_database_file", disappear)
            with pytest.raises(sqlite3.OperationalError):
                authority.commit("task", owner=owner, epoch=1, action_id="1"*64,
                                 payload_digest="2"*64)
    else:
        path.rename(backup)
    for operation in (
        lambda: authority.initialize("new", owner),
        lambda: authority.commit("task", owner=owner, epoch=1, action_id="1"*64,
                                 payload_digest="2"*64),
        lambda: authority.handoff("task", expected_owner=owner, expected_epoch=1,
                                  successor=subject_id(public_hex(new_key()))),
        lambda: authority.authorize_remote("task", owner_key=pub, epoch=1,
                                           client_cert="b"*64),
        lambda: authority.revoke_remote("task", owner_key=pub, epoch=1,
                                        client_cert="a"*64),
    ):
        with pytest.raises(FileNotFoundError):
            operation()
        assert not path.exists()
    assert backup.read_bytes() == original
    backup.rename(path)
    assert authority.commit("task", owner=owner, epoch=1, action_id="1"*64,
                            payload_digest="2"*64) == "committed"


@pytest.mark.parametrize("reopen", [False, True])
def test_operational_ledger_never_recreates_missing_file(nodes, tmp_path, monkeypatch, reopen):
    from cogcontinuum_federation import ledger

    ka, _, a, _, _, _, _, _, _, channel = nodes
    path = Path(a.path)
    backup = tmp_path / "preserved-ledger.db"
    original = path.read_bytes()
    check = ledger._private_database_file

    def disappear(path_arg, *, create=True):
        check(path_arg, create=create)
        assert not create
        path.rename(backup)

    with monkeypatch.context() as m:
        m.setattr(ledger, "_private_database_file", disappear)
        with pytest.raises(sqlite3.OperationalError):
            if reopen:
                FederationLedger(path, public_hex(ka), create=False)
            else:
                a.revoke(channel)
    assert not path.exists()
    with pytest.raises(FileNotFoundError):
        FederationLedger(path, public_hex(ka), create=False)
    with pytest.raises((FileNotFoundError, sqlite3.OperationalError)):
        a.revoke(channel)
    assert not path.exists()
    assert backup.read_bytes() == original
    backup.rename(path)
    reopened = FederationLedger(path, public_hex(ka), create=False)
    reopened.revoke(channel)


def test_operational_ledger_rechecks_local_subject(nodes, tmp_path):
    ka, kb, a, b, _, _, _, _, _, channel = nodes
    path = Path(a.path)
    backup = tmp_path / "preserved-ledger.db"
    path.rename(backup)
    foreign = Path(b.path).read_bytes()
    path.write_bytes(foreign)
    path.chmod(0o600)
    with pytest.raises(ValueError, match="identity mismatch"):
        a.revoke(channel)
    with pytest.raises(ValueError, match="identity mismatch"):
        FederationLedger(path, public_hex(ka), create=False)
    assert path.read_bytes() == foreign
    assert FederationLedger(path, public_hex(kb), create=False).subject == b.subject
    path.unlink()
    backup.rename(path)
    a.revoke(channel)


def test_authorized_export_rechecks_scope_and_approved_revision(nodes, tmp_path):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    foreign = sa.db.create_project("foreign-source")["id"]
    put(sa, foreign, "private", "Synthetic foreign data")
    with pytest.raises(ValueError, match="Selected asset not found"):
        a.prepare_send(sa, channel, asset_ids=["private"])
    with pytest.raises(ValueError, match="Unknown"):
        a.authorize(sa, channel="c"*64, peer_key=public_hex(kb),
                    project="missing", direction="send")
    put(sa, p)
    reviewed = a.prepare_send(sa, channel, asset_ids=["method"])
    put(sa, p, value="New unapproved revision", revision=1)
    with pytest.raises(ValueError, match="Stale or unapproved"):
        a.publish(ka, sa, channel, asset_ids=["method"], approved_digest=reviewed["approval"])
    fresh, raw = send(ka, a, sa, channel, asset_ids=["method"])
    assert fresh["payload"]["sequence"] == 1
    assert len(fresh["payload"]["bundle"]["payload"]["assets"]) == 2
    assert str(tmp_path).encode() not in raw
    assert b.prepare_receive(raw)["local_database"] == str(Path(sb.db.db_path).resolve())
    receive(b, raw)
    target = b.prepare_apply(sb, channel, fresh["event_id"])
    # A backup can share project UUIDs, but is not the locally authorized file.
    clone_path = tmp_path / "unapproved-clone.db"
    with sqlite3.connect(str(clone_path)) as clone_conn:
        sb.db.conn.backup(clone_conn)
    clone = MemoryDB(str(clone_path))
    try:
        assert clone.conn.execute("SELECT 1 FROM projects WHERE id=?", (q,)).fetchone()
        with pytest.raises(ValueError, match="bound core database"):
            b.prepare_apply(CognitiveStore(clone), channel, fresh["event_id"])
        with pytest.raises(ValueError, match="bound core database"):
            b.apply(CognitiveStore(clone), channel, fresh["event_id"],
                    approved_digest=target["approval"])
        assert receive(b, raw)["status"] == "pending"
        with pytest.raises(ValueError, match="bound core database"):
            a.prepare_send(sb, channel, asset_ids=["method"])
    finally:
        clone.close()
    assert apply(b, sb, channel, fresh["event_id"])["import"]["inserted"] == 2


def identity(item):
    return item["asset_id"], item["revision"], item["digest"]


@pytest.mark.parametrize("fmt", ["json", "chat_messages"])
def test_signed_evidence_revision_conflict_and_structural_replay(nodes, fmt):
    ka, kb, a, b, sa, sb, p, q, other, channel = nodes
    steel = MemorySteelprint(sa.db)
    doc = "Synthetic source document"
    quote = "Synthetic selected quotation"
    origin = steel.register_source(p, "synthetic://signed-manual", content=doc)
    span = steel.add_evidence(origin["id"], quote, locator="synthetic location")
    omitted = steel.add_evidence(origin["id"], "Synthetic private quotation")
    evidence_ref, omitted_ref = "steelprint:" + span["id"], "steelprint:" + omitted["id"]
    rule = sa.put(p, "rule", "constraint", "Synthetic mandatory rule",
                  "Synthetic rationale", [evidence_ref, omitted_ref])
    old = put(sa, p, "target", "Synthetic old target")
    challenge = sa.put(p, "challenge", "counterexample", "Synthetic dispute",
                       "Synthetic rationale", [ref(old)])
    current = put(sa, p, "target", "Synthetic corrected target", revision=1)
    put(sa, p, "not-exported", "Synthetic unselected asset")
    put(sb, other, "foreign", "Synthetic unrelated asset")
    first, raw = send(ka, a, sa, channel, asset_ids=["rule", "target", "challenge"],
                      evidence_ids=[span["id"]])
    assert b"Synthetic private quotation" not in raw
    assert b"Synthetic unselected asset" not in raw
    receive(b, raw)
    reviewed = b.prepare_apply(sb, channel, first["event_id"])
    before = list(sb.db.conn.iterdump())
    preview = b.preview_apply(sb, channel, first["event_id"],
                              approved_digest=reviewed["preview_approval"])
    assert preview["status"] == "preview_only"
    assert list(sb.db.conn.iterdump()) == before
    assert receive(b, raw)["status"] == "pending"
    result = apply(b, sb, channel, first["event_id"])["import"]
    assert result == preview["would_import"]
    assert result["inserted"] == 4 and result["evidence_inserted"] == 1
    assert sb.recall_revision(q, ref(old))["current"]["digest"] == current["digest"]
    assert sb.recall_revision(other, ref(rule)) is None
    details = sb.recall_revision(q, ref(rule))["asset"]["evidence_details"]
    assert {x["status"] for x in details} == {"registered_local_span", "unresolved"}
    aid = identity(rule)
    registered = (aid, evidence_ref, "registered_local_span", span["id"],
                  hashlib.sha256(quote.encode()).hexdigest(),
                  hashlib.sha256(doc.encode()).hexdigest())
    unresolved = (aid, omitted_ref, "unresolved", None, None, None)
    conflict = ("target_revised", ref(old), identity(challenge), identity(old), identity(current))
    case = ReplayCase("signed-exchange", "target", (aid,), (identity(current),), (conflict,),
                      output_format=fmt, evidence=(registered, unresolved,
                      (identity(current), "synthetic-ref", "unresolved", None, None, None)))
    report = evaluate_replay(sb, q, [case])
    assert report["scope"] == "local_structural_compiler_only"
    assert report["passed"] == 1 and report["failed"] == 0, report
    compiled = compile_context(sb, q, "target", output_format=fmt)["serialized_context"]
    for private in (quote, "Synthetic private quotation", "synthetic://signed-manual",
                    "Synthetic unrelated asset", "Synthetic unselected asset"):
        assert private not in compiled and private not in json.dumps(report)


def test_legacy_grants_are_never_silently_reauthorized(tmp_path):
    key = new_key()
    path = tmp_path / "legacy-ledger.db"
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TABLE node (id INTEGER PRIMARY KEY, subject TEXT NOT NULL)""")
        conn.execute("INSERT INTO node VALUES (1,?)", (subject_id(public_hex(key)),))
        conn.execute("""CREATE TABLE grants (
            channel TEXT PRIMARY KEY, peer_key TEXT NOT NULL, peer TEXT NOT NULL,
            project TEXT NOT NULL, direction TEXT NOT NULL, revoked INTEGER NOT NULL)""")
        peer = public_hex(new_key())
        conn.execute("INSERT INTO grants VALUES (?,?,?,?,?,0)",
                     ("a"*64, peer, subject_id(peer), "legacy-project", "send"))
        original = conn.execute("SELECT * FROM grants").fetchall()
    if os.name == "posix":
        path.chmod(0o600)
    with pytest.raises(ValueError, match="Legacy unbound"):
        FederationLedger(path, public_hex(key))
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT * FROM grants").fetchall() == original
        assert "core_path" not in {row[1] for row in conn.execute("PRAGMA table_info(grants)")}


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes, not Windows ACLs")
@pytest.mark.parametrize("kind", ["federation", "coordinator"])
def test_private_database_creation_and_reopen(kind, tmp_path):
    path = tmp_path / "private.db"
    key = public_hex(new_key())

    def open_db():
        if kind == "federation":
            return FederationLedger(path, key)
        return CommitmentCoordinator(path)

    # Even a permissive process umask must not expose a newly created ledger.
    previous = os.umask(0)
    try:
        db = open_db()
    finally:
        os.umask(previous)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    if kind == "coordinator":
        db.initialize("task", "a"*64)
    original = path.read_bytes()

    # Never silently chmod or migrate an existing broad-permission database.
    path.chmod(0o644)
    with pytest.raises(ValueError, match="Private regular ledger file"):
        open_db()
    assert path.read_bytes() == original
    assert stat.S_IMODE(path.stat().st_mode) == 0o644

    # Explicit operator repair preserves the existing durable identity/state.
    path.chmod(0o600)
    reopened = open_db()
    if kind == "coordinator":
        assert reopened.handoff("task", expected_owner="a"*64,
                                expected_epoch=1, successor="b"*64) == 2
    else:
        assert reopened.subject == db.subject


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes, not Windows ACLs")
def test_existing_ledger_permission_drift_blocks_later_transactions(nodes):
    ka, _, a, _, sa, _, p, _, _, channel = nodes
    put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    path = Path(a.path)
    path.chmod(0o640)
    with pytest.raises(ValueError, match="Private regular ledger file"):
        a.read_outbound(channel, first["event_id"], approved_digest=first["approval"])
    with pytest.raises(ValueError, match="Private regular ledger file"):
        a.revoke(channel)
    path.chmod(0o600)
    assert a.read_outbound(channel, first["event_id"], approved_digest=first["approval"]) == raw



@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes, not Windows ACLs")
@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_existing_unsafe_sidecars_are_not_opened_or_modified(nodes, suffix):
    ka, _, a, _, sa, _, p, _, _, channel = nodes
    put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    path = Path(a.path)
    sidecar = Path(a.path + suffix)
    original = path.read_bytes()
    sidecar.write_bytes(b"synthetic private sidecar")
    sidecar.chmod(0o644)
    with pytest.raises(ValueError, match="Private regular ledger file"):
        a.read_outbound(channel, first["event_id"], approved_digest=first["approval"])
    assert sidecar.read_bytes() == b"synthetic private sidecar"
    assert stat.S_IMODE(sidecar.stat().st_mode) == 0o644
    assert path.read_bytes() == original
    sidecar.unlink()
    # A private regular target does not make a sidecar symlink acceptable.
    target = path.parent / "other-private-file"
    target.write_bytes(b"synthetic unrelated file")
    target.chmod(0o600)
    sidecar.symlink_to(target)
    with pytest.raises(ValueError, match="Private regular ledger file"):
        a.revoke(channel)
    assert sidecar.is_symlink()
    assert target.read_bytes() == b"synthetic unrelated file"
    assert path.read_bytes() == original
    sidecar.unlink()
    assert a.read_outbound(channel, first["event_id"], approved_digest=first["approval"]) == raw


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes, not Windows ACLs")
def test_valid_private_wal_is_not_rejected(nodes):
    _, _, a, _, _, _, _, _, _, channel = nodes
    conn = sqlite3.connect(a.path)
    try:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        conn.execute("BEGIN")
        conn.execute("SELECT * FROM grants").fetchall()
        for suffix in ("-wal", "-shm"):
            assert stat.S_IMODE(Path(a.path + suffix).stat().st_mode) & 0o077 == 0
        a.revoke(channel)
    finally:
        conn.close()


def test_coordinator_relative_path_stays_bound_after_cwd_change(tmp_path, monkeypatch):
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    monkeypatch.chdir(left)
    a = CommitmentCoordinator("coordinator.db")
    a.initialize("task", "a"*64)
    monkeypatch.chdir(right)
    b = CommitmentCoordinator("coordinator.db")
    b.initialize("task", "a"*64)
    assert a.handoff("task", expected_owner="a"*64, expected_epoch=1, successor="b"*64) == 2
    # The distinct coordinator still has its original owner and epoch.
    assert b.commit("task", owner="a"*64, epoch=1, action_id="1"*64,
                    payload_digest="2"*64) == "committed"
    with pytest.raises(ValueError, match="Stale"):
        a.commit("task", owner="a"*64, epoch=1, action_id="1"*64,
                 payload_digest="2"*64)


def test_import_preview_has_separate_approval_and_no_committed_history(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    old = put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw)
    identity = first["event_id"]
    review = b.prepare_apply(sb, channel, identity)
    before = list(sb.db.conn.iterdump())
    assert review["approval"] != review["preview_approval"]
    with pytest.raises(ValueError, match="Unapproved import preview"):
        b.preview_apply(sb, channel, identity, approved_digest=review["approval"])
    with pytest.raises(ValueError, match="Unapproved core import"):
        b.apply(sb, channel, identity, approved_digest=review["preview_approval"])
    b = FederationLedger(b.path, public_hex(kb))
    for _ in range(2):
        result = b.preview_apply(sb, channel, identity, approved_digest=review["preview_approval"])
        assert result["status"] == "preview_only"
        assert result["would_import"]["inserted"] == 1
        assert list(sb.db.conn.iterdump()) == before
        assert not sb.db.conn.in_transaction
        assert receive(b, raw)["status"] == "pending"
    applied = b.apply(sb, channel, identity, approved_digest=review["approval"])
    assert applied["import"] == result["would_import"]
    assert sb.recall_revision(q, ref(old)) is not None
    with pytest.raises(ValueError, match="already applied"):
        b.preview_apply(sb, channel, identity, approved_digest=review["preview_approval"])


def test_preview_does_not_bypass_later_conflict_or_revocation(nodes):
    ka, _, a, b, sa, sb, p, q, _, channel = nodes
    remote = put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw)
    identity = first["event_id"]
    review = b.prepare_apply(sb, channel, identity)
    assert b.preview_apply(sb, channel, identity,
                           approved_digest=review["preview_approval"])["status"] == "preview_only"
    local = put(sb, q, value="Independent local method")
    before = list(sb.db.conn.iterdump())
    with pytest.raises(ValueError, match="revision conflict"):
        b.apply(sb, channel, identity, approved_digest=review["approval"])
    assert list(sb.db.conn.iterdump()) == before
    assert sb.recall_revision(q, ref(local)) is not None
    assert sb.recall_revision(q, ref(remote)) is None
    b.revoke(channel)
    with pytest.raises(ValueError, match="No active"):
        b.preview_apply(sb, channel, identity, approved_digest=review["preview_approval"])


def test_revision_conflict_reports_divergence_not_current_head(nodes):
    ka, _, a, b, sa, sb, p, q, other, channel = nodes
    shared = put(sa, p)
    first, wire = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, wire)
    apply(b, sb, channel, first["event_id"])
    remote = put(sa, p, value="Remote second revision", revision=1)
    local = put(sb, q, value="Local second revision", revision=1)
    head = put(sb, q, value="Local third revision", revision=2)
    put(sb, other, value="Unrelated project")
    second, wire = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, wire)
    review = b.prepare_apply(sb, channel, second["event_id"])
    before = list(sb.db.conn.iterdump())
    with pytest.raises(PassportRevisionConflict) as error:
        b.preview_apply(sb, channel, second["event_id"],
                        approved_digest=review["preview_approval"])
    assert error.value.local_ref == ref(local)
    assert error.value.incoming_ref == ref(remote)
    assert error.value.local_ref != ref(head)
    recalled = sb.recall_revision(q, error.value.local_ref)
    assert recalled["current"]["digest"] == head["digest"]
    assert sb.recall_revision(q, ref(shared)) is not None
    assert sb.recall_revision(q, error.value.incoming_ref) is None
    assert sb.recall_revision(other, error.value.local_ref) is None
    assert list(sb.db.conn.iterdump()) == before
    assert not sb.db.conn.in_transaction
    assert receive(b, wire)["status"] == "pending"


def test_reviewed_conflict_decline_preserves_history_and_unblocks_independent_event(nodes):
    ka, kb, a, b, sa, sb, p, q, other, channel = nodes
    local = put(sb, q, "method", "Independent local version")
    remote = put(sa, p, "method", "Independent remote version")
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    independent = put(sa, p, "unrelated")
    second, raw2 = send(ka, a, sa, channel, asset_ids=["unrelated"])
    receive(b, raw)
    receive(b, raw2)
    identity = first["event_id"]
    with pytest.raises(ValueError, match="Earlier"):
        b.prepare_apply(sb, channel, second["event_id"])
    before = list(sb.db.conn.iterdump())
    review = b.prepare_apply(sb, channel, identity)
    # A definitively rolled-back first apply remains eligible for refusal.
    with pytest.raises(PassportRevisionConflict):
        b.apply(sb, channel, identity, approved_digest=review["approval"])
    with pytest.raises(ValueError, match="Unapproved import preview"):
        b.prepare_decline(sb, channel, identity, approved_preview_digest=review["approval"])
    refusal = b.prepare_decline(sb, channel, identity,
                                approved_preview_digest=review["preview_approval"])
    assert refusal["local_ref"] == ref(local)
    assert refusal["incoming_ref"] == ref(remote)
    with pytest.raises(ValueError, match="Unapproved or stale"):
        b.decline(sb, channel, identity, approved_digest=review["approval"])
    assert receive(b, raw)["status"] == "pending"
    declined = b.decline(sb, channel, identity, approved_digest=refusal["approval"])
    assert declined["status"] == "declined"
    assert list(sb.db.conn.iterdump()) == before
    b = FederationLedger(b.path, public_hex(kb))
    assert receive(b, raw)["status"] == "declined"
    assert b.decline(sb, channel, identity, approved_digest=refusal["approval"]) == declined
    with pytest.raises(ValueError, match="already declined"):
        b.apply(sb, channel, identity, approved_digest=review["approval"])
    with pytest.raises(ValueError, match="already declined"):
        b.preview_apply(sb, channel, identity, approved_digest=review["preview_approval"])
    assert apply(b, sb, channel, second["event_id"])["status"] == "applied"
    assert sb.recall_revision(q, ref(independent)) is not None
    assert sb.recall_revision(q, ref(local)) is not None
    assert sb.recall_revision(q, ref(remote)) is None
    assert sb.recall_revision(other, ref(independent)) is None
    # A later bundle containing the declined divergent history still conflicts.
    put(sa, p, value="Remote successor", revision=1)
    third, raw3 = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw3)
    with pytest.raises(PassportRevisionConflict):
        apply(b, sb, channel, third["event_id"])


def test_decline_requires_verified_conflict_and_active_grant(nodes):
    ka, _, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw)
    identity = first["event_id"]
    review = b.prepare_apply(sb, channel, identity)
    with pytest.raises(ValueError, match="No verified revision conflict"):
        b.prepare_decline(sb, channel, identity,
                          approved_preview_digest=review["preview_approval"])
    put(sb, q, value="Local independent revision")
    refusal = b.prepare_decline(sb, channel, identity,
                                approved_preview_digest=review["preview_approval"])
    b.revoke(channel)
    with pytest.raises(ValueError, match="No active"):
        b.decline(sb, channel, identity, approved_digest=refusal["approval"])


def test_legacy_pending_is_conservatively_fenced(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    put(sb, q, value="Local independent revision")
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw)
    # Reproduce the previous ledger schema without new receipt columns.
    with sqlite3.connect(b.path) as c:
        c.execute("ALTER TABLE events DROP COLUMN decline_record")
        c.execute("ALTER TABLE events DROP COLUMN apply_attempts")
    b = FederationLedger(b.path, public_hex(kb))
    identity = first["event_id"]
    review = b.prepare_apply(sb, channel, identity)
    with pytest.raises(PassportRevisionConflict):
        b.apply(sb, channel, identity, approved_digest=review["approval"])
    with pytest.raises(ValueError, match="Uncertain prior import"):
        b.prepare_decline(sb, channel, identity,
                          approved_preview_digest=review["preview_approval"])
    assert receive(b, raw)["status"] == "pending"


def test_signed_remote_revocation_stops_pending_import_and_preserves_history(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    old = put(sa, p)
    first, raw1 = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw1)
    apply(b, sb, channel, first["event_id"])
    new = put(sa, p, value="Synthetic second revision", revision=1)
    second, raw2 = send(ka, a, sa, channel, asset_ids=["method"])
    receive(b, raw2)
    pending = b.prepare_apply(sb, channel, second["event_id"])
    with pytest.raises(ValueError, match="Revoke locally"):
        a.prepare_revocation_export(channel)
    a.revoke(channel)
    review = a.prepare_revocation_export(channel)
    with pytest.raises(ValueError, match="Unapproved"):
        a.export_revocation(ka, channel, approved_digest="0"*64)
    with pytest.raises(ValueError, match="origin key"):
        a.export_revocation(kb, channel, approved_digest=review["approval"])
    notice = a.export_revocation(ka, channel, approved_digest=review["approval"])
    assert notice == a.export_revocation(ka, channel, approved_digest=review["approval"])
    assert p.encode() not in notice and b"Synthetic" not in notice
    inbound = b.prepare_remote_revocation(notice)
    assert not inbound["already_revoked"]
    with pytest.raises(ValueError, match="Unapproved"):
        b.accept_remote_revocation(notice, approved_digest=review["approval"])
    assert b.prepare_apply(sb, channel, second["event_id"]) == pending
    result = b.accept_remote_revocation(notice, approved_digest=inbound["approval"])
    b = FederationLedger(b.path, public_hex(kb))
    assert b.prepare_remote_revocation(notice)["already_revoked"]
    assert b.accept_remote_revocation(notice, approved_digest=inbound["approval"]) == result
    with pytest.raises(ValueError, match="No active"):
        b.apply(sb, channel, second["event_id"], approved_digest=pending["approval"])
    with pytest.raises(ValueError, match="No active"):
        receive(b, raw2)
    assert sb.recall_revision(q, ref(old)) is not None
    assert sb.recall_revision(q, ref(new)) is None
    with sqlite3.connect(b.path) as c:
        assert c.execute("SELECT wire,approval FROM remote_revocations").fetchall() == [
            (notice, inbound["approval"])]
        assert c.execute("SELECT applied FROM events ORDER BY sequence").fetchall() == [(1,), (0,)]
    fresh = "c"*64
    a.authorize(sa, channel=fresh, peer_key=public_hex(kb), project=p, direction="send")
    b.authorize(sb, channel=fresh, peer_key=public_hex(ka), project=q, direction="receive")
    receive(b, send(ka, a, sa, fresh, asset_ids=["method"])[1])
    assert b.accept_remote_revocation(notice, approved_digest=inbound["approval"]) == result
    assert b.local_status(b.path, public_hex(kb))["active"]["receive_grants"] == 1


def test_receiver_notice_blocks_sender_and_rejects_forged_scope(nodes):
    from cogcontinuum_federation.protocol import revocation_payload, seal_revocation
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    first, raw = send(ka, a, sa, channel, asset_ids=["method"])
    b.revoke(channel)
    review = b.prepare_revocation_export(channel)
    notice = b.export_revocation(kb, channel, approved_digest=review["approval"])
    forged = json.loads(notice)
    forged["signature"] = "0"*128
    with pytest.raises(ValueError, match="signature"):
        a.prepare_remote_revocation(canonical(forged))
    for recipient, candidate, direction in [
        (a.subject, channel, "send"),
        (subject_id(public_hex(new_key())), channel, "receive"),
        (a.subject, "d"*64, "receive"),
    ]:
        invalid = seal_revocation(kb, revocation_payload(b.subject, recipient, candidate, direction))
        with pytest.raises(ValueError):
            a.prepare_remote_revocation(invalid)
    wrong_key = new_key()
    invalid = seal_revocation(wrong_key, revocation_payload(
        subject_id(public_hex(wrong_key)), a.subject, channel, "receive"))
    with pytest.raises(ValueError, match="Pinned revocation origin"):
        a.prepare_remote_revocation(invalid)
    assert a.read_outbound(channel, first["event_id"], approved_digest=first["approval"]) == raw
    inbound = a.prepare_remote_revocation(notice)
    # A failing journal write must not partially change the grant.
    with sqlite3.connect(a.path) as c:
        c.execute("""CREATE TRIGGER fail_revocation BEFORE INSERT ON remote_revocations
            BEGIN SELECT RAISE(ABORT,'synthetic revocation failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        a.accept_remote_revocation(notice, approved_digest=inbound["approval"])
    assert a.read_outbound(channel, first["event_id"], approved_digest=first["approval"]) == raw
    with sqlite3.connect(a.path) as c:
        c.execute("DROP TRIGGER fail_revocation")
    a.accept_remote_revocation(notice, approved_digest=inbound["approval"])
    with pytest.raises(ValueError, match="No active"):
        a.read_outbound(channel, first["event_id"], approved_digest=first["approval"])
    with pytest.raises(ValueError, match="No active"):
        a.prepare_send(sa, channel, asset_ids=["method"])


def test_offline_authority_checkpoint_rejects_rollback(tmp_path, capsys):
    from cogcontinuum_federation.cli import main
    from cogcontinuum_federation.ownership import authority_checkpoint, verify_authority_checkpoint

    path = tmp_path / "authority.db"
    backup = tmp_path / "old.db"
    key = new_key()
    pub, owner = public_hex(key), subject_id(public_hex(key))
    authority = CommitmentCoordinator(path)
    authority.initialize("task", owner)
    initial = authority_checkpoint(path)
    authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    granted = authority_checkpoint(path)
    assert granted != initial
    # Take a consistent SQLite backup, not a raw copy of a live database.
    with sqlite3.connect(path) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    os.chmod(backup, 0o600)
    assert authority_checkpoint(backup) == granted
    authority.commit("task", owner=owner, epoch=1, action_id="1"*64, payload_digest="2"*64)
    committed = authority_checkpoint(path)
    assert committed != granted
    authority.revoke_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    revoked = authority_checkpoint(path)
    assert revoked != committed
    authority.handoff("task", expected_owner=owner, expected_epoch=1,
                      successor=subject_id(public_hex(new_key())))
    current = authority_checkpoint(path)
    assert current != revoked
    verify_authority_checkpoint(path, expected_digest=current)
    with pytest.raises(ValueError, match="checkpoint mismatch"):
        verify_authority_checkpoint(backup, expected_digest=current)
    with pytest.raises(ValueError, match="checkpoint mismatch"):
        verify_authority_checkpoint(path, expected_digest=granted)
    assert main(["commit-checkpoint", "--authority", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "observed_only", "checkpoint": current}
    assert main(["commit-checkpoint-verify", "--authority", str(path),
                 "--expected-digest", current]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "checkpoint_matches"}
    assert main(["commit-checkpoint-verify", "--authority", str(backup),
                 "--expected-digest", current]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"
    assert authority_checkpoint(backup) == granted
    missing = tmp_path / "missing.db"
    assert main(["commit-checkpoint", "--authority", str(missing)]) == 1
    assert not missing.exists()


class _TestAuthorityAnchor:
    """In-memory fault injector only; not a durable or independent service."""
    def __init__(self, checkpoint):
        self.checkpoint = checkpoint
        self.failure = None

    def read(self):
        if self.failure == "read":
            raise OSError("Anchor unavailable")
        return self.checkpoint

    def compare_and_set(self, old_digest, new_digest):
        if self.failure == "reject" or self.checkpoint != old_digest:
            return False
        self.checkpoint = new_digest
        if self.failure == "lost_reply":
            raise OSError("Anchor reply lost")
        return True


def test_guarded_authority_transactions_reject_restored_history(tmp_path):
    from cogcontinuum_federation.ownership import authority_checkpoint

    path = tmp_path / "authority.db"
    backup = tmp_path / "old.db"
    pub = public_hex(new_key())
    owner = subject_id(pub)
    CommitmentCoordinator(path)
    anchor = _TestAuthorityAnchor(authority_checkpoint(path))
    authority = CommitmentCoordinator.open_existing(path, anchor=anchor)
    assert authority.initialize("task", owner) == 1
    assert anchor.checkpoint == authority_checkpoint(path)
    authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    with sqlite3.connect(path) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    os.chmod(backup, 0o600)
    args = dict(owner=owner, epoch=1, action_id="1"*64, payload_digest="2"*64)
    assert authority.commit("task", **args) == "committed"
    assert anchor.checkpoint == authority_checkpoint(path)
    assert authority.commit("task", **args) == "already_committed"
    authority.revoke_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    assert anchor.checkpoint == authority_checkpoint(path)
    assert authority.handoff("task", expected_owner=owner, expected_epoch=1,
                             successor="b"*64) == 2
    assert anchor.checkpoint == authority_checkpoint(path)
    stale = CommitmentCoordinator.open_existing(backup, anchor=anchor)
    with pytest.raises(ValueError, match="anchor mismatch"):
        stale.commit("task", **args)
    with pytest.raises(ValueError, match="anchor mismatch"):
        stale.revoke_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    assert authority_checkpoint(backup) != anchor.checkpoint


@pytest.mark.parametrize("failure,error,match", [
    ("read", OSError, "Anchor unavailable"),
    ("reject", ValueError, "compare-and-set failed"),
    ("lost_reply", OSError, "Anchor reply lost"),
])
def test_guarded_authority_failure_rolls_back_and_never_rewinds_anchor(
        tmp_path, failure, error, match):
    from cogcontinuum_federation.ownership import authority_checkpoint

    path = tmp_path / "authority.db"
    CommitmentCoordinator(path).initialize("task", "a"*64)
    original = authority_checkpoint(path)
    anchor = _TestAuthorityAnchor(original)
    authority = CommitmentCoordinator.open_existing(path, anchor=anchor)
    anchor.failure = failure
    args = dict(owner="a"*64, epoch=1, action_id="1"*64, payload_digest="2"*64)
    with pytest.raises(error, match=match):
        authority.commit("task", **args)
    assert authority_checkpoint(path) == original
    anchor.failure = None
    reopened = CommitmentCoordinator.open_existing(path, anchor=anchor)
    if failure == "lost_reply":
        advanced = anchor.checkpoint
        assert advanced != original
        with pytest.raises(ValueError, match="anchor mismatch"):
            reopened.commit("task", **args)
        assert anchor.checkpoint == advanced
        assert authority_checkpoint(path) == original
    else:
        assert anchor.checkpoint == original
        assert reopened.commit("task", **args) == "committed"
        assert anchor.checkpoint == authority_checkpoint(path)


def test_reviewed_authority_checkpoint_guards_all_mutations(tmp_path):
    from cogcontinuum_federation.ownership import authority_checkpoint

    path = tmp_path / "authority.db"
    authority = CommitmentCoordinator(path)
    pub = public_hex(new_key())
    owner = subject_id(pub)
    successor = subject_id(public_hex(new_key()))
    authority.initialize("task", owner)
    authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    before = authority_checkpoint(path)
    guarded = CommitmentCoordinator.open_existing(path, expected_checkpoint=before)
    assert guarded.commit("task", owner=owner, epoch=1, action_id="1"*64,
                          payload_digest="2"*64) == "committed"
    current = authority_checkpoint(path)
    assert current != before
    for operation in (
        lambda: guarded.initialize("new", owner),
        lambda: guarded.handoff("task", expected_owner=owner, expected_epoch=1,
                                successor=successor),
        lambda: guarded.authorize_remote("task", owner_key=pub, epoch=1, client_cert="b"*64),
        lambda: guarded.revoke_remote("task", owner_key=pub, epoch=1, client_cert="a"*64),
        lambda: guarded.commit("task", owner=owner, epoch=1, action_id="1"*64,
                               payload_digest="2"*64),
    ):
        with pytest.raises(ValueError, match="transaction checkpoint mismatch"):
            operation()
        assert authority_checkpoint(path) == current
    fresh = CommitmentCoordinator.open_existing(path, expected_checkpoint=current)
    assert fresh.handoff("task", expected_owner=owner, expected_epoch=1,
                         successor=successor) == 2
    # Even a restored old state with the correct old owner/epoch is rejected
    # by the independently retained latest checkpoint.
    old = tmp_path / "old.db"
    old_authority = CommitmentCoordinator(old)
    old_authority.initialize("task", owner)
    old_authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert="a"*64)
    assert authority_checkpoint(old) == before
    restored = CommitmentCoordinator.open_existing(old, expected_checkpoint=authority_checkpoint(path))
    with pytest.raises(ValueError, match="transaction checkpoint mismatch"):
        restored.commit("task", owner=owner, epoch=1, action_id="3"*64, payload_digest="4"*64)
    assert authority_checkpoint(old) == before



def test_authority_guard_modes_cannot_be_combined(tmp_path):
    from cogcontinuum_federation.ownership import authority_checkpoint

    path = tmp_path / "authority.db"
    CommitmentCoordinator(path)
    checkpoint = authority_checkpoint(path)
    with pytest.raises(ValueError, match="either an online anchor"):
        CommitmentCoordinator.open_existing(
            path, anchor=_TestAuthorityAnchor(checkpoint), expected_checkpoint=checkpoint)
