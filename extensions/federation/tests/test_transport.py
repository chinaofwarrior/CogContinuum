from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import ipaddress
import socket
import ssl
import json
import os
import subprocess
import sys

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from cogcontinuum_federation.identity import new_key, public_hex
from cogcontinuum_federation.ledger import FederationLedger
from cogcontinuum_federation.transport import (
    certificate_digest, client_tls, make_offer, prepare_receive,
    prepare_send, receive_once, send_once, server_tls,
)
from memory_server.cognitive_store import CognitiveStore
from memory_server.db import MemoryDB


@pytest.fixture
def tls_material(tmp_path):
    return _tls_material(tmp_path)


@pytest.fixture
def etcd_tls_material(tmp_path):
    return _tls_material(tmp_path, gateway_client=True)


def _tls_material(tmp_path, *, gateway_client=False):
    # Fresh fictional local test CA and short-lived leaf certificates.
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic test CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - timedelta(minutes=5))
          .not_valid_after(now + timedelta(hours=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .sign(ca_key, hashes.SHA256()))
    ca_path = tmp_path / "ca.pem"
    ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))

    def leaf(name, usage, *, common_name=True):
        key = ec.generate_private_key(ec.SECP256R1())
        # Auth-enabled etcd JSON gateways reject client leaves with a CN.
        # Keep the dedicated gateway identities nonempty without a CN.
        oid = NameOID.COMMON_NAME if common_name else NameOID.ORGANIZATION_NAME
        subject = x509.Name([x509.NameAttribute(oid, name)])
        usages = [usage]
        if gateway_client and usage == ExtendedKeyUsageOID.SERVER_AUTH:
            # etcd 3.5's embedded gateway dials its own gRPC listener using
            # the server TLS config, so the server leaf also authenticates
            # as a client on this private internal connection.
            usages.append(ExtendedKeyUsageOID.CLIENT_AUTH)
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5))
                   .not_valid_after(now + timedelta(hours=1))
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .add_extension(x509.ExtendedKeyUsage(usages), critical=False))
        if usage == ExtendedKeyUsageOID.SERVER_AUTH:
            builder = builder.add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]), critical=False)
        cert = builder.sign(ca_key, hashes.SHA256())
        cert_path, key_path = tmp_path / (name + ".pem"), tmp_path / (name + ".key")
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        return {"ca_file": ca_path, "cert_file": cert_path, "key_file": key_path}

    client = leaf("synthetic-client", ExtendedKeyUsageOID.CLIENT_AUTH,
                  common_name=not gateway_client)
    server = leaf("synthetic-server", ExtendedKeyUsageOID.SERVER_AUTH,
                  common_name=not gateway_client)
    return (client_tls(**client), server_tls(**server),
            certificate_digest(client["cert_file"]), certificate_digest(server["cert_file"]))


@pytest.fixture
def exchange(tmp_path):
    akey, bkey = new_key(), new_key()
    a = FederationLedger(tmp_path / "a-ledger.db", public_hex(akey))
    b = FederationLedger(tmp_path / "b-ledger.db", public_hex(bkey))
    ad, bd = MemoryDB(str(tmp_path / "a-core.db")), MemoryDB(str(tmp_path / "b-core.db"))
    try:
        sa, sb = CognitiveStore(ad), CognitiveStore(bd)
        p = ad.create_project("synthetic-source")["id"]
        q = bd.create_project("synthetic-destination")["id"]
        channel = "d" * 64
        a.authorize(sa, channel=channel, peer_key=public_hex(bkey), project=p, direction="send")
        b.authorize(sb, channel=channel, peer_key=public_hex(akey), project=q, direction="receive")
        revision = sa.put(p, "rule", "constraint", "Synthetic constraint",
                          "Synthetic rationale", ["synthetic-ref"])
        selection = {"asset_ids": ["rule"]}
        prepared = a.prepare_send(sa, channel, **selection)
        wire = a.publish(akey, sa, channel, approved_digest=prepared["approval"], **selection)
        yield public_hex(akey), b, sb, q, revision, channel, wire, a, prepared["approval"]
    finally:
        ad.close()
        bd.close()


def _offer(listener, origin, wire, tls_material):
    _, _, client_cert, server_cert = tls_material
    host, port = listener.getsockname()
    return make_offer(wire, origin_key=origin, host=host, port=port,
                      client_cert=client_cert, server_cert=server_cert)


def test_mtls_socket_delivery_then_separate_core_review(exchange, tls_material, tmp_path, monkeypatch):
    origin, b, sb, q, revision, channel, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    path = tmp_path / "quarantine.json"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        from cogcontinuum_federation.transport import _send_owner
        original_ack = a._record_transport_ack

        def verify_owner_until_ack(*args, **kwargs):
            with pytest.raises(ValueError):
                with _send_owner(a, prepare_send(offer)):
                    pytest.fail("Ownership released before ACK transaction")
            return original_ack(*args, **kwargs)

        monkeypatch.setattr(a, "_record_transport_ack", verify_owner_until_ack)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                receive_once, listener, offer, path, context=server,
                approved_digest=prepare_receive(offer, path), timeout=10)
            sent = send_once(a, offer, outbound_approval=outbound, context=client,
                             approved_digest=prepare_send(offer), timeout=10)
            received = future.result(timeout=12)
    assert sent["status"] == "peer_file_acknowledged"
    assert FederationLedger.local_status(a.path, origin)["active"]["outbox_ack_recorded"] == 1
    assert FederationLedger.local_status(b.path, b._local_public_key)["active"]["inbox"]["pending"] == 0
    assert received["status"] == "quarantine_file_published"
    assert path.read_bytes() == wire
    exact = "cognitive:{asset_id}@{revision}:{digest}".format(**revision)
    # Transport cannot write cognition or claim the inbox/import is complete.
    assert sb.recall_revision(q, exact) is None
    with pytest.raises(ValueError, match="Unknown received"):
        b.prepare_apply(sb, channel, offer["event_id"])
    reviewed = b.prepare_receive(path.read_bytes())
    pending = b.receive(path.read_bytes(), approved_digest=reviewed["approval"])
    assert pending["status"] == "pending"
    approved = b.prepare_apply(sb, channel, pending["event_id"])
    assert b.apply(sb, channel, pending["event_id"],
                   approved_digest=approved["approval"])["status"] == "applied"
    assert sb.recall_revision(q, exact)["asset"]["digest"] == revision["digest"]
    with pytest.raises(ValueError, match="already exists"):
        prepare_receive(offer, path)


def test_peer_certificate_pin_is_mandatory(exchange, tls_material, tmp_path):
    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    path = tmp_path / "blocked.json"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = dict(_offer(listener, origin, wire, tls_material), client_cert="0"*64)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                receive_once, listener, offer, path, context=server,
                approved_digest=prepare_receive(offer, path), timeout=10)
            with pytest.raises((OSError, ValueError)):
                send_once(a, offer, outbound_approval=outbound, context=client,
                          approved_digest=prepare_send(offer), timeout=10)
            with pytest.raises(ValueError, match="certificate pin mismatch"):
                future.result(timeout=12)
    assert not path.exists()
    assert FederationLedger.local_status(a.path, origin)["active"]["outbox_ack_recorded"] == 0


def test_unapproved_and_nonprivate_transfer_fails_before_io(exchange, tls_material, tmp_path):
    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, server, client_pin, server_pin = tls_material
    with pytest.raises(ValueError, match="Public"):
        make_offer(wire, origin_key=origin, host="8.8.8.8", port=443,
                   client_cert=client_pin, server_cert=server_pin)
    path = tmp_path / "no-write.json"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        with pytest.raises(ValueError, match="Unapproved"):
            send_once(a, offer, outbound_approval=outbound, context=client, approved_digest="0"*64)
        with pytest.raises(ValueError, match="Unapproved"):
            receive_once(listener, offer, path, context=server, approved_digest="0"*64)
        changed_offer = dict(offer, wire_sha256="0"*64)
        with pytest.raises(ValueError, match="Wire differs"):
            send_once(a, changed_offer, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(changed_offer))
        with pytest.raises(ValueError, match="Unapproved outbound recovery"):
            send_once(a, offer, outbound_approval="0"*64, context=client,
                      approved_digest=prepare_send(offer))
        with pytest.raises(ValueError, match="Scoped federation outbox required"):
            send_once(wire, offer, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(offer))
        insecure = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        insecure.check_hostname = False
        insecure.verify_mode = ssl.CERT_NONE
        with pytest.raises(ValueError, match="mutually authenticated"):
            send_once(a, offer, outbound_approval=outbound, context=insecure, approved_digest=prepare_send(offer))
    assert not path.exists()


def test_revoked_outbox_cannot_start_transfer(exchange, tls_material):
    origin, _, _, _, _, channel, wire, a, outbound = exchange
    client, _, _, _ = tls_material
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        a.revoke(channel)
        with pytest.raises(ValueError, match="No active scoped grant"):
            send_once(a, offer, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(offer), timeout=1)
        # No connection, even though the caller retained signed bytes and
        # both previously valid approval digests.
        listener.setblocking(False)
        with pytest.raises(BlockingIOError):
            listener.accept()


def test_wrong_server_pin_releases_no_wire(exchange, tls_material, monkeypatch):
    from cogcontinuum_federation import transport

    # Observe the actual application-write boundary independently of the
    # platform-dependent TLS shutdown seen by the peer. Still forward writes
    # so a regression cannot be hidden by the instrumentation.
    writes = []
    original_write = transport._write

    def record_write(connection, raw, deadline):
        writes.append(raw)
        return original_write(connection, raw, deadline)

    monkeypatch.setattr(transport, "_write", record_write)
    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = dict(_offer(listener, origin, wire, tls_material), server_cert="0"*64)

        def observe():
            listener.settimeout(10)
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(10)
                with server.wrap_socket(connection, server_side=True) as tls:
                    try:
                        return tls.recv(4)
                    except (BrokenPipeError, ConnectionResetError):
                        # The client aborts after the TLS handshake. OpenSSL
                        # may report a failed protocol write instead of EOF.
                        return b""

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(observe)
            with pytest.raises(ValueError, match="certificate pin mismatch"):
                send_once(a, offer, outbound_approval=outbound, context=client,
                          approved_digest=prepare_send(offer), timeout=10)
            assert future.result(timeout=12) == b""
        assert writes == []  # Neither the length prefix nor payload was sent.


def _cli(*args, check=True):
    return subprocess.run([sys.executable, "-m", "cogcontinuum_federation.cli", *args],
                          capture_output=True, text=True, timeout=20, check=check)


