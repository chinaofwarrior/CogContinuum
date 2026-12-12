"""Optional single-event, mutually authenticated private-network transfer.

No automatic discovery, background listener, provider call, core mutation,
or retry. Operators provision TLS certificates and approve exact offers.
Receiving an encrypted file is not authorization to import its cognition.
"""
from contextlib import contextmanager
import hashlib
import hmac
import ipaddress
import os
from pathlib import Path
import socket
import ssl
import stat
import struct
from time import monotonic

from .identity import hex_value
from .ledger import FederationLedger
from .protocol import MAX_WIRE_BYTES, canonical, decode, digest, verify, verify_revocation

SCHEMA = "cogcontinuum/federation/transfer-offer/1"
CLOSURE_SCHEMA = "cogcontinuum/federation/closure-offer/1"
_FIELDS = {"schema", "host", "port", "server_cert", "client_cert",
           "origin_key", "recipient", "channel", "event_id", "wire_sha256"}
_NETWORKS = tuple(ipaddress.IPv4Network(n) for n in
                  ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_ACK = b"CC-ACK/1\0"


def _host(value):
    if type(value) is not str:
        raise ValueError("Numeric private IPv4 endpoint required")
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError as exc:
        raise ValueError("Numeric private IPv4 endpoint required") from exc
    if str(address) != value or not any(address in network for network in _NETWORKS):
        raise ValueError("Public or noncanonical endpoint refused")
    return value


def _offer(value):
    value = decode(canonical(value))
    if type(value) is not dict or set(value) != _FIELDS or value["schema"] not in (SCHEMA, CLOSURE_SCHEMA):
        raise ValueError("Invalid transfer offer")
    _host(value["host"])
    if type(value["port"]) is not int or not 1 <= value["port"] <= 65535:
        raise ValueError("Invalid transfer port")
    for field in ("server_cert", "client_cert", "origin_key", "recipient",
                  "channel", "event_id", "wire_sha256"):
        hex_value(value[field])
    return value


def make_offer(raw, *, origin_key, host, port, server_cert, client_cert):
    """Review the exact already-approved signed wire and pinned peer certificates."""
    env = verify(raw, origin_key)
    p = env["payload"]
    return _offer(dict(schema=SCHEMA, host=host, port=port,
                       server_cert=server_cert, client_cert=client_cert,
                       origin_key=origin_key, recipient=p["recipient"],
                       channel=p["channel"], event_id=env["event_id"],
                       wire_sha256=hashlib.sha256(raw).hexdigest()))


def make_closure_offer(raw, *, origin_key, host, port, server_cert, client_cert):
    """Bind a signed terminal notice, not a Passport, to the pinned endpoint."""
    env = verify_revocation(raw, origin_key)
    p = env["payload"]
    return _offer(dict(schema=CLOSURE_SCHEMA, host=host, port=port,
                       server_cert=server_cert, client_cert=client_cert,
                       origin_key=origin_key, recipient=p["recipient"],
                       channel=p["channel"], event_id=digest(p),
                       wire_sha256=hashlib.sha256(raw).hexdigest()))


def _wire_limit(offer):
    return 2048 if offer["schema"] == CLOSURE_SCHEMA else MAX_WIRE_BYTES


def _wire(raw, offer):
    if offer["schema"] == CLOSURE_SCHEMA:
        env = verify_revocation(raw, offer["origin_key"])
        identity = digest(env["payload"])
    else:
        env = verify(raw, offer["origin_key"])
        identity = env["event_id"]
    p = env["payload"]
    if (identity != offer["event_id"] or p["recipient"] != offer["recipient"]
            or p["channel"] != offer["channel"]
            or hashlib.sha256(raw).hexdigest() != offer["wire_sha256"]):
        raise ValueError("Wire differs from the exact transfer offer")
    return env


def _output(path, *, recover_existing=False):
    path = Path(path)
    if path.name in ("", ".", ".."):
        raise ValueError("Quarantine file required")
    output = path.parent.resolve(strict=True) / path.name
    if not recover_existing and os.path.lexists(output):
        raise ValueError("Quarantine file already exists")
    return output


def _read_private(path, limit):
    """Read a bounded private regular file inside a trusted directory."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("Regular quarantine file required")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or not os.path.samestat(before, info)
                or (os.name == "posix" and stat.S_IMODE(info.st_mode) & 0o077)):
            raise ValueError("Private regular quarantine file required")
        raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError("Invalid bounded private file length")
    return raw


def _existing_wire(path, offer):
    """Read only an exact, bounded private quarantine in a trusted directory."""
    raw = _read_private(path, _wire_limit(offer))
    _wire(raw, offer)
    return raw


def prepare_send(offer):
    """Return a review digest, not consent or peer authentication."""
    return digest(["cogcontinuum/transport-approval/1", "send", _offer(offer)])


def prepare_recovery(offer, max_attempts):
    """Review a fixed finite budget; does not authorize a disclosure."""
    if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
        raise ValueError("Recovery budget must be 1..5")
    return digest(["cogcontinuum/recovery-plan/1", _offer(offer), max_attempts])


def prepare_recovery_attempt(offer, attempt):
    """Independent review of one ordinal for the same exact offer."""
    if type(attempt) is not int or not 1 <= attempt <= 5:
        raise ValueError("Invalid recovery ordinal")
    return digest(["cogcontinuum/recovery-attempt/1", _offer(offer), attempt])


def prepare_receive(offer, path, *, recover_existing=False):
    """Bind approval to exact event, destination and new/recovery action."""
    offer = _offer(offer)
    output = _output(path, recover_existing=recover_existing)
    if recover_existing:
        _existing_wire(output, offer)
    action = "recover_receive" if recover_existing else "receive"
    return digest(["cogcontinuum/transport-approval/1", action, offer, str(output)])


def client_tls(*, ca_file, cert_file, key_file):
    """Trust only explicitly provisioned CA material; require IP SAN validation."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cafile=str(ca_file))
    context.load_cert_chain(str(cert_file), str(key_file))
    return context


def server_tls(*, ca_file, cert_file, key_file):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=str(ca_file))
    context.load_cert_chain(str(cert_file), str(key_file))
    return context


