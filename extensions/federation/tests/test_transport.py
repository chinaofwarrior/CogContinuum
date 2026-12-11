from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import ipaddress
import socket
import ssl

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

    def leaf(name, usage):
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5))
                   .not_valid_after(now + timedelta(hours=1))
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .add_extension(x509.ExtendedKeyUsage([usage]), critical=False))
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

    client = leaf("synthetic-client", ExtendedKeyUsageOID.CLIENT_AUTH)
    server = leaf("synthetic-server", ExtendedKeyUsageOID.SERVER_AUTH)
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


def test_mtls_socket_delivery_then_separate_core_review(exchange, tls_material, tmp_path):
    origin, b, sb, q, revision, channel, wire, a, outbound = exchange
    client, server, _, _ = tls_material
    path = tmp_path / "quarantine.json"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        offer = _offer(listener, origin, wire, tls_material)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                receive_once, listener, offer, path, context=server,
                approved_digest=prepare_receive(offer, path), timeout=10)
            sent = send_once(a, offer, outbound_approval=outbound, context=client,
                             approved_digest=prepare_send(offer), timeout=10)
            received = future.result(timeout=12)
    assert sent["status"] == "peer_file_acknowledged"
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