def test_independent_cli_processes_transfer_then_restart_and_import(exchange, tls_material, tmp_path):
    from cogcontinuum_federation.protocol import canonical

    origin, b, sb, q, revision, channel, wire, a, outbound = exchange
    # Reserve a local test endpoint; the receiver process owns the actual socket.
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        offer = _offer(reservation, origin, wire, tls_material)
    offer_path, output = tmp_path / "offer.json", tmp_path / "cli-quarantine.json"
    offer_path.write_bytes(canonical(offer))
    common = ["--offer", str(offer_path)]
    receive_review = json.loads(_cli("receive-review", *common, "--output", str(output)).stdout)
    send_review = json.loads(_cli("send-review", *common).stdout)
    assert receive_review["status"] == send_review["status"] == "review_only"
    assert not output.exists()
    assert sb.recall_revision(q, "cognitive:{asset_id}@{revision}:{digest}".format(**revision)) is None

    def material(name):
        return ["--ca", str(tmp_path / "ca.pem"), "--cert", str(tmp_path / (name + ".pem")),
                "--key", str(tmp_path / (name + ".key")), "--timeout", "10"]

    receiver = subprocess.Popen(
        [sys.executable, "-m", "cogcontinuum_federation.cli", "receive", *common,
         "--output", str(output), "--approved-digest", receive_review["approval"],
         *material("synthetic-server")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            ready = executor.submit(receiver.stdout.readline).result(timeout=15)
        assert json.loads(ready)["status"] == "listening_for_approved_event"
        sent = _cli("send", *common, "--ledger", a.path, "--local-public-key", origin,
                    "--outbound-approval", outbound, "--approved-digest", send_review["approval"],
                    *material("synthetic-client"))
        assert json.loads(sent.stdout)["status"] == "peer_file_acknowledged"
        rest, err = receiver.communicate(timeout=15)
        assert receiver.returncode == 0, err
        assert json.loads(rest)["status"] == "quarantine_file_published"
    finally:
        if receiver.poll() is None:
            receiver.kill()
        receiver.communicate(timeout=15)
    assert output.read_bytes() == wire
    # Recovery is also reachable through independent CLI processes. The new
    # approval is bound to the existing-file action, not the initial receive.
    recovery = json.loads(_cli("receive-review", *common, "--output", str(output),
                               "--recover-existing").stdout)
    assert recovery["recover_existing"] is True
    assert recovery["approval"] != receive_review["approval"]
    receiver = subprocess.Popen(
        [sys.executable, "-m", "cogcontinuum_federation.cli", "receive", *common,
         "--output", str(output), "--recover-existing", "--approved-digest", recovery["approval"],
         *material("synthetic-server")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            ready = executor.submit(receiver.stdout.readline).result(timeout=15)
        assert json.loads(ready)["status"] == "listening_for_approved_event"
        sent = _cli("send", *common, "--ledger", a.path, "--local-public-key", origin,
                    "--outbound-approval", outbound, "--approved-digest", send_review["approval"],
                    *material("synthetic-client"))
        assert json.loads(sent.stdout)["status"] == "peer_file_acknowledged"
        rest, err = receiver.communicate(timeout=15)
        assert receiver.returncode == 0, err
        assert json.loads(rest)["status"] == "quarantine_file_reacknowledged"
    finally:
        if receiver.poll() is None:
            receiver.kill()
        receiver.communicate(timeout=15)
    assert output.read_bytes() == wire
    import sqlite3
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT * FROM transport_acks").fetchall() == [
            (offer["event_id"], send_review["approval"])]
    assert json.loads(_cli("status", "--ledger", a.path,
                           "--local-public-key", origin).stdout)["active"]["outbox_ack_recorded"] == 1
    exact = "cognitive:{asset_id}@{revision}:{digest}".format(**revision)
    assert sb.recall_revision(q, exact) is None  # ACK cannot authorize import.
    # Reopen durable receiver state after the transport process exits.
    b = FederationLedger(b.path, b._local_public_key)
    incoming = b.prepare_receive(wire)
    pending = b.receive(wire, approved_digest=incoming["approval"])
    review = b.prepare_apply(sb, channel, pending["event_id"])
    assert b.apply(sb, channel, pending["event_id"], approved_digest=review["approval"])["status"] == "applied"
    assert b.apply(sb, channel, pending["event_id"], approved_digest=review["approval"])["status"] == "already_applied"
    restarted_db = MemoryDB(str(tmp_path / "b-core.db"))
    try:
        assert CognitiveStore(restarted_db).recall_revision(q, exact)["asset"]["digest"] == revision["digest"]
    finally:
        restarted_db.close()


def test_cli_bounds_offer_without_private_logs(tmp_path):
    offer_path = tmp_path / "sensitive-offer.json"
    offer_path.write_bytes(b"x" * 16385)
    result = _cli("send-review", "--offer", str(offer_path), check=False)
    assert result.returncode == 1
    assert json.loads(result.stdout)["status"] == "failed"
    assert str(offer_path) not in result.stdout + result.stderr
    assert not result.stderr


def test_cli_invalid_approval_opens_no_listener(exchange, tls_material, tmp_path):
    from cogcontinuum_federation.protocol import canonical

    origin, _, _, _, _, _, wire, _, _ = exchange
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        offer = _offer(reservation, origin, wire, tls_material)
        offer_path = tmp_path / "unapproved.json"
        offer_path.write_bytes(canonical(offer))
        output = tmp_path / "must-not-exist.json"
        # The endpoint is still occupied. A permission refusal must happen
        # before even attempting to bind it or loading absent TLS files.
        result = _cli("receive", "--offer", str(offer_path), "--output", str(output),
                      "--approved-digest", "0" * 64, "--ca", "absent-ca.pem",
                      "--cert", "absent-cert.pem", "--key", "absent-key.pem", check=False)
    assert result.returncode == 1
    assert json.loads(result.stdout)["status"] == "failed"
    assert "listening" not in result.stdout
    assert not output.exists()


def test_cli_revocation_blocks_new_connection(exchange, tls_material, tmp_path):
    from cogcontinuum_federation.protocol import canonical

    origin, _, _, _, _, channel, wire, a, outbound = exchange
    offer_path = tmp_path / "revoked-offer.json"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        offer_path.write_bytes(canonical(offer))
        approval = json.loads(_cli("send-review", "--offer", str(offer_path)).stdout)["approval"]
        a.revoke(channel)
        result = _cli("send", "--offer", str(offer_path), "--ledger", a.path,
                      "--local-public-key", origin, "--outbound-approval", outbound,
                      "--approved-digest", approval, "--ca", str(tmp_path / "ca.pem"),
                      "--cert", str(tmp_path / "synthetic-client.pem"),
                      "--key", str(tmp_path / "synthetic-client.key"), check=False)
        assert result.returncode == 1
        listener.setblocking(False)
        with pytest.raises(BlockingIOError):
            listener.accept()


def test_lost_ack_requires_explicit_recovery_without_rewriting(exchange, tls_material, tmp_path, monkeypatch):
    from cogcontinuum_federation import transport

    origin, b, sb, q, revision, channel, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    path = tmp_path / "recover.json"
    original_write = transport._write

    def drop_ack(connection, raw, deadline):
        if raw.startswith(transport._ACK):
            raise ConnectionError("Synthetic lost acknowledgement")
        return original_write(connection, raw, deadline)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        normal = prepare_receive(offer, path)
        with monkeypatch.context() as patch:
            patch.setattr(transport, "_write", drop_ack)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(receive_once, listener, offer, path, context=server,
                                         approved_digest=normal, timeout=10)
                with pytest.raises((ValueError, OSError)):
                    send_once(a, offer, outbound_approval=outbound, context=client,
                              approved_digest=prepare_send(offer), timeout=10)
                with pytest.raises(ConnectionError, match="lost acknowledgement"):
                    future.result(timeout=12)
        assert path.read_bytes() == wire
        assert FederationLedger.local_status(a.path, origin)["active"]["outbox_ack_recorded"] == 0
        before = path.stat()
        with pytest.raises(ValueError, match="already exists"):
            prepare_receive(offer, path)
        recovery = prepare_receive(offer, path, recover_existing=True)
        assert recovery != normal
        with pytest.raises(ValueError, match="Unapproved"):
            receive_once(listener, offer, path, context=server, approved_digest=normal,
                         recover_existing=True, timeout=1)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(receive_once, listener, offer, path, context=server,
                                     approved_digest=recovery, recover_existing=True, timeout=10)
            sent = send_once(a, offer, outbound_approval=outbound, context=client,
                             approved_digest=prepare_send(offer), timeout=10)
            assert sent["status"] == "peer_file_acknowledged"
            assert future.result(timeout=12)["status"] == "quarantine_file_reacknowledged"
    assert FederationLedger.local_status(a.path, origin)["active"]["outbox_ack_recorded"] == 1
    after = path.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert path.read_bytes() == wire
    assert sb.recall_revision(q, "cognitive:{asset_id}@{revision}:{digest}".format(**revision)) is None
    with pytest.raises(ValueError, match="Unknown received"):
        b.prepare_apply(sb, channel, offer["event_id"])


def test_recovery_refuses_missing_tampered_and_nonprivate_files(exchange, tls_material, tmp_path):
    origin, _, _, _, _, _, wire, _, _ = exchange
    path = tmp_path / "existing.json"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        offer = _offer(listener, origin, wire, tls_material)
    with pytest.raises(FileNotFoundError):
        prepare_receive(offer, path, recover_existing=True)
    path.write_bytes(b"not the approved wire")
    path.chmod(0o600)
    with pytest.raises(ValueError):
        prepare_receive(offer, path, recover_existing=True)
    assert path.read_bytes() == b"not the approved wire"
    if os.name == "posix":
        path.write_bytes(wire)
        path.chmod(0o644)
        with pytest.raises(ValueError, match="Private regular"):
            prepare_receive(offer, path, recover_existing=True)
        path.chmod(0o600)
        link = tmp_path / "link.json"
        link.symlink_to(path)
        with pytest.raises(ValueError, match="Regular quarantine"):
            prepare_receive(offer, link, recover_existing=True)


def test_local_status_cli_distinguishes_durable_states_without_disclosure(exchange, tmp_path):
    import sqlite3

    origin, b, sb, q, revision, channel, wire, a, outbound = exchange

    def status(ledger):
        result = _cli("status", "--ledger", ledger.path,
                      "--local-public-key", ledger._local_public_key)
        for private in (ledger.path, ledger.subject, channel, q, origin,
                        revision["digest"], outbound, "Synthetic constraint"):
            assert private not in result.stdout
        return json.loads(result.stdout)

    source = status(a)
    assert source["status"] == "local_ledger_snapshot"
    assert source["active"]["outbox_published"] == 1
    assert source["active"]["send_grants"] == 1
    assert source["active"]["outbox_ack_recorded"] == 0
    assert "acknowledged" not in json.dumps(source)
    assert status(b)["active"]["inbox"]["pending"] == 0
    review = b.prepare_receive(wire)
    event = b.receive(wire, approved_digest=review["approval"])
    event_id = event["event_id"]
    assert status(b)["active"]["inbox"]["pending"] == 1

    # Simulate a durable attempt whose Core outcome is not yet known.
    with sqlite3.connect(b.path) as conn:
        conn.execute("UPDATE events SET apply_attempts=1 WHERE event_id=?", (event_id,))
    before = open(b.path, "rb").read()
    snapshot = status(b)["active"]["inbox"]
    assert snapshot == {"pending": 0, "reconcile_required": 1, "applied": 0, "declined": 0}
    assert open(b.path, "rb").read() == before
    approval = b.prepare_apply(sb, channel, event_id)["approval"]
    b.apply(sb, channel, event_id, approved_digest=approval)
    assert status(b)["active"]["inbox"]["applied"] == 1
    b.revoke(channel)
    result = status(b)
    assert result["active"]["inbox"]["applied"] == 0
    assert result["revoked"]["inbox"]["applied"] == 1
    assert result["revoked"]["receive_grants"] == 1
    a.revoke(channel)
    assert status(a)["revoked"]["outbox_published"] == 1


def test_local_status_refuses_missing_wrong_identity_and_insecure_ledger(exchange, tmp_path):
    origin, b, _, _, _, _, _, a, _ = exchange

    def refused(path, key):
        result = _cli("status", "--ledger", str(path), "--local-public-key", key, check=False)
        assert result.returncode == 1
        assert json.loads(result.stdout) == {
            "status": "failed", "reason": "Ledger status unavailable; review local configuration"}
        assert not result.stderr

    missing = tmp_path / "missing-status.db"
    refused(missing, origin)
    assert not missing.exists()
    refused(b.path, origin)
    if os.name == "posix":
        link = tmp_path / "status-link.db"
        link.symlink_to(a.path)
        refused(link, origin)
        os.chmod(a.path, 0o644)
        try:
            refused(a.path, origin)
        finally:
            os.chmod(a.path, 0o600)


def test_ack_commit_failure_requires_recovery_and_revocation_retains_history(exchange, tls_material, tmp_path, monkeypatch):
    origin, _, _, _, _, channel, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    path = tmp_path / "ack-commit-failure.json"

    def fail_commit(*args, **kwargs):
        raise OSError("Synthetic local receipt write failure")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        with monkeypatch.context() as patch:
            patch.setattr(a, "_record_transport_ack", fail_commit)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(receive_once, listener, offer, path, context=server,
                                         approved_digest=prepare_receive(offer, path), timeout=10)
                with pytest.raises(OSError, match="receipt write failure"):
                    send_once(a, offer, outbound_approval=outbound, context=client,
                              approved_digest=prepare_send(offer), timeout=10)
                assert future.result(timeout=12)["status"] == "quarantine_file_published"
        assert path.read_bytes() == wire
        assert FederationLedger.local_status(a.path, origin)["active"]["outbox_ack_recorded"] == 0

        snapshot = FederationLedger(a.path, origin).local_status(a.path, origin)["active"]
        assert snapshot["transport_offers_started"] == 1
        assert snapshot["transport_offers_unconfirmed"] == 1

        # Revoke only after this independently approved recovery was admitted.
        original_record = a._record_transport_ack
        def record_after_revoke(*args, **kwargs):
            a.revoke(channel)
            return original_record(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(a, "_record_transport_ack", record_after_revoke)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(receive_once, listener, offer, path, context=server,
                                         approved_digest=prepare_receive(offer, path, recover_existing=True),
                                         recover_existing=True, timeout=10)
                assert send_once(a, offer, outbound_approval=outbound, context=client,
                                 approved_digest=prepare_send(offer), timeout=10)["status"] == "peer_file_acknowledged"
                assert future.result(timeout=12)["status"] == "quarantine_file_reacknowledged"
        reopened = FederationLedger(a.path, origin)
        status = reopened.local_status(a.path, origin)
        assert status["active"]["outbox_ack_recorded"] == 0
        assert status["revoked"]["outbox_ack_recorded"] == 1
        assert status["revoked"]["transport_offers_started"] == 1
        assert status["revoked"]["transport_offers_unconfirmed"] == 0
        with pytest.raises(ValueError, match="No active scoped grant"):
            send_once(reopened, offer, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(offer), timeout=1)


def test_status_does_not_migrate_legacy_receipt_schema(exchange):
    import sqlite3
    origin, _, _, _, _, _, _, a, _ = exchange
    with sqlite3.connect(a.path) as conn:
        conn.execute("DROP TABLE transport_acks")
    assert FederationLedger.local_status(a.path, origin)["active"]["outbox_ack_recorded"] == 0
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='transport_acks'").fetchone() is None
    FederationLedger(a.path, origin)
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM transport_acks").fetchone() == (0,)


def test_revocation_cli_round_trip_and_reciprocal_closure(tmp_path):
    from cogcontinuum_federation.identity import private_bytes

    ka, kb = new_key(), new_key()
    a = FederationLedger(tmp_path / "closure-a.db", public_hex(ka))
    b = FederationLedger(tmp_path / "closure-b.db", public_hex(kb))
    ad = MemoryDB(str(tmp_path / "closure-core-a.db"))
    bd = MemoryDB(str(tmp_path / "closure-core-b.db"))
    try:
        channel = "e" * 64
        p, q = ad.create_project("fictional A")["id"], bd.create_project("fictional B")["id"]
        a.authorize(CognitiveStore(ad), channel=channel, peer_key=public_hex(kb),
                    project=p, direction="send")
        b.authorize(CognitiveStore(bd), channel=channel, peer_key=public_hex(ka),
                    project=q, direction="receive")
        a.revoke(channel)

        def common(ledger):
            return ("--ledger", ledger.path, "--local-public-key", ledger._local_public_key)

        def export(source, key, filename):
            keyfile = tmp_path / (filename + ".key")
            keyfile.write_bytes(private_bytes(key))
            keyfile.chmod(0o600)
            output = tmp_path / filename
            args = (*common(source), "--channel", channel, "--output", str(output))
            review = json.loads(_cli("revocation-export-review", *args).stdout)
            assert not output.exists()
            assert review["status"] == "review_only"
            wrong = _cli("revocation-export", *args, "--signing-key", str(keyfile),
                         "--approved-digest", "0"*64, check=False)
            assert wrong.returncode == 1 and not output.exists()
            if os.name == "posix":
                keyfile.chmod(0o644)
                refused = _cli("revocation-export", *args, "--signing-key", str(keyfile),
                               "--approved-digest", review["approval"], check=False)
                assert refused.returncode == 1 and not output.exists()
                keyfile.chmod(0o600)
            run = (*args, "--signing-key", str(keyfile), "--approved-digest", review["approval"])
            result = _cli("revocation-export", *run)
            assert json.loads(result.stdout) == {"status": "revocation_file_published"}
            before = output.read_bytes()
            assert _cli("revocation-export", *run, check=False).returncode == 1
            assert output.read_bytes() == before
            return output

        def accept(target, notice):
            args = (*common(target), "--notice", str(notice))
            review = json.loads(_cli("revocation-accept-review", *args).stdout)
            assert review["status"] == "review_only"
            prior = FederationLedger.local_status(target.path, target._local_public_key)
            refused = _cli("revocation-accept", *args, "--approved-digest", "0"*64, check=False)
            assert refused.returncode == 1 and not refused.stderr
            assert str(notice) not in refused.stdout and channel not in refused.stdout
            assert FederationLedger.local_status(target.path, target._local_public_key) == prior
            if os.name == "posix":
                link = notice.with_suffix(".link")
                link.symlink_to(notice)
                assert _cli("revocation-accept-review", *common(target), "--notice",
                            str(link), check=False).returncode == 1
            run = (*args, "--approved-digest", review["approval"])
            for _ in range(2):
                assert json.loads(_cli("revocation-accept", *run).stdout) == {
                    "status": "peer_closure_recorded"}
            status = json.loads(_cli("status", *common(target)).stdout)
            assert status["active"]["peer_closure_recorded"] == 0
            assert status["revoked"]["peer_closure_recorded"] == 1

        first = export(a, ka, "closure-a.json")
        accept(b, first)
        assert FederationLedger.local_status(a.path, public_hex(ka))["revoked"]["peer_closure_recorded"] == 0
        # The already-closed receiver may separately approve its reciprocal
        # notice. This attests closure, not receipt of a particular packet.
        second = export(b, kb, "closure-b.json")
        accept(a, second)
    finally:
        ad.close()
        bd.close()


def test_status_does_not_migrate_legacy_revocation_schema(exchange):
    import sqlite3
    origin, _, _, _, _, _, _, a, _ = exchange
    with sqlite3.connect(a.path) as conn:
        conn.execute("DROP TABLE remote_revocations")
    assert FederationLedger.local_status(a.path, origin)["revoked"]["peer_closure_recorded"] == 0
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='remote_revocations'").fetchone() is None


def test_closed_channel_notice_mtls_and_recovery(exchange, tls_material, tmp_path, monkeypatch):
    import sqlite3
    from cogcontinuum_federation.protocol import canonical, revocation_payload, seal_revocation
    from cogcontinuum_federation.transport import make_closure_offer, prepare_recovery, prepare_recovery_attempt

    # The exchange fixture does not expose its signing key; use an independent
    # fictional pair so both ledger directions and notice identity are explicit.
    ka, kb = new_key(), new_key()
    a = FederationLedger(tmp_path / "terminal-a.db", public_hex(ka))
    b = FederationLedger(tmp_path / "terminal-b.db", public_hex(kb))
    ad, bd = MemoryDB(str(tmp_path / "terminal-core-a.db")), MemoryDB(str(tmp_path / "terminal-core-b.db"))
    try:
        p, q = ad.create_project("synthetic A")["id"], bd.create_project("synthetic B")["id"]
        channel = "a" * 64
        a.authorize(CognitiveStore(ad), channel=channel, peer_key=public_hex(kb), project=p, direction="send")
        b.authorize(CognitiveStore(bd), channel=channel, peer_key=public_hex(ka), project=q, direction="receive")
        raw = seal_revocation(ka, revocation_payload(a.subject, b.subject, channel, "send"))
        client, server, client_pin, server_pin = tls_material
        path = tmp_path / "terminal.json"
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            host, port = listener.getsockname()
            offer = make_closure_offer(raw, origin_key=public_hex(ka), host=host, port=port,
                                       client_cert=client_pin, server_cert=server_pin)
            approval = prepare_send(offer)
            with pytest.raises(ValueError, match="Revoke locally"):
                send_once(a, offer, notice=raw, context=client, approved_digest=approval)
            a.revoke(channel)
            review = a.prepare_revocation_export(channel)
            assert raw == a.export_revocation(ka, channel, approved_digest=review["approval"])
            with pytest.raises(ValueError, match="Unapproved"):
                send_once(a, offer, notice=raw, context=client, approved_digest="0"*64)
            with pytest.raises(ValueError):
                send_once(a, offer, notice=exchange[6], context=client, approved_digest=approval)
            with pytest.raises(ValueError, match="Exact signed closure"):
                send_once(a, offer, outbound_approval="0"*64, context=client, approved_digest=approval)

            for recovery in (False, True):
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(receive_once, listener, offer, path, context=server,
                        approved_digest=prepare_receive(offer, path, recover_existing=recovery),
                        recover_existing=recovery, timeout=10)
                    result = send_once(a, offer, notice=raw, context=client,
                                       approved_digest=approval, timeout=10)
                    assert result["status"] == "peer_closure_file_acknowledged"
                    assert future.result(timeout=12)["status"] == (
                        "closure_file_reacknowledged" if recovery else "closure_file_published")
                assert path.read_bytes() == raw
                snapshot = FederationLedger.local_status(a.path, public_hex(ka))["revoked"]
                assert snapshot["closure_ack_recorded"] == 1
                assert snapshot["transport_offers_started"] == 1
                assert snapshot["transport_offers_unconfirmed"] == 0
                exact = FederationLedger.local_offer_status(a.path, public_hex(ka), offer)
                assert exact == {"status": "local_offer_snapshot", "kind": "closure",
                                 "grant": "revoked", "intent_recorded": True,
                                 "ack_recorded": True, "observation": "ack_recorded"}
                alternate = dict(offer, port=1 if port != 1 else 2)
                assert FederationLedger.local_offer_status(
                    a.path, public_hex(ka), alternate)["observation"] == "not_recorded"
                assert FederationLedger.local_status(b.path, public_hex(kb))["active"]["receive_grants"] == 1
            # A closed grant still allows only the exact bounded closure retry.
            def interrupted(*args, **kwargs):
                raise OSError("Synthetic closure interruption")
            with monkeypatch.context() as patch:
                patch.setattr(socket, "socket", interrupted)
                with pytest.raises(OSError):
                    send_once(a, alternate, notice=raw, context=client,
                              approved_digest=prepare_send(alternate))
                a.create_recovery(alternate, max_attempts=1, approved_digest=prepare_recovery(alternate, 1))
                with pytest.raises(OSError):
                    send_once(a, alternate, notice=raw, context=client,
                              approved_digest=prepare_send(alternate), recovery_attempt=1,
                              recovery_approval=prepare_recovery_attempt(alternate, 1))
            assert a.local_recovery_status(a.path, public_hex(ka), alternate)["status"] == "exhausted"
            # Transport never substitutes for the independent acceptance.
            accepted = b.prepare_remote_revocation(raw)
            b.accept_remote_revocation(raw, approved_digest=accepted["approval"])
            assert FederationLedger.local_status(b.path, public_hex(kb))["revoked"]["peer_closure_recorded"] == 1
            reopened = FederationLedger(a.path, public_hex(ka))
            assert reopened.local_status(a.path, public_hex(ka))["revoked"]["outbox_ack_recorded"] == 0
            with sqlite3.connect(a.path) as conn:
                assert conn.execute("SELECT COUNT(*) FROM revocation_transport_acks").fetchone() == (1,)
            offer_path = tmp_path / "terminal-offer.json"
            offer_path.write_bytes(canonical(offer))
            assert json.loads(_cli("send-review", "--offer", str(offer_path)).stdout)["approval"] == approval
        # Independent CLI processes use the same authoritative transport path.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            reservation.bind(("127.0.0.1", 0))
            host, port = reservation.getsockname()
            cli_offer = make_closure_offer(raw, origin_key=public_hex(ka), host=host, port=port,
                                           client_cert=client_pin, server_cert=server_pin)
        offer_path.write_bytes(canonical(cli_offer))
        common = ("--offer", str(offer_path))
        notice = tmp_path / "signed-closure.json"
        notice.write_bytes(raw)
        notice.chmod(0o600)
        output = tmp_path / "cli-terminal.json"

        def material(name):
            return ("--ca", str(tmp_path / "ca.pem"), "--cert", str(tmp_path / (name + ".pem")),
                    "--key", str(tmp_path / (name + ".key")), "--timeout", "10")

        sender = (*common, "--ledger", a.path, "--local-public-key", public_hex(ka),
                  "--notice", str(notice), "--approved-digest", prepare_send(cli_offer),
                  *material("synthetic-client"))
        receiver = subprocess.Popen(
            [sys.executable, "-m", "cogcontinuum_federation.cli", "receive", *common,
             "--output", str(output), "--approved-digest", prepare_receive(cli_offer, output),
             *material("synthetic-server")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            ready = json.loads(receiver.stdout.readline())
            assert ready["status"] == "listening_for_approved_event"
            assert json.loads(_cli("send", *sender).stdout)["status"] == "peer_closure_file_acknowledged"
            stdout, stderr = receiver.communicate(timeout=15)
            assert receiver.returncode == 0, stderr
            assert json.loads(stdout)["status"] == "closure_file_published"
        finally:
            if receiver.poll() is None:
                receiver.kill()
                receiver.communicate(timeout=5)
        assert output.read_bytes() == raw
        with sqlite3.connect(a.path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM revocation_transport_acks").fetchone()[0] in (1, 2)
    finally:
        ad.close()
        bd.close()


def test_status_does_not_migrate_legacy_closure_ack_schema(exchange):
    import sqlite3
    origin, _, _, _, _, _, _, a, _ = exchange
    with sqlite3.connect(a.path) as conn:
        conn.execute("DROP TABLE revocation_transport_acks")
    assert FederationLedger.local_status(a.path, origin)["revoked"]["closure_ack_recorded"] == 0
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='revocation_transport_acks'").fetchone() is None


def test_transport_intent_precedes_socket_and_is_exact_offer_scoped(exchange, tls_material, tmp_path, monkeypatch):
    origin, _, _, _, _, channel, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        output = tmp_path / "first.json"
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(receive_once, listener, offer, output, context=server,
                                     approved_digest=prepare_receive(offer, output), timeout=10)
            send_once(a, offer, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(offer), timeout=10)
            future.result(timeout=12)
    # Same event, different reviewed endpoint: prior ACK is not its receipt.
    second = dict(offer, port=1 if offer["port"] != 1 else 2)
    def fail_socket(*args, **kwargs):
        assert a.local_status(a.path, origin)["active"]["transport_offers_unconfirmed"] == 1
        raise OSError("Synthetic interruption after intent commit")
    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", fail_socket)
        with pytest.raises(OSError, match="Synthetic interruption"):
            send_once(a, second, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(second))
    snapshot = FederationLedger(a.path, origin).local_status(a.path, origin)["active"]
    assert snapshot["transport_offers_started"] == 2
    assert snapshot["transport_offers_unconfirmed"] == 1
    assert snapshot["outbox_ack_recorded"] == 1

    third = dict(offer, port=3 if offer["port"] != 3 else 4)
    def refuse_intent(*args, **kwargs):
        raise OSError("Synthetic intent commit failure")
    def unexpected_socket(*args, **kwargs):
        pytest.fail("Network opened without durable intent")
    with monkeypatch.context() as patch:
        patch.setattr(a, "_record_transport_intent", refuse_intent)
        patch.setattr(socket, "socket", unexpected_socket)
        with pytest.raises(OSError, match="intent commit failure"):
            send_once(a, third, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(third))
    assert a.local_status(a.path, origin)["active"] == snapshot

    # A revoke between the first outbox read and intent admission still blocks.
    original = a.read_outbound
    def read_then_revoke(*args, **kwargs):
        raw = original(*args, **kwargs)
        a.revoke(channel)
        return raw
    with monkeypatch.context() as patch:
        patch.setattr(a, "read_outbound", read_then_revoke)
        patch.setattr(socket, "socket", unexpected_socket)
        with pytest.raises(ValueError, match="No active scoped grant"):
            send_once(a, third, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(third))
    assert a.local_status(a.path, origin)["revoked"]["transport_offers_started"] == 2
    from cogcontinuum_federation.protocol import canonical
    import sqlite3

    def inspect_offer(value):
        file = tmp_path / "private-offer.json"
        file.write_bytes(canonical(value))
        file.chmod(0o600)
        result = _cli("offer-status", "--ledger", a.path, "--local-public-key", origin,
                      "--offer", str(file))
        for private in (a.path, channel, value["event_id"], value["recipient"],
                        origin, value["wire_sha256"], outbound, prepare_send(value)):
            assert private not in result.stdout
        return json.loads(result.stdout)

    before = open(a.path, "rb").read()
    assert inspect_offer(offer) == {"status": "local_offer_snapshot", "kind": "passport",
                                   "grant": "revoked", "intent_recorded": True,
                                   "ack_recorded": True, "observation": "ack_recorded"}
    assert inspect_offer(second)["observation"] == "unconfirmed"
    assert inspect_offer(third)["observation"] == "not_recorded"
    assert open(a.path, "rb").read() == before
    # Old ACKs remain visible even where no durable intent was recorded.
    with sqlite3.connect(a.path) as conn:
        conn.execute("DROP TABLE transport_intents")
    legacy = inspect_offer(offer)
    assert legacy["ack_recorded"] and not legacy["intent_recorded"]
    assert legacy["observation"] == "ack_recorded"
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='transport_intents'").fetchone() is None


def test_status_does_not_backfill_legacy_transport_intents(exchange):
    import sqlite3
    origin, _, _, _, _, _, _, a, _ = exchange
    with sqlite3.connect(a.path) as conn:
        conn.execute("DROP TABLE transport_intents")
    snapshot = a.local_status(a.path, origin)["active"]
    assert snapshot["transport_offers_started"] == snapshot["transport_offers_unconfirmed"] == 0
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='transport_intents'").fetchone() is None
    FederationLedger(a.path, origin)
    with sqlite3.connect(a.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM transport_intents").fetchone() == (0,)


def test_exact_offer_status_refuses_wrong_scope_and_unsafe_input(exchange, tls_material, tmp_path):
    from cogcontinuum_federation.protocol import canonical

    origin, b, _, _, _, _, wire, a, _ = exchange
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        offer = _offer(listener, origin, wire, tls_material)
    assert FederationLedger.local_offer_status(a.path, origin, offer)["observation"] == "not_recorded"
    for field in ("recipient", "channel", "event_id", "origin_key"):
        other = dict(offer, **{field: "0" * 64})
        with pytest.raises(ValueError):
            FederationLedger.local_offer_status(a.path, origin, other)
    with pytest.raises(ValueError):
        FederationLedger.local_offer_status(b.path, b._local_public_key, offer)
    private = tmp_path / "offer.json"
    private.write_bytes(canonical(offer))
    private.chmod(0o600)

    def refused(ledger_path, offer_path):
        result = _cli("offer-status", "--ledger", str(ledger_path),
                      "--local-public-key", origin, "--offer", str(offer_path), check=False)
        assert result.returncode == 1
        assert json.loads(result.stdout) == {
            "status": "failed", "reason": "Ledger status unavailable; review local configuration"}
        assert not result.stderr

    missing = tmp_path / "missing.db"
    refused(missing, private)
    assert not missing.exists()
    if os.name == "posix":
        private.chmod(0o644)
        refused(a.path, private)
        private.chmod(0o600)
        link = tmp_path / "linked-offer.json"
        link.symlink_to(private)
        refused(a.path, link)


def test_bounded_recovery_cli_and_actual_delivery(exchange, tls_material, tmp_path, monkeypatch):
    from cogcontinuum_federation.protocol import canonical
    from cogcontinuum_federation.transport import prepare_recovery_attempt

    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    path = tmp_path / "recovered.json"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        approval = prepare_send(offer)
        file = tmp_path / "offer-recovery.json"
        file.write_bytes(canonical(offer))
        file.chmod(0o600)
        common = ("--ledger", a.path, "--local-public-key", origin, "--offer", str(file))

        def run(command, *args, check=True):
            result = _cli(command, *common, *args, check=check)
            return result.returncode, json.loads(result.stdout)

        _, review = run("recovery-review", "--max-attempts", "2")
        assert run("recovery-create", "--max-attempts", "2",
                   "--approved-digest", review["approval"], check=False)[0] == 1

        def broken_socket(*args, **kwargs):
            raise OSError("Synthetic connection interruption")

        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", broken_socket)
            with pytest.raises(OSError):
                send_once(a, offer, outbound_approval=outbound, context=client,
                          approved_digest=approval)
        assert run("recovery-create", "--max-attempts", "2",
                   "--approved-digest", "0"*64, check=False)[0] == 1
        assert run("recovery-create", "--max-attempts", "2",
                   "--approved-digest", review["approval"])[1]["status"] == "recovery_plan_recorded"

        def forbidden_socket(*args, **kwargs):
            pytest.fail("Recovery gate bypassed")

        def retry(n, proof=None):
            return send_once(a, offer, outbound_approval=outbound, context=client,
                             approved_digest=approval, timeout=10, recovery_attempt=n,
                             recovery_approval=proof or prepare_recovery_attempt(offer, n))

        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", forbidden_socket)
            with pytest.raises(ValueError):
                send_once(a, offer, outbound_approval=outbound, context=client, approved_digest=approval)
            with pytest.raises(ValueError):
                retry(2)
            with pytest.raises(ValueError):
                retry(1, "0"*64)
        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", broken_socket)
            with pytest.raises(OSError):
                retry(1)
        a = FederationLedger(a.path, origin)
        assert run("recovery-status")[1]["admitted"] == 1
        assert run("recovery-create", "--max-attempts", "2",
                   "--approved-digest", review["approval"])[0] == 0
        assert run("recovery-status")[1]["remaining_budget"] == 1
        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", forbidden_socket)
            with pytest.raises(ValueError):
                retry(1)
        sender_review = json.loads(_cli("send-review", "--offer", str(file),
                                       "--recovery-attempt", "2").stdout)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(receive_once, listener, offer, path, context=server,
                                     approved_digest=prepare_receive(offer, path), timeout=10)
            sent = _cli("send", *common, "--outbound-approval", outbound,
                        "--ca", str(tmp_path / "ca.pem"), "--cert", str(tmp_path / "synthetic-client.pem"),
                        "--key", str(tmp_path / "synthetic-client.key"), "--timeout", "10",
                        "--approved-digest", approval, "--recovery-attempt", "2",
                        "--recovery-approval", sender_review["recovery_approval"])
            assert json.loads(sent.stdout)["status"] == "peer_file_acknowledged"
            future.result(timeout=12)
        assert path.read_bytes() == wire
        state = run("recovery-status")[1]
        assert state == {"status": "ack_recorded", "max_attempts": 2, "admitted": 2,
                         "remaining_budget": 0, "stopped": False, "ack_recorded": True}
        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", forbidden_socket)
            with pytest.raises(ValueError):
                retry(3)


def test_recovery_stop_exhaustion_and_revocation_are_durable(exchange, tls_material, monkeypatch):
    from cogcontinuum_federation.transport import prepare_recovery, prepare_recovery_attempt

    origin, _, _, _, _, channel, wire, a, outbound = exchange
    client, _, _, _ = tls_material
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        base = _offer(listener, origin, wire, tls_material)
    offers = [dict(base, port=p) for p in (1, 2, 3)]

    def send(offer, n=None):
        return send_once(a, offer, outbound_approval=outbound, context=client,
                         approved_digest=prepare_send(offer), recovery_attempt=n,
                         recovery_approval=prepare_recovery_attempt(offer, n) if n else None)

    def broken(*args, **kwargs):
        raise OSError("Synthetic interruption")

    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", broken)
        for offer in offers:
            with pytest.raises(OSError):
                send(offer)
            a.create_recovery(offer, max_attempts=1, approved_digest=prepare_recovery(offer, 1))
        with pytest.raises(OSError):
            send(offers[0], 1)
    a.stop_recovery(offers[1])
    a = FederationLedger(a.path, origin)
    assert a.local_recovery_status(a.path, origin, offers[0])["status"] == "exhausted"
    assert a.local_recovery_status(a.path, origin, offers[1])["status"] == "stopped"
    with pytest.raises(ValueError):
        a.create_recovery(offers[0], max_attempts=2, approved_digest=prepare_recovery(offers[0], 2))

    def forbidden(*args, **kwargs):
        pytest.fail("Stopped or exhausted recovery opened a socket")

    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", forbidden)
        with pytest.raises(ValueError):
            send(offers[0], 2)
        with pytest.raises(ValueError):
            send(offers[1], 1)
        a.revoke(channel)
        assert a.local_recovery_status(a.path, origin, offers[2])["status"] == "grant_unavailable"
        with pytest.raises(ValueError):
            send(offers[2], 1)
        assert a.local_recovery_status(a.path, origin, offers[2])["admitted"] == 0


def test_exact_send_owner_refuses_concurrent_admission_and_releases_on_process_death(
        exchange, tls_material, tmp_path, monkeypatch):
    from pathlib import Path
    from time import monotonic, sleep
    from cogcontinuum_federation.transport import (
        _send_owner, prepare_recovery, prepare_recovery_attempt,
    )

    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, _, _, _ = tls_material
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        offer = _offer(listener, origin, wire, tls_material)
    commitment = prepare_send(offer)
    alternate = dict(offer, port=1 if offer["port"] != 1 else 2)

    def send(attempt=None):
        return send_once(a, offer, outbound_approval=outbound, context=client,
                         approved_digest=commitment, recovery_attempt=attempt,
                         recovery_approval=prepare_recovery_attempt(offer, attempt) if attempt else None)

    def broken_socket(*args, **kwargs):
        raise OSError("Synthetic connection interruption")

    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", broken_socket)
        with pytest.raises(OSError):
            send()

    a.create_recovery(offer, max_attempts=2, approved_digest=prepare_recovery(offer, 2))
    ready = tmp_path / "owner-ready"
    code = (
        "import sys; from pathlib import Path; "
        "from cogcontinuum_federation.ledger import FederationLedger; "
        "from cogcontinuum_federation.transport import _send_owner; "
        "a=FederationLedger(sys.argv[1], sys.argv[2]); "
        "\nwith _send_owner(a, sys.argv[3]):\n"
        " Path(sys.argv[4]).touch()\n sys.stdin.read()\n"
    )
    child = subprocess.Popen([sys.executable, "-c", code, a.path, origin, commitment, str(ready)],
                             stdin=subprocess.PIPE)
    try:
        deadline = monotonic() + 10
        while not ready.exists() and child.poll() is None and monotonic() < deadline:
            sleep(0.02)
        assert ready.exists() and child.poll() is None

        def forbidden_socket(*args, **kwargs):
            pytest.fail("Concurrent sender opened a socket")

        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", forbidden_socket)
            with pytest.raises(ValueError):
                send(1)
            with pytest.raises(ValueError):
                send()
        assert a.local_recovery_status(a.path, origin, offer)["admitted"] == 0
        # Different exact offers must not be serialized by a global ledger lock.
        with _send_owner(a, prepare_send(alternate)):
            pass
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)

    # A dead process does not retain the OS lock, but it does not erase the
    # durable intent or grant a new disclosure. A reviewed ordinal is required.
    assert Path(a.path + ".send-" + commitment + ".lock").is_file()
    assert a.local_offer_status(a.path, origin, offer)["observation"] == "unconfirmed"
    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", broken_socket)
        with pytest.raises(OSError):
            send(1)
    assert a.local_recovery_status(a.path, origin, offer)["admitted"] == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode and symlink checks")
def test_send_ownership_refuses_unsafe_sidecar(exchange, tls_material, tmp_path, monkeypatch):
    from pathlib import Path

    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, _, _, _ = tls_material
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        offer = _offer(listener, origin, wire, tls_material)
    commitment = prepare_send(offer)
    lock = Path(a.path + ".send-" + commitment + ".lock")
    target = tmp_path / "unrelated-private-file"
    target.write_bytes(b"preserve")
    target.chmod(0o600)
    lock.symlink_to(target)

    def forbidden_socket(*args, **kwargs):
        pytest.fail("Unsafe ownership file permitted network I/O")

    monkeypatch.setattr(socket, "socket", forbidden_socket)
    for _ in range(2):
        with pytest.raises(ValueError):
            send_once(a, offer, outbound_approval=outbound, context=client,
                      approved_digest=commitment)
        assert a.local_offer_status(a.path, origin, offer)["observation"] == "not_recorded"
        assert target.read_bytes() == b"preserve"
        if lock.is_symlink():
            lock.unlink()
            lock.touch(mode=0o644)
            lock.chmod(0o644)


def test_reviewed_recovery_worklist_stops_on_unknown_and_reopens_without_retry(
        exchange, tls_material, tmp_path, monkeypatch):
    from contextlib import ExitStack
    from cogcontinuum_federation.protocol import canonical
    from cogcontinuum_federation.transport import prepare_recovery, prepare_recovery_attempt

    origin, b, _, _, _, _, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    with ExitStack() as stack:
        listeners = [stack.enter_context(socket.socket()) for _ in range(3)]
        for listener in listeners:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(10)
        offers = [_offer(listener, origin, wire, tls_material) for listener in listeners]

        def interrupted(*args, **kwargs):
            raise OSError("Synthetic interruption before connection")

        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", interrupted)
            for offer in offers:
                with pytest.raises(OSError):
                    send_once(a, offer, outbound_approval=outbound, context=client,
                              approved_digest=prepare_send(offer))
                a.create_recovery(offer, max_attempts=2, approved_digest=prepare_recovery(offer, 2))

        items = [dict(offer=offer, attempt=1, send_approval=prepare_send(offer),
                      recovery_approval=prepare_recovery_attempt(offer, 1),
                      outbound_approval=outbound, notice=None) for offer in offers]
        manifest = {"schema": "cogcontinuum/federation/recovery-worklist/1", "items": items}
        file = tmp_path / "private-worklist.json"
        file.write_bytes(canonical(manifest))
        file.chmod(0o600)
        common = ("--ledger", a.path, "--local-public-key", origin, "--manifest", str(file),
                  "--ca", str(tmp_path / "ca.pem"), "--cert", str(tmp_path / "synthetic-client.pem"),
                  "--key", str(tmp_path / "synthetic-client.key"), "--timeout", "5")
        review = json.loads(_cli("recovery-run-review", *common).stdout)
        assert review["status"] == "review_only" and review["items"] == 3

        def run(proof, check=False):
            result = _cli("recovery-run", *common, "--approved-digest", proof, check=check)
            assert not result.stderr
            for secret in (origin, a.path, outbound, prepare_send(offers[0]), str(file)):
                assert secret not in result.stdout
            return result.returncode, json.loads(result.stdout)

        assert run("0" * 64)[0] == 1
        file.write_bytes(canonical(dict(manifest, items=items + [items[0]])))
        assert _cli("recovery-run-review", *common, check=False).returncode == 1
        file.write_bytes(canonical(dict(manifest, items=list(reversed(items)))))
        assert run(review["approval"])[0] == 1
        file.write_bytes(canonical(manifest))
        assert all(a.local_recovery_status(a.path, origin, offer)["admitted"] == 0 for offer in offers)

        destination = tmp_path / "first-recovered.json"

        def disconnect():
            connection, _ = listeners[1].accept()
            connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            received = executor.submit(receive_once, listeners[0], offers[0], destination,
                                       context=server, approved_digest=prepare_receive(offers[0], destination),
                                       timeout=10)
            interrupted_peer = executor.submit(disconnect)
            code, result = run(review["approval"])
            received.result(timeout=12)
            interrupted_peer.result(timeout=12)
        assert code == 1 and result == {"status": "blocked", "acknowledged": 1,
                                        "already_acknowledged": 0, "blocked_index": 2}
        assert destination.read_bytes() == wire
        assert a.local_recovery_status(a.path, origin, offers[0])["ack_recorded"]
        assert a.local_recovery_status(a.path, origin, offers[1])["admitted"] == 1
        assert a.local_recovery_status(a.path, origin, offers[2])["admitted"] == 0
        assert b.local_status(b.path, b._local_public_key)["active"]["inbox"]["pending"] == 0

        # Reopen in a fresh CLI process: skip a historical exact ACK, but
        # do not retry the consumed uncertain ordinal or advance to item 3.
        assert run(review["approval"]) == (1, {"status": "blocked", "acknowledged": 0,
                                               "already_acknowledged": 1, "blocked_index": 2})
        assert a.local_recovery_status(a.path, origin, offers[1])["admitted"] == 1
        for listener in listeners:
            listener.setblocking(False)
            with pytest.raises(BlockingIOError):
                listener.accept()

        # An independently reviewed list containing only the confirmed item
        # completes without consuming another ordinal or opening a socket.
        file.write_bytes(canonical(dict(manifest, items=[items[0]])))
        completed_review = json.loads(_cli("recovery-run-review", *common).stdout)
        assert run(completed_review["approval"], check=True) == (
            0, {"status": "completed", "acknowledged": 0, "already_acknowledged": 1})
        assert a.local_recovery_status(a.path, origin, offers[0])["admitted"] == 1
        with pytest.raises(BlockingIOError):
            listeners[0].accept()


def test_reviewed_receive_session_mixed_wires_and_fail_closed(exchange, tls_material, tmp_path, monkeypatch):
    from cogcontinuum_federation.protocol import canonical
    from cogcontinuum_federation.transport import make_closure_offer

    origin, b, _, _, _, _, wire, a, outbound = exchange
    client, _, client_pin, server_pin = tls_material
    key = new_key()
    terminal = FederationLedger(tmp_path / "session-terminal.db", public_hex(key))
    db = MemoryDB(str(tmp_path / "session-terminal-core.db"))
    try:
        store = CognitiveStore(db)
        project = db.create_project("synthetic terminal")["id"]
        channel = "e" * 64
        terminal.authorize(store, channel=channel, peer_key=b._local_public_key,
                           project=project, direction="send")
        terminal.revoke(channel)
        closure_review = terminal.prepare_revocation_export(channel)
        closure = terminal.export_revocation(key, channel, approved_digest=closure_review["approval"])
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            host, port = reservation.getsockname()
            passport_offer = _offer(reservation, origin, wire, tls_material)
        closure_offer = make_closure_offer(closure, origin_key=public_hex(key), host=host, port=port,
                                           client_cert=client_pin, server_cert=server_pin)
        assert passport_offer["recipient"] == closure_offer["recipient"]
        outputs = [(tmp_path / name).resolve() for name in ("session-passport.json", "session-closure.json")]
        offers = [passport_offer, closure_offer]
        manifest_path = tmp_path / "private-receive-worklist.json"

        def manifest(recover=False):
            return {"schema": "cogcontinuum/federation/receive-worklist/1",
                    "items": [dict(offer=offer, output=str(output), recover_existing=recover,
                                   receive_approval=prepare_receive(offer, output, recover_existing=recover))
                              for offer, output in zip(offers, outputs)]}

        def save(value):
            manifest_path.write_bytes(canonical(value))
            manifest_path.chmod(0o600)

        common = ["--manifest", str(manifest_path), "--ca", str(tmp_path / "ca.pem"),
                  "--cert", str(tmp_path / "synthetic-server.pem"),
                  "--key", str(tmp_path / "synthetic-server.key"), "--timeout", "10"]
        original = manifest()
        save(original)
        review = json.loads(_cli("receive-run-review", *common).stdout)
        assert review["status"] == "review_only" and review["items"] == 2
        assert _cli("receive-run", *common, "--approved-digest", "0" * 64,
                    check=False).returncode == 1
        save(dict(original, items=list(reversed(original["items"]))))
        assert _cli("receive-run", *common, "--approved-digest", review["approval"],
                    check=False).returncode == 1
        save(dict(original, items=original["items"] + [original["items"][0]]))
        assert _cli("receive-run-review", *common, check=False).returncode == 1
        save(original)
        assert not any(output.exists() for output in outputs)

        def run_session(approval, dispatch, *, with_process=False):
            process = subprocess.Popen(
                [sys.executable, "-m", "cogcontinuum_federation.cli", "receive-run", *common,
                 "--approved-digest", approval], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    ready = executor.submit(process.stdout.readline).result(timeout=15)
                assert json.loads(ready) == {"status": "listening_for_approved_worklist", "items": 2}
                if with_process:
                    dispatch(process)
                else:
                    dispatch()
                rest, err = process.communicate(timeout=15)
                assert not err
                for private in (origin, public_hex(key), str(manifest_path), passport_offer["event_id"]):
                    assert private not in rest
                return process.returncode, json.loads(rest)
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=15)

        def send_both():
            assert send_once(a, passport_offer, outbound_approval=outbound, context=client,
                             approved_digest=prepare_send(passport_offer), timeout=10)["status"] == "peer_file_acknowledged"
            assert send_once(terminal, closure_offer, notice=closure, context=client,
                             approved_digest=prepare_send(closure_offer), timeout=10)["status"] == "peer_closure_file_acknowledged"

        assert run_session(review["approval"], send_both) == (0, {"status": "completed", "acknowledged": 2})
        assert [output.read_bytes() for output in outputs] == [wire, closure]
        assert b.local_status(b.path, b._local_public_key)["active"]["inbox"]["pending"] == 0
        # A previous successful publication does not authorize re-ack or overwrite.
        assert _cli("receive-run", *common, "--approved-digest", review["approval"],
                    check=False).returncode == 1
        save(manifest(recover=True))
        recovery = json.loads(_cli("receive-run-review", *common).stdout)
        assert recovery["approval"] != review["approval"]

        def disconnect_first():
            with socket.create_connection((host, port), timeout=5):
                pass

        assert run_session(recovery["approval"], disconnect_first) == (
            1, {"status": "blocked", "acknowledged": 0, "blocked_index": 1})
        assert [output.read_bytes() for output in outputs] == [wire, closure]
        assert run_session(recovery["approval"], send_both) == (0, {"status": "completed", "acknowledged": 2})

        if os.name == "posix":
            import signal
            from cogcontinuum_federation import transport

            def stop_during_first(process):
                original = transport._write
                sent_stop = False

                def request_then_write(connection, raw, deadline):
                    nonlocal sent_stop
                    # TLS is established; let the current wire complete.
                    if not sent_stop:
                        os.kill(process.pid, signal.SIGTERM)
                        sent_stop = True
                    return original(connection, raw, deadline)

                with monkeypatch.context() as patch:
                    patch.setattr(transport, "_write", request_then_write)
                    assert send_once(a, passport_offer, outbound_approval=outbound, context=client,
                                     approved_digest=prepare_send(passport_offer), timeout=10)["status"] == "peer_file_acknowledged"

            assert run_session(recovery["approval"], stop_during_first, with_process=True) == (
                2, {"status": "stopped", "acknowledged": 1, "next_index": 2})
            assert [output.read_bytes() for output in outputs] == [wire, closure]
    finally:
        db.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX process termination semantics")
def test_recovery_worklist_sigterm_drains_ack_and_preserves_next_budget(
        exchange, tls_material, tmp_path, monkeypatch):
    import signal
    from contextlib import ExitStack
    from cogcontinuum_federation import transport
    from cogcontinuum_federation.protocol import canonical

    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    with ExitStack() as stack:
        listeners = [stack.enter_context(socket.socket()) for _ in range(2)]
        for listener in listeners:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(10)
        offers = [_offer(listener, origin, wire, tls_material) for listener in listeners]

        def interrupted(*args, **kwargs):
            raise OSError("Synthetic interruption before connection")

        with monkeypatch.context() as patch:
            patch.setattr(socket, "socket", interrupted)
            for offer in offers:
                with pytest.raises(OSError):
                    send_once(a, offer, outbound_approval=outbound, context=client,
                              approved_digest=prepare_send(offer))
                a.create_recovery(offer, max_attempts=2,
                                  approved_digest=transport.prepare_recovery(offer, 2))
        items = [dict(offer=offer, attempt=1, send_approval=prepare_send(offer),
                      recovery_approval=transport.prepare_recovery_attempt(offer, 1),
                      outbound_approval=outbound, notice=None) for offer in offers]
        file = tmp_path / "stop-worklist.json"
        file.write_bytes(canonical({"schema": "cogcontinuum/federation/recovery-worklist/1", "items": items}))
        file.chmod(0o600)
        common = ["--ledger", a.path, "--local-public-key", origin, "--manifest", str(file),
                  "--ca", str(tmp_path / "ca.pem"), "--cert", str(tmp_path / "synthetic-client.pem"),
                  "--key", str(tmp_path / "synthetic-client.key"), "--timeout", "10"]
        approval = json.loads(_cli("recovery-run-review", *common).stdout)["approval"]
        cmd = [*common, "--approved-digest", approval]
        first, second = [tmp_path / name for name in ("stop-first.json", "stop-second.json")]
        process = subprocess.Popen(
            [sys.executable, "-m", "cogcontinuum_federation.cli", "recovery-run", *cmd],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        original = transport._write

        def stop_before_ack(connection, raw, deadline):
            os.kill(process.pid, signal.SIGTERM)
            return original(connection, raw, deadline)

        try:
            with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as executor:
                patch.setattr(transport, "_write", stop_before_ack)
                received = executor.submit(receive_once, listeners[0], offers[0], first,
                                           context=server, approved_digest=prepare_receive(offers[0], first),
                                           timeout=10)
                output, err = process.communicate(timeout=15)
                received.result(timeout=12)
            assert not err and process.returncode == 2
            assert json.loads(output) == {"status": "stopped", "acknowledged": 1,
                                          "already_acknowledged": 0, "next_index": 2}
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=15)

        assert first.read_bytes() == wire and not second.exists()
        assert a.local_recovery_status(a.path, origin, offers[0])["ack_recorded"]
        assert a.local_recovery_status(a.path, origin, offers[1])["admitted"] == 0
        listeners[1].setblocking(False)
        with pytest.raises(BlockingIOError):
            listeners[1].accept()

        # Explicit restart of the same approved list skips the exact durable
        # ACK and executes the untouched ordinal, not a hidden automatic retry.
        with ThreadPoolExecutor(max_workers=1) as executor:
            received = executor.submit(receive_once, listeners[1], offers[1], second,
                                       context=server, approved_digest=prepare_receive(offers[1], second),
                                       timeout=10)
            result = _cli("recovery-run", *cmd)
            received.result(timeout=12)
        assert json.loads(result.stdout) == {"status": "completed", "acknowledged": 1,
                                              "already_acknowledged": 1}
        assert second.read_bytes() == wire
        assert a.local_recovery_status(a.path, origin, offers[0])["admitted"] == 1
        assert a.local_recovery_status(a.path, origin, offers[1])["admitted"] == 1


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
def test_supervisors_run_approved_worklists_and_keep_terminal_observations(
        exchange, tls_material, tmp_path, monkeypatch):
    import signal
    from time import monotonic, sleep
    from cogcontinuum_federation import transport
    from cogcontinuum_federation.protocol import canonical

    origin, _, _, _, _, _, wire, a, outbound = exchange
    client, _, _, _ = tls_material
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        offer = _offer(reserve, origin, wire, tls_material)

    def disconnected(*args, **kwargs):
        raise OSError("Synthetic interruption before connection")

    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", disconnected)
        with pytest.raises(OSError):
            send_once(a, offer, outbound_approval=outbound, context=client,
                      approved_digest=prepare_send(offer))
    a.create_recovery(offer, max_attempts=1,
                      approved_digest=transport.prepare_recovery(offer, 1))
    output = tmp_path / "supervised-wire.json"
    configs = []
    for mode, role, item in (
        ("receive", "server", dict(offer=offer, output=str(output),
                                  recover_existing=False,
                                  receive_approval=prepare_receive(offer, output))),
        ("recovery", "client", dict(offer=offer, attempt=1, send_approval=prepare_send(offer),
                                   recovery_approval=transport.prepare_recovery_attempt(offer, 1),
                                   outbound_approval=outbound, notice=None)),
    ):
        inbox = tmp_path / (mode + "-inbox")
        inbox.mkdir(mode=0o700)
        manifest = tmp_path / (mode + "-manifest.json")
        manifest.write_bytes(canonical({"schema": "cogcontinuum/federation/" + mode + "-worklist/1",
                                        "items": [item]}))
        manifest.chmod(0o600)
        common = ["--ca", str(tmp_path / "ca.pem"), "--cert", str(tmp_path / ("synthetic-" + role + ".pem")),
                  "--key", str(tmp_path / ("synthetic-" + role + ".key")), "--timeout", "10"]
        if mode == "recovery":
            common += ["--ledger", a.path, "--local-public-key", origin]
        approval = json.loads(_cli(mode + "-run-review", *common, "--manifest", str(manifest)).stdout)["approval"]
        job = inbox / (approval + ".job.local.json")
        job.write_bytes(canonical({"schema": "cogcontinuum/federation/supervisor-job/1",
                                  "manifest": str(manifest)}))
        job.chmod(0o600)
        configs.append((["supervise-" + mode, *common, "--inbox", str(inbox)],
                        inbox, approval))

    def launch(cmd):
        return subprocess.Popen([sys.executable, "-m", "cogcontinuum_federation.cli", *cmd],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    processes = []
    try:
        receiver = launch(configs[0][0])
        processes.append(receiver)
        with ThreadPoolExecutor(max_workers=1) as executor:
            try:
                for expected in ("supervising_private_inbox", "listening_for_approved_worklist"):
                    line = executor.submit(receiver.stdout.readline).result(timeout=15)
                    assert json.loads(line)["status"] == expected
            except BaseException:
                receiver.kill()
                raise
        sender = launch(configs[1][0])
        processes.append(sender)
        deadline = monotonic() + 15
        for _, inbox, approval in configs:
            marker = inbox / (approval + ".result.local.json")
            while not marker.exists() and monotonic() < deadline:
                sleep(0.05)
            assert json.loads(marker.read_bytes()) == {"job": approval, "status": "completed"}
            assert json.loads((inbox / (approval + ".claim.local.json")).read_bytes()) == {"job": approval}
        assert output.read_bytes() == wire
        assert a.local_recovery_status(a.path, origin, offer)["ack_recorded"]
        assert a.local_recovery_status(a.path, origin, offer)["admitted"] == 1
        concurrent = subprocess.run(
            [sys.executable, "-m", "cogcontinuum_federation.cli", *configs[1][0]],
            capture_output=True, text=True, timeout=10)
        assert concurrent.returncode == 1
        for process in processes:
            process.send_signal(signal.SIGTERM)
            out, err = process.communicate(timeout=15)
            assert not err and process.returncode == 2
            assert json.loads(out.splitlines()[-1]) == {"status": "stopped", "completed": 1}
        # Completed receiver work is not re-opened (its destination already exists).
        # The restarted supervisor stays idle instead of attempting another send.
        for cmd, _, _ in configs:
            process = launch(cmd)
            processes.append(process)
            with ThreadPoolExecutor(max_workers=1) as executor:
                try:
                    assert json.loads(executor.submit(process.stdout.readline).result(timeout=10))["status"] == "supervising_private_inbox"
                except BaseException:
                    process.kill()
                    raise
            process.send_signal(signal.SIGTERM)
            out, err = process.communicate(timeout=10)
            assert not err and process.returncode == 2
            assert json.loads(out.splitlines()[-1]) == {"status": "stopped", "completed": 0}
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=10)


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
def test_supervisor_uncertain_claim_requires_explicit_retirement(tmp_path, monkeypatch):
    from argparse import Namespace
    from cogcontinuum_federation import cli
    from cogcontinuum_federation.protocol import canonical

    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    job = "a" * 64
    path = inbox / (job + cli._JOB)
    path.write_bytes(canonical({"schema": "cogcontinuum/federation/supervisor-job/1",
                                "manifest": str(tmp_path / "synthetic-manifest.json")}))
    path.chmod(0o600)
    args = Namespace(command="supervise-recovery", inbox=str(inbox))
    monkeypatch.setattr(cli, "_recovery_worklist", lambda work: (None, None, job))
    calls = []

    def crash(work, stop):
        assert (inbox / (job + cli._CLAIM)).is_file()
        calls.append(work.approved_digest)
        raise RuntimeError("Synthetic crash after durable claim")

    monkeypatch.setattr(cli, "_run_recovery_worklist", crash)
    with pytest.raises(RuntimeError):
        cli._supervise(args, lambda: False)
    assert calls == [job]
    assert cli._supervise(args, lambda: False) == (1, {"status": "blocked", "completed": 0})
    assert calls == [job]
    retirement = Namespace(command="supervisor-retire-review", inbox=str(inbox), job=job)
    approval = cli._supervisor_retire(retirement)["approval"]
    retirement.command = "supervisor-retire"
    retirement.approved_digest = "0" * 64
    with pytest.raises(ValueError):
        cli._supervisor_retire(retirement)
    retirement.approved_digest = approval
    assert cli._supervisor_retire(retirement) == {"status": "retired"}
    assert cli._supervisor_jobs(inbox) == (set(), set())
    assert calls == [job]
    with pytest.raises(ValueError):
        cli._supervisor_retire(retirement)
    # Orphaned durable history must block, not look like a fresh job.
    path.unlink()
    with pytest.raises(ValueError):
        cli._supervisor_jobs(inbox)


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
def test_supervisor_status_is_read_only_and_distinguishes_history(tmp_path, capsys):
    from cogcontinuum_federation import cli
    from cogcontinuum_federation.protocol import canonical
    from cogcontinuum_federation.transport import _local_owner

    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    lock = inbox / ".supervisor.lock"
    args = ["supervisor-status", "--inbox", str(inbox)]

    def observe():
        assert cli.main(args) == 0
        return json.loads(capsys.readouterr().out)

    expected = {"status": "local_snapshot", "pending": 0,
                "unresolved_claims": 0, "completed": 0, "retired": 0,
                "reconciled_recorded": 0, "reconciled_receipt": 0, "ownership": "not_recorded", "entries": 0,
                "entry_limit": cli._SUPERVISOR_ENTRY_LIMIT,
                "history_scope": "active_directory"}
    assert observe() == expected
    assert not list(inbox.iterdir())

    for digit, result in (("a", None), ("b", None), ("c", "completed"), ("d", "retired")):
        job = digit * 64
        cli._supervisor_publish(inbox, inbox / (job + cli._JOB),
                                {"schema": "cogcontinuum/federation/supervisor-job/1",
                                 "manifest": str(tmp_path / "synthetic-private.json")})
        if digit != "a":
            cli._supervisor_publish(inbox, inbox / (job + cli._CLAIM), {"job": job})
        if result:
            cli._supervisor_publish(inbox, inbox / (job + cli._RESULT),
                                    {"job": job, "status": result})

    expected.update(pending=1, unresolved_claims=1, completed=1, retired=1, entries=9)
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in inbox.iterdir()}
    assert observe() == expected
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in inbox.iterdir()} == before
    with _local_owner(lock):
        expected.update(ownership="held_at_probe", entries=10)
        assert observe() == expected
    expected["ownership"] = "unheld_at_probe"
    assert observe() == expected
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in inbox.iterdir()
            if p != lock} == before

    # Broken history and unsafe lock paths must not produce a healthy snapshot.
    orphan = inbox / ("b" * 64 + cli._JOB)
    orphan.unlink()
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"
    assert not orphan.exists()
    orphan.write_bytes(before[orphan.name][0])
    orphan.chmod(0o600)
    lock.unlink()
    lock.symlink_to(orphan)
    assert cli.main(args) == 1
    failure = capsys.readouterr().out
    assert json.loads(failure)["status"] == "failed"
    assert str(inbox) not in failure
    assert lock.is_symlink()


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
def test_supervisor_capacity_reserves_markers_and_never_prunes(tmp_path, monkeypatch, capsys):
    from argparse import Namespace
    from cogcontinuum_federation import cli

    monkeypatch.setattr(cli, "_SUPERVISOR_ENTRY_LIMIT", 5)
    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    job = "a" * 64
    envelope = inbox / (job + cli._JOB)
    cli._supervisor_publish(inbox, envelope, {
        "schema": "cogcontinuum/federation/supervisor-job/1",
        "manifest": str(tmp_path / "synthetic-manifest.json"),
    })
    extras = [inbox / name for name in ("unrelated-a", "unrelated-b")]
    for path in extras:
        path.touch()
    args = Namespace(command="supervise-recovery", inbox=str(inbox))
    calls = []
    stopped = []
    monkeypatch.setattr(cli, "_recovery_worklist", lambda work: (None, job))

    def execute(work, stop):
        assert (inbox / (job + cli._CLAIM)).exists()
        calls.append(work.approved_digest)
        stopped.append(True)
        return 0, {}

    monkeypatch.setattr(cli, "_run_recovery_worklist", execute)
    # Three existing entries plus the supervisor lock leave only one slot.
    with pytest.raises(cli._SupervisorCapacity):
        cli._supervise(args, lambda: False)
    assert not calls and not (inbox / (job + cli._CLAIM)).exists()
    assert envelope.exists() and all(path.exists() for path in extras)
    # Remove only unrelated synthetic clutter; never delete durable history.
    extras[0].unlink()
    assert cli._supervise(args, lambda: bool(stopped)) == (2, {"status": "stopped", "completed": 1})
    assert calls == [job]
    observed = cli._supervisor_status(args)
    assert observed["entries"] == observed["entry_limit"] == 5
    assert observed["completed"] == 1
    # Overflow includes unrelated names; no partial counts or success.
    extras[0].touch()
    capsys.readouterr()
    assert cli.main(["supervisor-status", "--inbox", str(inbox)]) == 1
    failure = json.loads(capsys.readouterr().out)
    assert failure == {"status": "failed",
                       "reason": "Private supervisor capacity exceeded; review local history"}
    assert len(list(inbox.iterdir())) == 6


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
def test_supervisor_retirement_respects_capacity_without_losing_claim(tmp_path, monkeypatch):
    from argparse import Namespace
    from cogcontinuum_federation import cli

    monkeypatch.setattr(cli, "_SUPERVISOR_ENTRY_LIMIT", 4)
    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    job = "a" * 64
    cli._supervisor_publish(inbox, inbox / (job + cli._JOB), {
        "schema": "cogcontinuum/federation/supervisor-job/1",
        "manifest": str(tmp_path / "synthetic-manifest.json"),
    })
    claim = inbox / (job + cli._CLAIM)
    cli._supervisor_publish(inbox, claim, {"job": job})
    extra = inbox / "unrelated"
    extra.touch()
    args = Namespace(command="supervisor-retire-review", inbox=str(inbox), job=job)
    approval = cli._supervisor_retire(args)["approval"]
    args.command = "supervisor-retire"
    args.approved_digest = approval
    with pytest.raises(cli._SupervisorCapacity):
        cli._supervisor_retire(args)
    assert claim.exists() and not (inbox / (job + cli._RESULT)).exists()
    extra.unlink()
    assert cli._supervisor_retire(args) == {"status": "retired"}
    assert claim.exists()
    assert cli._supervisor_status(args)["retired"] == 1


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
@pytest.mark.parametrize("terminal", ["completed", "retired"])
def test_supervisor_terminal_archive_preserves_exact_history_and_blocks_replay(
        tmp_path, monkeypatch, capsys, terminal):
    from argparse import Namespace
    from cogcontinuum_federation import cli

    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    job = "a" * 64
    envelope = inbox / (job + cli._JOB)
    claim = inbox / (job + cli._CLAIM)
    result = inbox / (job + cli._RESULT)
    cli._supervisor_publish(inbox, envelope, {
        "schema": "cogcontinuum/federation/supervisor-job/1",
        "manifest": str(tmp_path / "synthetic-manifest.json"),
    })
    cli._supervisor_publish(inbox, claim, {"job": job})
    cli._supervisor_publish(inbox, result, {"job": job, "status": terminal})
    original = {p.name: p.read_bytes() for p in (envelope, claim, result)}
    # The archive command can reclaim a terminal job even when the bounded
    # active scan is already full. No active execution is permitted there.
    monkeypatch.setattr(cli, "_SUPERVISOR_ENTRY_LIMIT", 4)
    args = ["--inbox", str(inbox), "--job", job]
    assert cli.main(["supervisor-archive-review", *args]) == 0
    approval = json.loads(capsys.readouterr().out)["approval"]
    assert not (inbox / cli._ARCHIVE).exists()
    assert cli.main(["supervisor-archive", *args, "--approved-digest", "0" * 64]) == 1
    capsys.readouterr()
    assert all(p.exists() for p in (envelope, claim, result))
    archive = Namespace(command="supervisor-archive", inbox=str(inbox),
                        job=job, approved_digest=approval)
    unlink = type(envelope).unlink

    def interrupted(path, *a, **kw):
        if path == claim:
            raise OSError("Synthetic interruption after first marker removal")
        return unlink(path, *a, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(type(envelope), "unlink", interrupted)
        with pytest.raises(OSError):
            cli._supervisor_archive(archive)
    target = inbox / cli._ARCHIVE / (job + ".local.json")
    record = json.loads(target.read_bytes())
    assert record["markers"] == {suffix: original[job + suffix].hex()
                                  for suffix in (cli._JOB, cli._CLAIM, cli._RESULT)}
    assert envelope.exists() and claim.exists() and not result.exists()
    # An interrupted archive is terminal, never an uncertain claim or a
    # fresh job. The active count remains bounded and excludes archived IDs.
    assert cli._supervisor_jobs(inbox) == (set(), set())
    assert cli._supervisor_archive(archive) == {"status": "archived"}
    assert not any(p.exists() for p in (envelope, claim, result))
    observed = cli._supervisor_status(archive)
    assert observed["entries"] == 2
    assert observed["history_scope"] == "active_directory"
    assert observed["completed"] == observed["retired"] == 0
    # Exact re-submission cannot execute, even after restart/cleanup.
    envelope.write_bytes(original[envelope.name])
    envelope.chmod(0o600)
    assert cli._supervisor_jobs(inbox) == (set(), set())
    assert cli._supervisor_archive(archive) == {"status": "archived"}
    assert target.read_bytes() and not envelope.exists()
    # A changed envelope or invalid archive fails closed rather than
    # interpreting the digest as fresh authorization.
    cli._supervisor_publish(inbox, envelope, {
        "schema": "cogcontinuum/federation/supervisor-job/1",
        "manifest": str(tmp_path / "different.json"),
    })
    with pytest.raises(ValueError, match="conflict"):
        cli._supervisor_jobs(inbox)


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
def test_supervisor_archive_refuses_uncertain_job_and_unsafe_archive(tmp_path):
    from argparse import Namespace
    from cogcontinuum_federation import cli

    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    job = "a" * 64
    envelope = inbox / (job + cli._JOB)
    claim = inbox / (job + cli._CLAIM)
    cli._supervisor_publish(inbox, envelope, {
        "schema": "cogcontinuum/federation/supervisor-job/1",
        "manifest": str(tmp_path / "synthetic-manifest.json"),
    })
    cli._supervisor_publish(inbox, claim, {"job": job})
    args = Namespace(command="supervisor-archive-review", inbox=str(inbox), job=job)
    with pytest.raises(ValueError):
        cli._supervisor_archive(args)
    assert envelope.exists() and claim.exists()
    assert cli._supervisor_jobs(inbox) == (set(), {job})
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    (inbox / cli._ARCHIVE).symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        cli._supervisor_jobs(inbox)
    assert not list(outside.iterdir())

def test_remote_commit_fencing_and_ack_recovery(tls_material, tmp_path, monkeypatch):
    from cogcontinuum_federation import ownership as own
    from cogcontinuum_federation.identity import subject_id

    client, server, client_cert, server_cert = tls_material
    a, b = new_key(), new_key()
    aid, bid = subject_id(public_hex(a)), subject_id(public_hex(b))
    db = tmp_path / "authority.db"
    authority = own.CommitmentCoordinator(db)
    assert authority.initialize("task", aid) == 1

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()

        def request(key, epoch, action="1", payload="2", **overrides):
            fields = dict(domain="task", epoch=epoch, action_id=action*64,
                          payload_digest=payload*64, host=host, port=port,
                          client_cert=client_cert, server_cert=server_cert)
            fields.update(overrides)
            return own.make_commit_request(key, **fields)

        def exchange(raw, key, *, error=None, lose_ack=False):
            # Reopen the one authority file on every request (restart semantics).
            c = own.CommitmentCoordinator(db)
            pub = public_hex(key)
            send_approval = own.prepare_remote_commit(raw, owner_key=pub)
            admit_approval = own.prepare_remote_commit(raw, owner_key=pub, coordinator=c)
            assert send_approval != admit_approval
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(
                    own.admit_remote_commit, listener, c, raw, owner_key=pub,
                    context=server, approved_digest=admit_approval, timeout=5)
                if error is not None or lose_ack:
                    with pytest.raises((OSError, ValueError)):
                        own.submit_remote_commit(raw, owner_key=pub, context=client,
                                                 approved_digest=send_approval, timeout=5)
                    if lose_ack:
                        with pytest.raises(OSError, match="Synthetic ACK loss"):
                            future.result(timeout=7)
                    else:
                        with pytest.raises(ValueError, match=error):
                            future.result(timeout=7)
                    return
                result = own.submit_remote_commit(raw, owner_key=pub, context=client,
                                                  approved_digest=send_approval, timeout=5)
                assert future.result(timeout=7) == result
                return result

        first = request(a, 1)
        exchange(first, a, error="grant missing or revoked")
        authority.authorize_remote("task", owner_key=public_hex(a), epoch=1, client_cert="0"*64)
        exchange(first, a, error="grant missing or revoked")
        authority.authorize_remote("task", owner_key=public_hex(a), epoch=1, client_cert=client_cert)
        assert exchange(first, a) == "committed"
        assert exchange(first, a) == "already_committed"
        # An approved request from the old owner must fail even after it has
        # been signed, even for a previously admitted action.
        stale = request(a, 1, action="3")
        assert authority.handoff("task", expected_owner=aid, expected_epoch=1,
                                 successor=bid) == 2
        exchange(stale, a, error="Stale")
        exchange(first, a, error="Stale")
        exchange(request(b, 2), b, error="grant missing or revoked")
        authority.authorize_remote("task", owner_key=public_hex(b), epoch=2, client_cert=client_cert)
        assert exchange(request(b, 2), b) == "already_committed"
        exchange(request(b, 2, payload="4"), b, error="Conflicting")
        second = request(b, 2, action="3")
        write = own._write

        def drop_ack(tls, raw, deadline):
            if raw.startswith(own._COMMIT_ACK):
                raise OSError("Synthetic ACK loss")
            return write(tls, raw, deadline)

        with monkeypatch.context() as patch:
            patch.setattr(own, "_write", drop_ack)
            exchange(second, b, lose_ack=True)
        assert exchange(second, b) == "already_committed"
        authority.revoke_remote("task", owner_key=public_hex(b), epoch=2, client_cert=client_cert)
        exchange(second, b, error="grant missing or revoked")
        exchange(request(b, 2, action="5"), b, error="grant missing or revoked")
        with pytest.raises(ValueError, match="cannot reopen"):
            authority.authorize_remote("task", owner_key=public_hex(b), epoch=2, client_cert=client_cert)
        assert authority.commit("task", owner=bid, epoch=2, action_id="5"*64,
                                payload_digest="2"*64) == "committed"

    # A disconnected client cannot manufacture an acknowledgement or use a
    # client-side coordinator; the signed endpoint is now closed.
    with pytest.raises(OSError):
        own.submit_remote_commit(second, owner_key=public_hex(b), context=client,
                                 approved_digest=own.prepare_remote_commit(
                                     second, owner_key=public_hex(b)), timeout=1)


def test_remote_commit_requires_exact_review_identity_and_pins(tls_material, tmp_path):
    from cogcontinuum_federation import ownership as own
    from cogcontinuum_federation.identity import subject_id
    from cogcontinuum_federation.protocol import canonical, decode

    client, server, client_cert, server_cert = tls_material
    key = new_key()
    pub = public_hex(key)
    c = own.CommitmentCoordinator(tmp_path / "authority.db")
    other = own.CommitmentCoordinator(tmp_path / "other.db")
    c.initialize("task", subject_id(pub))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()
        args = dict(domain="task", epoch=1, action_id="1"*64, payload_digest="2"*64,
                    host=host, port=port, client_cert=client_cert, server_cert=server_cert)
        raw = own.make_commit_request(key, **args)
        approval = own.prepare_remote_commit(raw, owner_key=pub, coordinator=c)
        with pytest.raises(ValueError, match="Unapproved"):
            own.admit_remote_commit(listener, other, raw, owner_key=pub, context=server,
                                    approved_digest=approval)
        with pytest.raises(ValueError, match="Unapproved"):
            own.submit_remote_commit(raw, owner_key=pub, context=client,
                                     approved_digest=approval)
        with pytest.raises(ValueError, match="owner mismatch"):
            own.prepare_remote_commit(raw, owner_key=public_hex(new_key()))
        altered = decode(raw)
        altered["payload"]["epoch"] = 2
        with pytest.raises(ValueError, match="signature"):
            own.prepare_remote_commit(canonical(altered), owner_key=pub)
        # Even a signed and independently reviewed request with the wrong
        # certificate pin must be rejected before the authority transaction.
        bad = own.make_commit_request(key, **dict(args, client_cert="0"*64))
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                own.admit_remote_commit, listener, c, bad, owner_key=pub, context=server,
                approved_digest=own.prepare_remote_commit(bad, owner_key=pub, coordinator=c),
                timeout=5)
            with pytest.raises((OSError, ValueError)):
                own.submit_remote_commit(bad, owner_key=pub, context=client,
                                         approved_digest=own.prepare_remote_commit(
                                             bad, owner_key=pub), timeout=5)
            with pytest.raises(ValueError, match="pin mismatch"):
                future.result(timeout=7)
        # No rejected request was admitted.
        assert c.commit("task", owner=subject_id(pub), epoch=1, action_id="1"*64,
                        payload_digest="2"*64) == "committed"



@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
@pytest.mark.parametrize("lose_ack", [False, True])
def test_supervised_commit_real_process_retains_uncertain_responsibility(
        tls_material, tmp_path, monkeypatch, lose_ack):
    import signal
    from time import monotonic, sleep
    from cogcontinuum_federation import cli, ownership as own
    from cogcontinuum_federation.identity import subject_id
    from cogcontinuum_federation.protocol import canonical

    _, server, client_cert, server_cert = tls_material
    key = new_key()
    pub = public_hex(key)
    authority = own.CommitmentCoordinator(tmp_path / "authority.db")
    authority.initialize("task", subject_id(pub))
    authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert=client_cert)
    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    request = tmp_path / "synthetic.commit-request.local.json"
    manifest = tmp_path / "synthetic.commit-work.local.json"
    common = ["--inbox", str(inbox), "--ca", str(tmp_path / "ca.pem"),
              "--cert", str(tmp_path / "synthetic-client.pem"),
              "--key", str(tmp_path / "synthetic-client.key"), "--timeout", "5"]
    cmd = [sys.executable, "-m", "cogcontinuum_federation.cli", "supervise-commit", *common]
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()
        raw = own.make_commit_request(key, domain="task", epoch=1, action_id="1"*64,
                                      payload_digest="2"*64, host=host, port=port,
                                      server_cert=server_cert, client_cert=client_cert)
        request.write_bytes(raw)
        request.chmod(0o600)
        manifest.write_bytes(canonical({
            "schema": "cogcontinuum/federation/commit-worklist/1",
            "request": str(request), "owner_key": pub,
            "send_approval": own.prepare_remote_commit(raw, owner_key=pub),
        }))
        manifest.chmod(0o600)
        approval = json.loads(_cli("commit-run-review", *common, "--manifest", str(manifest)).stdout)["approval"]
        assert not list(inbox.iterdir())
        # Even a different correctly signed request cannot reuse the old
        # exact approval. Review failure must not claim or create a job.
        request.write_bytes(own.make_commit_request(
            key, domain="task", epoch=1, action_id="1"*64, payload_digest="5"*64,
            host=host, port=port, server_cert=server_cert, client_cert=client_cert))
        refused = _cli("commit-run-review", *common, "--manifest", str(manifest), check=False)
        assert refused.returncode == 1 and not list(inbox.iterdir())
        request.write_bytes(raw)
        cli._supervisor_publish(inbox, inbox / (approval + cli._JOB), {
            "schema": "cogcontinuum/federation/supervisor-job/1", "manifest": str(manifest),
        })
        claim, result = inbox / (approval + cli._CLAIM), inbox / (approval + cli._RESULT)
        write = own._write

        def check_claim(tls, data, deadline):
            if data.startswith(own._COMMIT_ACK):
                assert json.loads(claim.read_bytes()) == {"job": approval}
                if lose_ack:
                    raise OSError("Synthetic ACK loss")
            return write(tls, data, deadline)

        monkeypatch.setattr(own, "_write", check_claim)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                own.admit_remote_commit, listener, authority, raw, owner_key=pub, context=server,
                approved_digest=own.prepare_remote_commit(raw, owner_key=pub, coordinator=authority),
                timeout=10)
            child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                if lose_ack:
                    with pytest.raises(OSError, match="Synthetic ACK loss"):
                        future.result(timeout=12)
                    out, err = child.communicate(timeout=12)
                    assert child.returncode == 1 and not err
                    assert json.loads(out.splitlines()[-1]) == {"status": "blocked", "completed": 0}
                    assert claim.exists() and not result.exists()
                else:
                    assert future.result(timeout=12) == "committed"
                    deadline = monotonic() + 10
                    while not result.exists() and monotonic() < deadline:
                        sleep(0.05)
                    assert json.loads(result.read_bytes()) == {"job": approval, "status": "completed"}
                    child.send_signal(signal.SIGTERM)
                    out, err = child.communicate(timeout=12)
                    assert child.returncode == 2 and not err
                    assert json.loads(out.splitlines()[-1]) == {"status": "stopped", "completed": 1}
            finally:
                if child.poll() is None:
                    child.kill()
                child.communicate(timeout=10)
    # Authority may have committed even if the local writer saw no ACK.
    observed = _cli("commit-authority-status", "--authority", authority.path,
                    "--request", str(request), "--owner-key", pub)
    assert json.loads(observed.stdout) == {"status": "recorded", "current_owner": True}
    assert not observed.stderr
    # Closed authority endpoint: restarting must not attempt the same job.
    if lose_ack:
        restarted = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        assert restarted.returncode == 1
        assert json.loads(restarted.stdout.splitlines()[-1]) == {"status": "blocked", "completed": 0}
        assert claim.exists() and not result.exists()

        # Independent authority attestation over the exact historical request.
        # The writer has no database access in the reconciliation command.
        from cogcontinuum_federation.identity import private_bytes
        signer = new_key()
        authority_key = public_hex(signer)
        key_file = tmp_path / "receipt-signer.key"
        key_file.write_bytes(private_bytes(signer))
        key_file.chmod(0o600)
        receipt = tmp_path / "one.commit-receipt.local.json"
        export = ["--authority", authority.path, "--request", str(request),
                  "--owner-key", pub, "--authority-key", authority_key,
                  "--output", str(receipt)]
        reviewed = json.loads(_cli("commit-receipt-review", *export).stdout)["approval"]
        assert not receipt.exists()
        assert _cli("commit-receipt-export", *export, "--signing-key", str(key_file),
                    "--approved-digest", "0"*64, check=False).returncode == 1
        assert not receipt.exists()
        before = (tmp_path / "authority.db").read_bytes()
        assert json.loads(_cli("commit-receipt-export", *export, "--signing-key", str(key_file),
                               "--approved-digest", reviewed).stdout) == {"status": "receipt_file_published"}
        assert (tmp_path / "authority.db").read_bytes() == before
        wire = receipt.read_bytes()
        reconcile = [*common, "--job", approval, "--receipt", str(receipt),
                     "--authority-key", authority_key]
        wrong = list(reconcile)
        wrong[wrong.index("--authority-key") + 1] = public_hex(new_key())
        assert _cli("writer-reconcile-review", *wrong, check=False).returncode == 1
        tampered = json.loads(wire)
        tampered["signature"] = "0"*128
        receipt.write_bytes(canonical(tampered))
        assert _cli("writer-reconcile-review", *reconcile, check=False).returncode == 1
        receipt.write_bytes(wire)
        review = json.loads(_cli("writer-reconcile-review", *reconcile).stdout)["approval"]
        assert not result.exists()
        assert _cli("writer-reconcile", *reconcile, "--approved-digest",
                    "0"*64, check=False).returncode == 1
        assert json.loads(_cli("writer-reconcile", *reconcile, "--approved-digest",
                               review).stdout) == {"status": "reconciled_receipt"}
        marker = json.loads(result.read_bytes())
        assert marker["status"] == "reconciled_receipt" and marker["authority_key"] == authority_key
        assert cli._supervisor_jobs(inbox) == (set(), set())
        summary = json.loads(_cli("supervisor-status", "--inbox", str(inbox)).stdout)
        assert summary["completed"] == 0 and summary["reconciled_receipt"] == 1
        assert _cli("writer-reconcile-review", *reconcile, check=False).returncode == 1
        archive = ["--inbox", str(inbox), "--job", approval]
        approved = json.loads(_cli("supervisor-archive-review", *archive).stdout)["approval"]
        assert json.loads(_cli("supervisor-archive", *archive, "--approved-digest",
                               approved).stdout) == {"status": "archived"}
        cli._supervisor_publish(inbox, inbox / (approval + cli._JOB), {
            "schema": "cogcontinuum/federation/supervisor-job/1", "manifest": str(manifest),
        })
        assert cli._supervisor_jobs(inbox) == (set(), set())
    else:
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                try:
                    line = executor.submit(child.stdout.readline).result(timeout=10)
                    assert json.loads(line)["status"] == "supervising_private_inbox"
                except BaseException:
                    child.kill()
                    raise
            # Keep the restarted process alive long enough to scan the inbox.
            sleep(0.5)
            assert child.poll() is None
            child.send_signal(signal.SIGTERM)
            out, err = child.communicate(timeout=10)
            assert child.returncode == 2 and not err
            assert json.loads(out.splitlines()[-1]) == {"status": "stopped", "completed": 0}
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=10)


def test_commit_authority_observation_is_read_only_and_not_execution_permission(tmp_path):
    from cogcontinuum_federation import ownership as own
    from cogcontinuum_federation.identity import subject_id

    key = new_key()
    pub = public_hex(key)
    authority = own.CommitmentCoordinator(tmp_path / "authority.db")
    authority.initialize("task", subject_id(pub))
    args = dict(domain="task", epoch=1, action_id="1"*64, payload_digest="2"*64,
                host="127.0.0.1", port=9000, server_cert="3"*64, client_cert="4"*64)
    raw = own.make_commit_request(key, **args)
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        own.observe_remote_commit(missing, raw, owner_key=pub)
    assert not missing.exists()
    signer = new_key()
    with pytest.raises(ValueError, match="not observed"):
        own.prepare_commit_receipt(authority.path, raw, owner_key=pub,
                                   authority_key=public_hex(signer))
    assert own.observe_remote_commit(authority.path, raw, owner_key=pub) == {
        "status": "not_observed", "current_owner": True}
    authority.commit("task", owner=subject_id(pub), epoch=1,
                     action_id=args["action_id"], payload_digest=args["payload_digest"])
    authority.handoff("task", expected_owner=subject_id(pub), expected_epoch=1,
                      successor=subject_id(public_hex(new_key())))
    from pathlib import Path
    db = Path(authority.path)
    before = db.read_bytes()
    assert own.observe_remote_commit(authority.path, raw, owner_key=pub) == {
        "status": "recorded", "current_owner": False}
    conflict = own.make_commit_request(key, **dict(args, payload_digest="5"*64))
    assert own.observe_remote_commit(authority.path, conflict, owner_key=pub) == {
        "status": "conflict", "current_owner": False}
    assert db.read_bytes() == before
    authority_key = public_hex(signer)
    with pytest.raises(ValueError, match="not observed"):
        own.prepare_commit_receipt(authority.path, conflict, owner_key=pub,
                                   authority_key=authority_key)
    approval = own.prepare_commit_receipt(authority.path, raw, owner_key=pub,
                                         authority_key=authority_key)
    with pytest.raises(ValueError, match="signing key mismatch"):
        own.issue_commit_receipt(authority.path, raw, owner_key=pub,
                                 authority_key=authority_key, key=new_key(), approved_digest=approval)
    receipt = own.issue_commit_receipt(authority.path, raw, owner_key=pub,
                                       authority_key=authority_key, key=signer, approved_digest=approval)
    assert own.verify_commit_receipt(receipt, raw, owner_key=pub,
                                     authority_key=authority_key)["status"] == "recorded"
    with pytest.raises(ValueError, match="exact request"):
        own.verify_commit_receipt(receipt, conflict, owner_key=pub, authority_key=authority_key)
    assert db.read_bytes() == before


@pytest.mark.skipif(os.name != "posix", reason="Private POSIX durable intake")
@pytest.mark.parametrize("second_change", ["none", "handoff", "revoke", "checkpoint", "checkpoint_fresh"])
def test_supervised_authority_admits_multiple_exact_jobs(
        tls_material, tmp_path, second_change):
    import signal
    from pathlib import Path
    from cogcontinuum_federation import cli, ownership as own
    from cogcontinuum_federation.identity import subject_id
    from cogcontinuum_federation.protocol import canonical

    client, _, client_cert, server_cert = tls_material
    key = new_key()
    pub = public_hex(key)
    authority = own.CommitmentCoordinator(tmp_path / "authority.db")
    authority.initialize("task", subject_id(pub))
    authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert=client_cert)
    db = Path(authority.path)
    inbox = tmp_path / "authority-inbox"
    inbox.mkdir(mode=0o700)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        host, port = reservation.getsockname()
    common = ["--inbox", str(inbox), "--authority", authority.path,
              "--ca", str(tmp_path / "ca.pem"),
              "--cert", str(tmp_path / "synthetic-server.pem"),
              "--key", str(tmp_path / "synthetic-server.key"), "--timeout", "10"]
    guarded = second_change.startswith("checkpoint")
    if guarded:
        common.append("--require-checkpoint")
    cmd = [sys.executable, "-m", "cogcontinuum_federation.cli",
           "supervise-commit-authority", *common]

    def private_file(path, data):
        path.write_bytes(data)
        path.chmod(0o600)

    def prepare_job(index):
        raw = own.make_commit_request(key, domain="task", epoch=1,
                                      action_id=str(index)*64, payload_digest="a"*64,
                                      host=host, port=port, server_cert=server_cert,
                                      client_cert=client_cert)
        request = tmp_path / (str(index) + ".commit-request.local.json")
        manifest = tmp_path / (str(index) + ".commit-work.local.json")
        private_file(request, raw)
        admission = {
            "schema": "cogcontinuum/federation/commit-admission-worklist/1",
            "request": str(request), "owner_key": pub,
            "admit_approval": own.prepare_remote_commit(raw, owner_key=pub, coordinator=authority),
        }
        if guarded:
            private_file(manifest, canonical(admission))
            assert _cli("commit-admit-review", *common, "--manifest", str(manifest),
                        check=False).returncode == 1
            checkpoint = own.authority_checkpoint(db)
            reviewed = own.CommitmentCoordinator.open_existing(db, expected_checkpoint=checkpoint)
            admission["expected_checkpoint"] = checkpoint
            admission["admit_approval"] = own.prepare_remote_commit(raw, owner_key=pub, coordinator=reviewed)
        private_file(manifest, canonical(admission))
        review_args = ["commit-admit-review", *common, "--manifest", str(manifest)]
        before = db.read_bytes()
        missing = tmp_path / "missing.db"
        bad = list(review_args)
        bad[bad.index("--authority") + 1] = str(missing)
        assert _cli(*bad, check=False).returncode == 1
        assert not missing.exists()
        wrong_pin = list(review_args)
        wrong_pin[wrong_pin.index("--cert") + 1] = str(tmp_path / "synthetic-client.pem")
        assert _cli(*wrong_pin, check=False).returncode == 1
        approval = json.loads(_cli(*review_args).stdout)["approval"]
        assert db.read_bytes() == before
        return raw, manifest, approval

    first = prepare_job(1)
    second = prepare_job(2)
    assert not list(inbox.iterdir())

    def publish(job):
        raw, manifest, approval = job
        cli._supervisor_publish(inbox, inbox / (approval + cli._JOB), {
            "schema": "cogcontinuum/federation/supervisor-job/1",
            "manifest": str(manifest),
        })
        return raw, inbox / (approval + cli._CLAIM), inbox / (approval + cli._RESULT)

    child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        def next_event():
            with ThreadPoolExecutor(max_workers=1) as executor:
                try:
                    return json.loads(executor.submit(child.stdout.readline).result(timeout=12))
                except BaseException:
                    child.kill()
                    raise

        assert next_event()["status"] == "supervising_private_inbox"
        raw, claim, result = publish(first)
        assert next_event()["status"] == "listening_for_approved_commitment"
        assert claim.is_file() and not result.exists()
        assert own.submit_remote_commit(
            raw, owner_key=pub, context=client,
            approved_digest=own.prepare_remote_commit(raw, owner_key=pub),
            timeout=5) == "committed"
        assert next_event() == {"status": "job_completed", "completed": 1}
        assert json.loads(result.read_bytes())["status"] == "completed"

        if second_change == "checkpoint_fresh":
            second = prepare_job(2)
        raw, claim, result = publish(second)
        assert next_event()["status"] == "listening_for_approved_commitment"
        assert claim.is_file() and not result.exists()
        if second_change not in ("none", "checkpoint_fresh"):
            if second_change == "handoff":
                authority.handoff("task", expected_owner=subject_id(pub), expected_epoch=1,
                                  successor=subject_id(public_hex(new_key())))
            elif second_change == "revoke":
                authority.revoke_remote("task", owner_key=pub, epoch=1, client_cert=client_cert)
            with pytest.raises((ValueError, OSError)):
                own.submit_remote_commit(
                    raw, owner_key=pub, context=client,
                    approved_digest=own.prepare_remote_commit(raw, owner_key=pub), timeout=5)
            out, err = child.communicate(timeout=12)
            assert child.returncode == 1 and not err
            assert json.loads(out.splitlines()[-1]) == {"status": "blocked", "completed": 1}
            assert not result.exists()
            assert own.observe_remote_commit(authority.path, raw, owner_key=pub) == {
                "status": "not_observed", "current_owner": second_change != "handoff"}
            restarted = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            assert restarted.returncode == 1
            assert json.loads(restarted.stdout.splitlines()[-1]) == {"status": "blocked", "completed": 0}
        else:
            assert own.submit_remote_commit(
                raw, owner_key=pub, context=client,
                approved_digest=own.prepare_remote_commit(raw, owner_key=pub),
                timeout=5) == "committed"
            assert next_event() == {"status": "job_completed", "completed": 2}
            assert json.loads(result.read_bytes())["status"] == "completed"
            child.send_signal(signal.SIGTERM)
            out, err = child.communicate(timeout=12)
            assert child.returncode == 2 and not err
            assert json.loads(out.splitlines()[-1]) == {"status": "stopped", "completed": 2}
            assert own.observe_remote_commit(authority.path, raw, owner_key=pub) == {
                "status": "recorded", "current_owner": True}

            # Simulate the durable claim left by an interrupted supervisor.
            # The existing authority may have recorded the action even though
            # no transport ACK or local result was retained.
            third = prepare_job(3)
            raw, claim, result = publish(third)
            job = third[2]
            cli._supervisor_publish(inbox, claim, {"job": job})
            reconcile = [arg for arg in common if arg != "--require-checkpoint"] + ["--job", job]
            review_cmd = ["commit-reconcile-review", *reconcile]
            assert _cli(*review_cmd, check=False).returncode == 1
            assert not result.exists()
            assert authority.commit("task", owner=subject_id(pub), epoch=1,
                                    action_id="3"*64, payload_digest="a"*64) == "committed"
            before = db.read_bytes()
            review = json.loads(_cli(*review_cmd).stdout)
            assert review["observation"] == {"status": "recorded", "current_owner": True}
            assert not result.exists()
            assert _cli("commit-reconcile", *reconcile, "--approved-digest",
                        "0"*64, check=False).returncode == 1
            # Any changed approved worklist configuration must fail closed.
            wrong = list(reconcile)
            wrong[wrong.index("--timeout") + 1] = "11"
            assert _cli("commit-reconcile", *wrong, "--approved-digest",
                        review["approval"], check=False).returncode == 1
            assert not result.exists()
            # A handoff after review changes the observation and requires
            # independent review again, even for a recorded action.
            authority.handoff("task", expected_owner=subject_id(pub), expected_epoch=1,
                              successor=subject_id(public_hex(new_key())))
            before = db.read_bytes()
            assert _cli("commit-reconcile", *reconcile, "--approved-digest",
                        review["approval"], check=False).returncode == 1
            review = json.loads(_cli(*review_cmd).stdout)
            assert review["observation"] == {"status": "recorded", "current_owner": False}
            assert json.loads(_cli("commit-reconcile", *reconcile, "--approved-digest",
                                   review["approval"]).stdout) == {"status": "reconciled_recorded"}
            marker = json.loads(result.read_bytes())
            assert marker["status"] == "reconciled_recorded"
            assert marker["approval"] == review["approval"]
            assert marker["current_owner"] is False
            assert db.read_bytes() == before
            assert cli._supervisor_jobs(inbox) == (set(), set())
            summary = json.loads(_cli("supervisor-status", "--inbox", str(inbox)).stdout)
            assert summary["completed"] == 2 and summary["reconciled_recorded"] == 1
            assert _cli(*review_cmd, check=False).returncode == 1
            archive = ["--inbox", str(inbox), "--job", job]
            approved = json.loads(_cli("supervisor-archive-review", *archive).stdout)["approval"]
            assert json.loads(_cli("supervisor-archive", *archive, "--approved-digest",
                                   approved).stdout) == {"status": "archived"}
            publish(third)
            assert cli._supervisor_jobs(inbox) == (set(), set())
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)