def certificate_digest(pem_file):
    """Digest of a provisioned single leaf certificate in PEM form."""
    raw = Path(pem_file).read_bytes()
    if len(raw) > 65536 or raw.count(b"-----BEGIN CERTIFICATE-----") != 1:
        raise ValueError("One bounded leaf certificate required")
    try:
        der = ssl.PEM_cert_to_DER_cert(raw.decode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Invalid leaf certificate") from exc
    return hashlib.sha256(der).hexdigest()


def _context(context, *, client):
    protocol = ssl.PROTOCOL_TLS_CLIENT if client else ssl.PROTOCOL_TLS_SERVER
    if (not isinstance(context, ssl.SSLContext) or context.protocol != protocol
            or context.verify_mode != ssl.CERT_REQUIRED
            or context.minimum_version < ssl.TLSVersion.TLSv1_2
            or (client and not context.check_hostname)):
        raise ValueError("Explicit mutually authenticated TLS context required")


def _deadline(timeout):
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError("Bounded transfer timeout required")
    return monotonic() + timeout


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Transfer deadline exceeded")
    return remaining


def _pin(connection, expected):
    cert = connection.getpeercert(binary_form=True)
    if not cert or not hmac.compare_digest(hashlib.sha256(cert).hexdigest(), expected):
        raise ValueError("TLS peer certificate pin mismatch")


def _read(connection, count, deadline):
    chunks, left = [], count
    while left:
        connection.settimeout(_remaining(deadline))
        data = connection.recv(min(left, 65536))
        if not data:
            raise ValueError("Incomplete transfer")
        chunks.append(data)
        left -= len(data)
    return b"".join(chunks)


def _write(connection, raw, deadline):
    connection.settimeout(_remaining(deadline))
    connection.sendall(raw)


@contextmanager
def _send_owner(ledger, commitment):
    """Nonblocking local process ownership of one exact offer.

    Hold through the socket and receipt transaction. The OS releases ownership
    on process exit, but the durable intent remains unknown until reconciled.
    Never unlink the lock inode: another process may already have opened it.
    """
    commitment = hex_value(commitment)
    database = Path(ledger.path)
    if database.stat().st_nlink != 1:
        raise ValueError("A single canonical local ledger file is required")
    path = database.with_name(database.name + ".send-" + commitment + ".lock")
    with _local_owner(path):
        yield


class _OwnerBusy(ValueError):
    """The validated local ownership inode is currently locked."""


@contextmanager
def _local_owner(path, *, probe=False):
    """Acquire ownership, or briefly probe an existing POSIX inode read-only."""
    if probe and os.name != "posix":
        raise ValueError("POSIX ownership probe required")
    flags = (os.O_RDONLY if probe else os.O_RDWR | os.O_CREAT) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        before = path.lstat()
    except FileNotFoundError:
        before = None
    if before is not None and not stat.S_ISREG(before.st_mode):
        raise ValueError("Private regular send ownership file required")
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != 0
                or not os.path.samestat(info, path.lstat())
                or (before is not None and not os.path.samestat(before, info))
                or (os.name == "posix" and stat.S_IMODE(info.st_mode) & 0o077)):
            raise ValueError("Private regular send ownership file required")
        if os.name == "posix":
            import fcntl
            try:
                fcntl.flock(fd, (fcntl.LOCK_SH if probe else fcntl.LOCK_EX) | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise _OwnerBusy("Exact offer already in flight") from exc
        elif os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ValueError("Exact offer ownership unavailable") from exc
        else:
            raise ValueError("Unsupported local send ownership platform")
        yield
    finally:
        os.close(fd)


def send_once(ledger, offer, *, outbound_approval=None, notice=None, context, approved_digest, timeout=30,
              recovery_attempt=None, recovery_approval=None):
    """Send only an approved durable outbox event under a current local grant.

    The durable intent commit is the final local admission check. Revocation
    after that commit cannot retract bytes from an admitted in-flight transfer.
    ACK is not a core import receipt.
    """
    offer = _offer(offer)
    if hex_value(approved_digest) != prepare_send(offer):
        raise ValueError("Unapproved transfer")
    if recovery_attempt is not None:
        if hex_value(recovery_approval) != prepare_recovery_attempt(offer, recovery_attempt):
            raise ValueError("Unapproved recovery attempt")
    elif recovery_approval is not None:
        raise ValueError("Recovery ordinal required")
    _context(context, client=True)
    if not isinstance(ledger, FederationLedger):
        raise ValueError("Scoped federation outbox required")
    closure = offer["schema"] == CLOSURE_SCHEMA
    if closure:
        if notice is None or outbound_approval is not None:
            raise ValueError("Exact signed closure required")
        raw = notice
        _wire(raw, offer)
        ledger.validate_outbound_revocation(raw)
    else:
        if notice is not None or outbound_approval is None:
            raise ValueError("Exact approved Passport outbox required")
        raw = ledger.read_outbound(offer["channel"], offer["event_id"],
                                   approved_digest=outbound_approval)
        _wire(raw, offer)
    commitment = prepare_send(offer)
    with _send_owner(ledger, commitment):
        deadline = _deadline(timeout)
        # A crash or failed ACK after admission leaves an exact durable intent.
        # Recheck the local grant in this transaction; no network call on failure.
        ledger._record_transport_intent(offer["channel"], offer["event_id"], raw,
                                        offer_digest=commitment, closure=closure,
                                        recovery_attempt=recovery_attempt)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            connection.settimeout(_remaining(deadline))
            connection.connect((offer["host"], offer["port"]))
            connection.settimeout(_remaining(deadline))
            with context.wrap_socket(connection, server_hostname=offer["host"]) as tls:
                _pin(tls, offer["server_cert"])
                _write(tls, struct.pack("!I", len(raw)), deadline)
                _write(tls, raw, deadline)
                expected = _ACK + bytes.fromhex(offer["wire_sha256"])
                if not hmac.compare_digest(_read(tls, len(expected), deadline), expected):
                    raise ValueError("Invalid quarantine acknowledgement")
        # Only the actual pinned TLS response reaches this point. A local commit
        # failure is not reported as success; the peer may already hold the file.
        if closure:
            ledger._record_revocation_transport_ack(raw, offer_digest=commitment)
            return {"event_id": offer["event_id"], "status": "peer_closure_file_acknowledged"}
        ledger._record_transport_ack(offer["channel"], offer["event_id"], raw,
                                     offer_digest=commitment)
        return {"event_id": offer["event_id"], "status": "peer_file_acknowledged"}


def receive_once(listener, offer, path, *, context, approved_digest, timeout=30,
                 recover_existing=False):
    """Accept one connection on an explicitly bound socket, then return.

    Normal delivery publishes to a new quarantine. Explicit recovery only
    re-acknowledges already stored, matching bytes; it never rewrites them.
    The host separately authorizes ledger.receive/apply. No automatic retry.
    """
    from memory_server.passport_cli import _write_new

    offer = _offer(offer)
    output = _output(path, recover_existing=recover_existing)
    if hex_value(approved_digest) != prepare_receive(
            offer, output, recover_existing=recover_existing):
        raise ValueError("Unapproved quarantine transfer")
    _context(context, client=False)
    if (not isinstance(listener, socket.socket) or listener.family != socket.AF_INET
            or listener.getsockname() != (offer["host"], offer["port"])):
        raise ValueError("Listener differs from the approved private endpoint")
    deadline = _deadline(timeout)
    previous_timeout = listener.gettimeout()
    try:
        listener.settimeout(_remaining(deadline))
        connection, _ = listener.accept()
    finally:
        listener.settimeout(previous_timeout)
    with connection:
        connection.settimeout(_remaining(deadline))
        with context.wrap_socket(connection, server_side=True) as tls:
            _pin(tls, offer["client_cert"])
            size = struct.unpack("!I", _read(tls, 4, deadline))[0]
            if not 0 < size <= _wire_limit(offer):
                raise ValueError("Invalid bounded transfer length")
            raw = _read(tls, size, deadline)
            _wire(raw, offer)
            if recover_existing:
                # Revalidate after the network exchange; never create or replace
                # the quarantine on recovery, even if it has disappeared.
                if not hmac.compare_digest(_existing_wire(output, offer), raw):
                    raise ValueError("Existing quarantine differs from received wire")
            else:
                # Existing core publication helper: stage/fsync, then publish
                # complete bytes without overwriting an existing path or symlink.
                _write_new(output, raw)
            _write(tls, _ACK + bytes.fromhex(offer["wire_sha256"]), deadline)
    if offer["schema"] == CLOSURE_SCHEMA:
        status = "closure_file_reacknowledged" if recover_existing else "closure_file_published"
    else:
        status = "quarantine_file_reacknowledged" if recover_existing else "quarantine_file_published"
    return {"event_id": offer["event_id"], "status": status}
