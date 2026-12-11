from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sqlite3

import pytest

from cogcontinuum_federation.identity import new_key, private_bytes, load_private, public_hex, subject_id
from cogcontinuum_federation.ledger import FederationLedger
from cogcontinuum_federation.protocol import canonical, digest, inspect, make_payload, seal, verify
from cogcontinuum_federation.ownership import CommitmentCoordinator
from memory_server.cognitive_continuity import passport
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB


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
        a.authorize(channel=channel, peer_key=public_hex(kb), project=p, direction="send")
        b.authorize(channel=channel, peer_key=public_hex(ka), project=q, direction="receive")
        yield ka, kb, a, b, sa, sb, p, q, other, channel
    finally:
        left.close()
        right.close()


def put(store, project, name="method", value="Synthetic method", revision=0):
    return store.put(project, name, "method", value, "Synthetic rationale",
                     ["synthetic-ref"], expected_revision=revision)


def send(key, ledger, channel, bundle):
    prepared = ledger.prepare_send(channel, bundle)
    raw = ledger.publish(key, channel, bundle, approved_digest=prepared["approval"])
    return prepared, raw


def receive(ledger, raw):
    prepared = ledger.prepare_receive(raw)
    return ledger.receive(raw, approved_digest=prepared["approval"])


def apply(ledger, store, channel, identity):
    prepared = ledger.prepare_apply(channel, identity)
    return ledger.apply(store, channel, identity, approved_digest=prepared["approval"])


def test_signed_file_exchange_restart_replay_and_scope(nodes, tmp_path):
    ka, kb, a, b, sa, sb, p, q, other, channel = nodes
    assert public_hex(load_private(private_bytes(ka))) == public_hex(ka)
    old = put(sa, p)
    secret = put(sa, p, "unselected")
    bundle = passport(sa, p, asset_ids=["method"])
    first, raw = send(ka, a, channel, bundle)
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
    second, packet = send(ka, a, channel, passport(sa, p, asset_ids=["method"]))
    assert second["payload"]["previous"] == first["event_id"]
    receive(b, packet)
    assert apply(b, sb, channel, second["event_id"])["import"]["inserted"] == 1
    assert sb.recall_revision(q, ref(old))["current"]["digest"] == new["digest"]


def test_tampering_unknown_peer_wrong_recipient_and_approval(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    bundle = passport(sa, p, asset_ids=["method"])
    prepared = a.prepare_send(channel, bundle)
    with pytest.raises(ValueError, match="unapproved"):
        a.publish(ka, channel, bundle, approved_digest="0"*64)
    _, raw = send(ka, a, channel, bundle)
    with pytest.raises(ValueError):
        a.publish(ka, channel, bundle, approved_digest=prepared["approval"])
    changed = deepcopy(inspect(raw))
    changed["payload"]["bundle"]["payload"]["assets"][0]["payload"]["statement"] = "Changed"
    changed["payload"]["bundle"]["digest"] = digest(changed["payload"]["bundle"]["payload"])
    changed["event_id"] = digest(changed["payload"])
    with pytest.raises(ValueError):
        b.prepare_receive(canonical(changed))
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
    bundle = passport(sa, p, asset_ids=["method"])
    first, raw1 = send(ka, a, channel, bundle)
    put(sa, p, value="Revision two", revision=1)
    second, raw2 = send(ka, a, channel, passport(sa, p, asset_ids=["method"]))
    with pytest.raises(ValueError, match="causal parent"):
        receive(b, raw2)
    receive(b, raw1)
    receive(b, raw2)
    with pytest.raises(ValueError, match="Earlier"):
        b.prepare_apply(channel, second["event_id"])
    fork = make_payload(a.subject, b.subject, channel, 1, None, second["payload"]["bundle"])
    with pytest.raises(ValueError, match="Conflicting"):
        receive(b, seal(ka, fork))
    apply(b, sb, channel, first["event_id"])
    apply(b, sb, channel, second["event_id"])


def test_revocation_is_durable_and_stops_pending_import(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    old = put(sa, p)
    first, raw = send(ka, a, channel, passport(sa, p, asset_ids=["method"]))
    receive(b, raw)
    approval = b.prepare_apply(channel, first["event_id"])["approval"]
    b.revoke(channel)
    b = FederationLedger(b.path, public_hex(kb))
    with pytest.raises(ValueError, match="No active"):
        b.apply(sb, channel, first["event_id"], approved_digest=approval)
    with pytest.raises(ValueError, match="No active"):
        receive(b, raw)
    with pytest.raises(ValueError, match="reuse"):
        b.authorize(channel=channel, peer_key=public_hex(ka), project=q, direction="receive")
    assert sb.recall_revision(q, ref(old)) is None
    a.revoke(channel)
    with pytest.raises(ValueError, match="No active"):
        a.read_outbound(channel, first["event_id"], approved_digest=first["approval"])


def test_core_conflict_rolls_back_and_keeps_disagreement(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    new = put(sa, p, "a-new")
    put(sa, p, "z-conflict", "Source version")
    local = put(sb, q, "z-conflict", "Independent local version")
    first, raw = send(ka, a, channel, passport(sa, p, asset_ids=["a-new", "z-conflict"]))
    receive(b, raw)
    with pytest.raises(ValueError, match="revision conflict"):
        apply(b, sb, channel, first["event_id"])
    assert sb.recall_revision(q, ref(new)) is None
    assert sb.recall_revision(q, ref(local)) is not None
    assert receive(b, raw)["status"] == "pending"


def test_crash_window_recovery_reuses_idempotent_core_import(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    old = put(sa, p)
    first, raw = send(ka, a, channel, passport(sa, p, asset_ids=["method"]))
    receive(b, raw)
    # Force the final federation journal update to fail after the core commits.
    with sqlite3.connect(b.path) as c:
        c.execute("""CREATE TRIGGER fail_receipt BEFORE UPDATE OF applied ON events
            BEGIN SELECT RAISE(ABORT,'synthetic crash window'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        apply(b, sb, channel, first["event_id"])
    assert sb.recall_revision(q, ref(old)) is not None
    assert receive(b, raw)["status"] == "pending"
    with sqlite3.connect(b.path) as c:
        c.execute("DROP TRIGGER fail_receipt")
    assert apply(b, sb, channel, first["event_id"])["import"]["unchanged"] == 1


def test_concurrent_outbound_approval_only_one_winner(nodes):
    ka, kb, a, b, sa, sb, p, q, _, channel = nodes
    put(sa, p)
    bundle = passport(sa, p, asset_ids=["method"])
    approval = a.prepare_send(channel, bundle)["approval"]
    def attempt(_):
        try:
            a.publish(ka, channel, bundle, approved_digest=approval)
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