@pytest.mark.parametrize("change", ["none", "handoff", "revoked", "source", "successor"])
def test_fenced_core_inspection_uses_live_authority_and_original_governor(
        tls_material, tmp_path, monkeypatch, change):
    import hashlib
    import sqlite3
    from cogcontinuum_federation import ownership as own
    from cogcontinuum_federation.identity import subject_id
    from memory_server import action_governor as governor
    from memory_server.responsibility import ResponsibilityLedger

    client, server, client_cert, server_cert = tls_material
    writer, successor = new_key(), new_key()
    pub = public_hex(writer)
    owner = subject_id(pub)
    authority = own.CommitmentCoordinator(tmp_path / "authority.db")
    authority.initialize("task", owner)
    authority.authorize_remote("task", owner_key=pub, epoch=1, client_cert=client_cert)
    db = MemoryDB(str(tmp_path / "core.db"))
    try:
        project = db.create_project("synthetic-inspection")["id"]
        store = CognitiveStore(db)
        asset = store.put(project, "method", "method", "Inspect fixture",
                          "Synthetic rationale", ["synthetic-evidence"])
        ResponsibilityLedger(store).commit(
            project, expected_digest=None, task_id="task-a", goal="Synthetic goal",
            next_action="Inspect fixture", blockers=[], source_revision="a"*40,
            cognitive_refs=["cognitive:{asset_id}@{revision}:{digest}".format(**asset)])
        review = governor.prepare_action(
            project, governor.compile_action_context(store, project),
            operation="inspect", resource="responsibility", arguments={})
        proposal, pin = review["proposal"], review["digest"]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            host, port = listener.getsockname()
            def request(key, epoch):
                return own.make_commit_request(
                    key, domain="task", epoch=epoch, action_id=pin,
                    payload_digest=pin, host=host, port=port,
                    client_cert=client_cert, server_cert=server_cert)
            raw = request(writer, 1)
            def execute(raw=raw, signer=pub, **overrides):
                args = dict(owner_key=signer, authorized_domain="task",
                            approved_request_sha256=hashlib.sha256(raw).hexdigest(),
                            reviewed_digest=pin, authorized_project_id=project,
                            current_source_revision="a"*40)
                return own.execute_fenced_inspection(
                    authority, store, proposal, raw, **(args | overrides))
            with pytest.raises(ValueError, match="current-owner commitment"):
                execute()
            with pytest.raises(ValueError, match="reviewed inspection"):
                execute(approved_request_sha256="0"*64)
            with pytest.raises(ValueError, match="reviewed inspection"):
                execute(authorized_domain="other")
            assert governor.read_action_claim(store, authorized_project_id=project) is None

            def exchange(raw, pub):
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(
                        own.admit_remote_commit, listener, authority, raw,
                        owner_key=pub, context=server, timeout=5,
                        approved_digest=own.prepare_remote_commit(
                            raw, owner_key=pub, coordinator=authority))
                    status = own.submit_remote_commit(
                        raw, owner_key=pub, context=client, timeout=5,
                        approved_digest=own.prepare_remote_commit(raw, owner_key=pub))
                    assert future.result(timeout=7) == status
                    return status
            assert exchange(raw, pub) == "committed"
            if change in ("handoff", "successor"):
                next_pub = public_hex(successor)
                authority.handoff("task", expected_owner=owner, expected_epoch=1,
                                  successor=subject_id(next_pub))
                if change == "successor":
                    authority.authorize_remote("task", owner_key=next_pub, epoch=2,
                                               client_cert=client_cert)
                    next_raw = request(successor, 2)
                    assert exchange(next_raw, next_pub) == "already_committed"
                    with pytest.raises(ValueError, match="current-owner commitment"):
                        execute(raw=next_raw, signer=next_pub)
                else:
                    with pytest.raises(ValueError, match="Stale"):
                        execute()
            elif change == "revoked":
                authority.revoke_remote("task", owner_key=pub, epoch=1,
                                        client_cert=client_cert)
                with pytest.raises(ValueError, match="grant missing or revoked"):
                    execute()
            elif change == "source":
                with pytest.raises(ValueError, match="source revision changed"):
                    execute(current_source_revision="b"*40)
            else:
                actual = governor.execute_local_inspection
                def inspect_under_lock(*args, **kwargs):
                    # Another authority writer cannot begin while Core executes.
                    other = sqlite3.connect(authority.path, timeout=0, isolation_level=None)
                    try:
                        with pytest.raises(sqlite3.OperationalError, match="locked"):
                            other.execute("BEGIN IMMEDIATE")
                    finally:
                        other.close()
                    return actual(*args, **kwargs)
                monkeypatch.setattr(governor, "execute_local_inspection", inspect_under_lock)
                observed = execute()
                assert observed["execution"] == "local_inspection_observed"
                assert observed["receipt"]["owner_id"] == owner
                assert governor.read_local_inspection(
                    store, authorized_project_id=project, reviewed_digest=pin) == observed
                with pytest.raises(ValueError, match="already consumed"):
                    execute()
                return
            assert governor.read_action_claim(store, authorized_project_id=project,
                                              reviewed_digest=pin) is None
            assert governor.read_local_inspection(
                store, authorized_project_id=project, reviewed_digest=pin) is None
    finally:
        db.close()


def test_etcd_anchor_gateway_mtls_and_authority_fail_closed(tls_material, tmp_path):
    """Synthetic HTTPS gateway; not an etcd cluster or cross-host evidence."""
    import base64
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from cogcontinuum_federation.anchor import EtcdAuthorityAnchor
    from cogcontinuum_federation.ownership import CommitmentCoordinator, authority_checkpoint

    client, server, _, pin = tls_material
    path = tmp_path / "anchor-authority.db"
    authority = CommitmentCoordinator(path)
    authority.initialize("task", "a"*64)
    original = authority_checkpoint(path)
    encode = lambda value: base64.b64encode(value.encode("ascii")).decode("ascii")
    key = encode("/cogcontinuum/authority/1/" + "b"*64)
    state = {"value": encode(original), "fault": None, "calls": []}

    class Gateway(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["calls"].append(self.path)
            assert self.headers["Authorization"] == "synthetic-token"
            result = {"header": {"cluster_id": "123"}}
            if self.path == "/v3/kv/range":
                assert body == {"key": key, "serializable": False}
                if state["fault"] != "missing":
                    result["kvs"] = [{"key": key, "value": state["value"]}]
            else:
                assert self.path == "/v3/kv/txn"
                compare, = body["compare"]
                put, = body["success"]
                assert compare == {"key": key, "target": "VALUE",
                                   "result": "EQUAL", "value": compare["value"]}
                assert put["request_put"]["key"] == key and body["failure"] == []
                if state["value"] == compare["value"] and state["fault"] != "reject":
                    state["value"] = put["request_put"]["value"]
                    if state["fault"] == "lost":
                        return  # CAS took effect but no HTTP reply
                    result.update(succeeded=True, responses=[{"response_put": {}}])
                else:
                    result["succeeded"] = False
            raw = json.dumps(result).encode("ascii")
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with HTTPServer(("127.0.0.1", 0), Gateway) as gateway:
        gateway.socket = server.wrap_socket(gateway.socket, server_side=True)
        kwargs = dict(host="127.0.0.1", port=gateway.server_port, context=client,
                      server_cert=pin, cluster_id="123", anchor_id="b"*64,
                      token="synthetic-token", timeout=3)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(gateway.serve_forever)
            try:
                anchor = EtcdAuthorityAnchor(**kwargs)
                with pytest.raises(ValueError, match="Public"):
                    EtcdAuthorityAnchor(**dict(kwargs, host="8.8.8.8"))
                with pytest.raises(RuntimeError):
                    EtcdAuthorityAnchor(**dict(kwargs, server_cert="0"*64)).read()
                assert state["calls"] == []  # pin checked before HTTP
                with pytest.raises(RuntimeError):
                    EtcdAuthorityAnchor(**dict(kwargs, cluster_id="456")).read()
                assert anchor.read() == original
                state["fault"] = "missing"
                with pytest.raises(ValueError, match="Existing nonleased"):
                    anchor.read()
                state["fault"] = None
                assert not anchor.compare_and_set("0"*64, "1"*64)
                guarded = CommitmentCoordinator.open_existing(path, anchor=anchor)
                args = dict(owner="a"*64, epoch=1, action_id="1"*64, payload_digest="2"*64)
                state["fault"] = "reject"
                with pytest.raises(ValueError, match="compare-and-set failed"):
                    guarded.commit("task", **args)
                assert authority_checkpoint(path) == original
                state["fault"] = None
                assert guarded.commit("task", **args) == "committed"
                current = authority_checkpoint(path)
                assert anchor.read() == current and current != original
                # Exercise the production CLI's reviewed anchor binding and
                # read-only reconciliation against the same synthetic gateway.
                from cogcontinuum_federation import cli, ownership as own
                from cogcontinuum_federation.identity import subject_id
                from cogcontinuum_federation.protocol import canonical

                signing = new_key()
                pub = public_hex(signing)
                owner = subject_id(pub)
                guarded.initialize("remote", owner)
                client_pin = tls_material[2]
                guarded.authorize_remote("remote", owner_key=pub, epoch=1, client_cert=client_pin)
                inbox = tmp_path / "anchor-inbox"
                inbox.mkdir(mode=0o700)

                def private_file(name, data):
                    file = tmp_path / name
                    file.write_bytes(data)
                    file.chmod(0o600)
                    return file

                token_file = private_file("anchor-token", b"synthetic-token")
                config = dict(host="127.0.0.1", port=gateway.server_port,
                              server_cert=pin, cluster_id="123", anchor_id="b"*64,
                              timeout=3, ca=str(tmp_path / "ca.pem"),
                              cert=str(tmp_path / "synthetic-client.pem"),
                              key=str(tmp_path / "synthetic-client.key"), token_file=str(token_file))
                config_file = private_file("anchor-config.json", canonical(config))
                other_file = private_file("other-anchor.json", canonical(dict(config, anchor_id="c"*64)))
                common = ["--inbox", str(inbox), "--authority", str(path),
                          "--ca", str(tmp_path / "ca.pem"),
                          "--cert", str(tmp_path / "synthetic-server.pem"),
                          "--key", str(tmp_path / "synthetic-server.key")]
                configured = common + ["--anchor-config", str(config_file)]
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                    listener.bind(("127.0.0.1", 0))
                    listener.listen(1)
                    host, port = listener.getsockname()
                    raw = own.make_commit_request(signing, domain="remote", epoch=1,
                                                  action_id="3"*64, payload_digest="4"*64,
                                                  host=host, port=port, server_cert=pin,
                                                  client_cert=client_pin)
                    request = private_file("anchor-request.json", raw)
                    individual = own.prepare_remote_commit(raw, owner_key=pub, coordinator=guarded)
                    manifest = private_file("anchor-manifest.json", canonical({
                        "schema": "cogcontinuum/federation/commit-admission-worklist/1",
                        "request": str(request), "owner_key": pub, "admit_approval": individual,
                    }))
                    calls = list(state["calls"])
                    review_args = ["commit-admit-review", "--manifest", str(manifest)]
                    assert _cli(*review_args, *common, check=False).returncode == 1
                    assert _cli(*review_args, *common, "--anchor-config",
                                str(other_file), check=False).returncode == 1
                    assert _cli(*review_args, *configured, "--require-checkpoint",
                                check=False).returncode != 0
                    job = json.loads(_cli(*review_args, *configured).stdout)["approval"]
                    assert state["calls"] == calls
                    work = cli.parser().parse_args([*review_args, *configured])
                    _, _, _, selected, _, approval = cli._authority_worklist(work)
                    assert approval == job and state["calls"] == calls
                    with ThreadPoolExecutor(max_workers=1) as peer:
                        accepted = peer.submit(own.admit_remote_commit, listener, selected, raw,
                                               owner_key=pub, context=server, approved_digest=individual)
                        assert own.submit_remote_commit(
                            raw, owner_key=pub, context=client,
                            approved_digest=own.prepare_remote_commit(raw, owner_key=pub)) == "committed"
                        assert accepted.result(timeout=10) == "committed"
                assert anchor.read() == authority_checkpoint(path)
                cli._supervisor_publish(inbox, inbox / (job + cli._JOB), {
                    "schema": "cogcontinuum/federation/supervisor-job/1",
                    "manifest": str(manifest),
                })
                cli._supervisor_publish(inbox, inbox / (job + cli._CLAIM), {"job": job})
                calls = list(state["calls"])
                reconcile = [*configured, "--job", job]
                review = json.loads(_cli("commit-reconcile-review", *reconcile).stdout)
                assert review["observation"] == {"status": "recorded", "current_owner": True}
                assert state["calls"] == calls
                result = inbox / (job + cli._RESULT)
                assert _cli("commit-reconcile", *reconcile, "--approved-digest",
                            "0"*64, check=False).returncode == 1
                assert state["calls"] == calls and not result.exists()
                current = authority_checkpoint(path)
                state["value"] = encode(original)
                assert _cli("commit-reconcile", *reconcile, "--approved-digest",
                            review["approval"], check=False).returncode == 1
                assert not result.exists() and authority_checkpoint(path) == current
                state["value"] = encode(current)
                calls = list(state["calls"])
                assert json.loads(_cli("commit-reconcile", *reconcile, "--approved-digest",
                                       review["approval"]).stdout) == {"status": "reconciled_recorded"}
                assert state["calls"] == calls + ["/v3/kv/range"]
                assert result.exists() and authority_checkpoint(path) == current
                # A second exact job is durably claimed before CAS. Simulate
                # a lost CAS reply, then repair only the missing local row.
                raw2 = own.make_commit_request(signing, domain="remote", epoch=1,
                                               action_id="5"*64, payload_digest="6"*64,
                                               host=host, port=port, server_cert=pin,
                                               client_cert=client_pin)
                request2 = private_file("anchor-request2.json", raw2)
                individual2 = own.prepare_remote_commit(raw2, owner_key=pub, coordinator=guarded)
                manifest2 = private_file("anchor-manifest2.json", canonical({
                    "schema": "cogcontinuum/federation/commit-admission-worklist/1",
                    "request": str(request2), "owner_key": pub, "admit_approval": individual2,
                }))
                job2 = json.loads(_cli("commit-admit-review", "--manifest",
                                       str(manifest2), *configured).stdout)["approval"]
                cli._supervisor_publish(inbox, inbox / (job2 + cli._JOB), {
                    "schema": "cogcontinuum/federation/supervisor-job/1",
                    "manifest": str(manifest2),
                })
                cli._supervisor_publish(inbox, inbox / (job2 + cli._CLAIM), {"job": job2})
                recovery = [*configured, "--job", job2, "--recover-anchor-ahead"]
                before = authority_checkpoint(path)
                calls = list(state["calls"])
                plan = json.loads(_cli("commit-reconcile-review", *recovery).stdout)
                assert plan["plan"]["previous"] == before
                assert plan["plan"]["successor"] != before
                assert state["calls"] == calls and authority_checkpoint(path) == before
                assert _cli("commit-reconcile", *recovery, "--approved-digest",
                            "0"*64, check=False).returncode == 1
                assert state["calls"] == calls
                # An approved candidate is not permission to advance the anchor.
                assert _cli("commit-reconcile", *recovery, "--approved-digest",
                            plan["approval"], check=False).returncode == 1
                assert state["calls"] == calls + ["/v3/kv/range"]
                assert authority_checkpoint(path) == before
                state["fault"] = "lost"
                with pytest.raises(RuntimeError):
                    guarded._commit("remote", owner=owner, epoch=1, action_id="5"*64,
                                    payload_digest="6"*64, client_cert=client_pin)
                state["fault"] = None
                assert authority_checkpoint(path) == before
                assert anchor.read() == plan["plan"]["successor"]
                marker2 = inbox / (job2 + cli._RESULT)
                # A different remote digest must not be accepted.
                advanced = state["value"]
                state["value"] = encode("e"*64)
                assert _cli("commit-reconcile", *recovery, "--approved-digest",
                            plan["approval"], check=False).returncode == 1
                assert not marker2.exists() and authority_checkpoint(path) == before
                state["value"] = advanced
                calls = list(state["calls"])
                assert json.loads(_cli("commit-reconcile", *recovery, "--approved-digest",
                                       plan["approval"]).stdout) == {"status": "reconciled_recorded"}
                assert state["calls"] == calls + ["/v3/kv/range"]
                current = authority_checkpoint(path)
                assert current == plan["plan"]["successor"] and marker2.exists()
                assert own.observe_remote_commit(path, raw2, owner_key=pub, anchor=anchor) == {
                    "status": "recorded", "current_owner": True}
                assert _cli("commit-reconcile", *recovery, "--approved-digest",
                            plan["approval"], check=False).returncode == 1
                assert authority_checkpoint(path) == current
                state["fault"] = "lost"
                with pytest.raises(RuntimeError):
                    guarded.handoff("task", expected_owner="a"*64, expected_epoch=1,
                                    successor="c"*64)
                assert authority_checkpoint(path) == current
                state["fault"] = None
                assert anchor.read() != current
                with pytest.raises(ValueError, match="anchor mismatch"):
                    CommitmentCoordinator.open_existing(path, anchor=anchor).commit("task", **args)
            finally:
                gateway.shutdown()
                future.result(timeout=5)


def test_real_etcd_anchor_gateway_persistence(etcd_tls_material, tmp_path):
    """Opt-in real single-member etcd; no external host or real cognition."""
    import http.client
    import shutil
    import time

    from cogcontinuum_federation.anchor import EtcdAuthorityAnchor
    from cogcontinuum_federation.ownership import CommitmentCoordinator, authority_checkpoint

    if os.environ.get("COGCONTINUUM_TEST_REAL_ETCD") != "1":
        pytest.skip("Set COGCONTINUUM_TEST_REAL_ETCD=1 with etcd and etcdctl on PATH")
    etcd, ctl = shutil.which("etcd"), shutil.which("etcdctl")
    assert etcd and ctl, "Real etcd acceptance requires both binaries"
    # Never use inherited etcd endpoint, credentials or configuration.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ETCD_", "ETCDCTL_"))}
    env["ETCDCTL_API"] = "3"
    client, _, _, pin = etcd_tls_material
    client_leaf = x509.load_pem_x509_certificate(
        (tmp_path / "synthetic-client.pem").read_bytes())
    assert not client_leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    server_leaf = x509.load_pem_x509_certificate(
        (tmp_path / "synthetic-server.pem").read_bytes())
    assert not server_leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    assert set(server_leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) == {
        ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH,
    }
    ca = str(tmp_path / "ca.pem")
    cert = str(tmp_path / "synthetic-client.pem")
    key = str(tmp_path / "synthetic-client.key")
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        port, peer_port = a.getsockname()[1], b.getsockname()[1]
    endpoint = f"https://127.0.0.1:{port}"
    peer = f"http://127.0.0.1:{peer_port}"
    data = tmp_path / "etcd-data"
    data.mkdir(mode=0o700)
    base = [etcd, "--name=synthetic", "--data-dir=" + str(data),
            "--listen-client-urls=" + endpoint, "--advertise-client-urls=" + endpoint,
            "--listen-peer-urls=" + peer, "--initial-advertise-peer-urls=" + peer,
            "--initial-cluster=synthetic=" + peer, "--initial-cluster-token=synthetic",
            "--cert-file=" + str(tmp_path / "synthetic-server.pem"),
            "--key-file=" + str(tmp_path / "synthetic-server.key"),
            "--trusted-ca-file=" + ca, "--client-cert-auth=true",
            "--enable-grpc-gateway=true"]
    anchor_id = "b" * 64
    anchor_key = "/cogcontinuum/authority/1/" + anchor_id
    unrelated = "/cogcontinuum/authority/1/" + "c" * 64
    authority_path = tmp_path / "authority.db"
    authority = CommitmentCoordinator(authority_path)
    authority.initialize("task", "a" * 64)
    original = authority_checkpoint(authority_path)

    def command(*args, admin=False, check=True):
        cmd = [ctl, "--endpoints=" + endpoint, "--cacert=" + ca,
               "--cert=" + cert, "--key=" + key, "--dial-timeout=2s",
               "--command-timeout=3s"]
        if admin:
            cmd.append("--user=root:synthetic-root-password")
        return subprocess.run(cmd + list(args), env=env, capture_output=True,
                              text=True, check=check, timeout=8)

    def gateway(path, body, context=client):
        connection = http.client.HTTPSConnection("127.0.0.1", port,
                                                 context=context, timeout=5)
        try:
            connection.request("POST", path, json.dumps(body).encode("ascii"),
                               {"Content-Type": "application/json"})
            with connection.getresponse() as response:
                raw = response.read(16385)
                # Only this isolated fictional service is contacted here;
                # show the protocol error, not a successful auth token.
                if response.status != 200:
                    pytest.fail(f"Synthetic etcd gateway HTTP {response.status}: {raw[:1024]!r}")
                return json.loads(raw)
        finally:
            connection.close()

    def token():
        return gateway("/v3/auth/authenticate", {
            "name": "anchor-writer", "password": "synthetic-writer-password",
        })["token"]

    def wait_ready(process, *, admin=False):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            assert process.poll() is None, "Real etcd exited before readiness"
            try:
                response = command("endpoint", "health", admin=admin, check=False)
                if response.returncode == 0:
                    return
            except subprocess.TimeoutExpired:
                pass
            time.sleep(0.2)
        pytest.fail("Real etcd did not become healthy")

    def start():
        return subprocess.Popen(base, env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)

    def stop(process):
        if process.poll() is None:
            # Abrupt process death after acknowledged CAS; retain actual WAL.
            process.kill()
        process.wait(timeout=10)

    process = start()
    try:
        wait_ready(process)
        status = json.loads(command("endpoint", "status", "-w", "json").stdout)
        cluster_id = str(status[0]["Status"]["header"]["cluster_id"])
        command("put", anchor_key, original)
        command("put", unrelated, original)
        command("role", "add", "root")
        command("user", "add", "root:synthetic-root-password")
        command("user", "grant-role", "root", "root")
        command("role", "add", "anchor-scope")
        command("role", "grant-permission", "anchor-scope", "readwrite", anchor_key)
        command("user", "add", "anchor-writer:synthetic-writer-password")
        command("user", "grant-role", "anchor-writer", "anchor-scope")
        command("auth", "enable")

        kwargs = dict(host="127.0.0.1", port=port, context=client,
                      server_cert=pin, cluster_id=cluster_id, anchor_id=anchor_id,
                      token=token(), timeout=5)
        anchor = EtcdAuthorityAnchor(**kwargs)
        assert anchor.read() == original
        with pytest.raises(RuntimeError):
            EtcdAuthorityAnchor(**dict(kwargs, token="invalid-token")).read()
        with pytest.raises(RuntimeError):
            EtcdAuthorityAnchor(**dict(kwargs, context=ssl.create_default_context(
                cafile=ca))).read()
        other = EtcdAuthorityAnchor(**dict(kwargs, anchor_id="c" * 64))
        with pytest.raises(RuntimeError):
            other.read()
        with pytest.raises(RuntimeError):
            other.compare_and_set(original, "1" * 64)
        assert not anchor.compare_and_set("0" * 64, "1" * 64)
        assert anchor.read() == original
        guarded = CommitmentCoordinator.open_existing(authority_path, anchor=anchor)
        args = dict(owner="a" * 64, epoch=1, action_id="1" * 64,
                    payload_digest="2" * 64)
        assert guarded.commit("task", **args) == "committed"
        current = authority_checkpoint(authority_path)
        assert current != original and anchor.read() == current
        stop(process)
        with pytest.raises(RuntimeError):
            guarded.handoff("task", expected_owner="a" * 64, expected_epoch=1,
                            successor="d" * 64)
        assert authority_checkpoint(authority_path) == current
        process = start()
        wait_ready(process, admin=True)
        # Simple auth tokens need not survive restart; obtain a new scoped token.
        restarted = EtcdAuthorityAnchor(**dict(kwargs, token=token()))
        assert restarted.read() == current
        reopened = CommitmentCoordinator.open_existing(authority_path, anchor=restarted)
        assert reopened.handoff("task", expected_owner="a" * 64, expected_epoch=1,
                                successor="d" * 64) == 2
        assert restarted.read() == authority_checkpoint(authority_path)
        assert command("get", unrelated, "--print-value-only", admin=True).stdout.strip() == original
        # Actual etcd CAS succeeds, but inject a failure at the client/SQLite
        # boundary. The exact successor must survive a process restart.
        from cogcontinuum_federation import ownership as own
        from cogcontinuum_federation.identity import subject_id

        signing = new_key()
        pub = public_hex(signing)
        owner = subject_id(pub)
        client_pin = etcd_tls_material[2]
        reopened.initialize("recover", owner)
        reopened.authorize_remote("recover", owner_key=pub, epoch=1, client_cert=client_pin)
        raw = own.make_commit_request(
            signing, domain="recover", epoch=1, action_id="3"*64, payload_digest="4"*64,
            host="127.0.0.1", port=port, server_cert=pin, client_cert=client_pin)
        admission = own.prepare_remote_commit(raw, owner_key=pub, coordinator=reopened)
        recovery = dict(owner_key=pub, admission_approval=admission, claim="5"*64)
        plan = own._recover_anchored_commit(reopened, raw, **recovery)
        before = authority_checkpoint(authority_path)
        assert plan["plan"]["previous"] == before
        original_cas = restarted.compare_and_set

        def lost_reply(old, new):
            assert original_cas(old, new)
            raise RuntimeError("Injected loss after real CAS")

        restarted.compare_and_set = lost_reply
        try:
            with pytest.raises(RuntimeError, match="Injected loss"):
                reopened._commit("recover", owner=owner, epoch=1, action_id="3"*64,
                                 payload_digest="4"*64, client_cert=client_pin)
        finally:
            restarted.compare_and_set = original_cas
        assert authority_checkpoint(authority_path) == before
        stop(process)
        process = start()
        wait_ready(process, admin=True)
        restarted = EtcdAuthorityAnchor(**dict(kwargs, token=token()))
        reopened = CommitmentCoordinator.open_existing(authority_path, anchor=restarted)
        assert restarted.read() == plan["plan"]["successor"]
        assert own._recover_anchored_commit(
            reopened, raw, **recovery, approved_digest=plan["approval"])["status"] == "recovered"
        assert authority_checkpoint(authority_path) == restarted.read()
        assert own.observe_remote_commit(authority_path, raw, owner_key=pub, anchor=restarted) == {
            "status": "recorded", "current_owner": True}
        # Simulate an independently observed anchor-ahead state, without rollback.
        final = authority_checkpoint(authority_path)
        assert restarted.compare_and_set(final, "e" * 64)
        with pytest.raises(ValueError, match="anchor mismatch"):
            reopened.commit("task", **args)
        assert authority_checkpoint(authority_path) == final
    finally:
        stop(process)
