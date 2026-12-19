"""A single authoritative local commitment coordinator, not consensus.

No automatic failover, leases, or arbitrary external-effect execution.
Every authoritative commitment must be admitted by this same durable
coordinator. A disconnected writer has no independent commit authority.
"""
from contextlib import contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import socket
import sqlite3
import stat
import struct

from cryptography.exceptions import InvalidSignature

from .identity import hex_value, public_hex, public_key, subject_id
from .ledger import _check_private_file, _core_path, _project, _transaction
from .protocol import canonical, decode, digest
from .transport import _context, _deadline, _host, _pin, _read, _remaining, _write

MAX_EPOCH = 2**63 - 2


class CommitmentCoordinator:
    def __init__(self, path):
        self.path = str(Path(path).resolve())
        self._anchor = None
        self._expected_checkpoint = None
        with _transaction(self.path) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS ownership (
                domain TEXT PRIMARY KEY, owner TEXT NOT NULL, epoch INTEGER NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS commitments (
                domain TEXT NOT NULL REFERENCES ownership(domain),
                action_id TEXT NOT NULL, owner TEXT NOT NULL, epoch INTEGER NOT NULL,
                payload_digest TEXT NOT NULL, PRIMARY KEY(domain,action_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS remote_commit_grants (
                domain TEXT NOT NULL REFERENCES ownership(domain),
                owner TEXT NOT NULL, epoch INTEGER NOT NULL, client_cert TEXT NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)),
                PRIMARY KEY(domain,owner,epoch,client_cert))""")

    @classmethod
    def open_existing(cls, path, *, anchor=None, expected_checkpoint=None):
        """Select an existing authority; optional trusted-host rollback guard.

        The anchor must provide linearizable read() and durable
        compare_and_set(old_digest, new_digest) -> bool. Provision it
        independently, never from an unreviewed recovery candidate. The
        trusted host must prevent unguarded access and use one authority;
        this API is not consensus or automatic failover. Alternatively,
        expected_checkpoint pins an independently retained exact pre-state
        for one reviewed operation, without advancing an online anchor.
        """
        if anchor is not None and expected_checkpoint is not None:
            raise ValueError("Select either an online anchor or an exact pre-state checkpoint")
        if anchor is not None and not all(callable(getattr(anchor, name, None))
                                          for name in ("read", "compare_and_set")):
            raise ValueError("Independent authority anchor interface required")
        coordinator = cls.__new__(cls)
        coordinator.path = str(_existing_authority_path(path))
        coordinator._anchor = anchor
        coordinator._expected_checkpoint = (None if expected_checkpoint is None
                                            else hex_value(expected_checkpoint))
        return coordinator

    @contextmanager
    def _authority_transaction(self):
        with _transaction(_existing_authority_path(self.path), create=False) as c:
            if self._anchor is None:
                if (self._expected_checkpoint is not None and not hmac.compare_digest(
                        _authority_state_digest(c), self._expected_checkpoint)):
                    raise ValueError("Authority transaction checkpoint mismatch")
                yield c
                return
            previous = _authority_state_digest(c)
            if not hmac.compare_digest(previous, hex_value(self._anchor.read())):
                raise ValueError("Authority anchor mismatch; stop for recovery")
            yield c
            successor = _authority_state_digest(c)
            # Advance the independent anchor before SQLite commits. A lost
            # reply or failed local commit may strand the anchor ahead; do
            # not roll it back or retry blindly. A mismatch blocks all
            # subsequent guarded operations until trusted recovery.
            if self._anchor.compare_and_set(previous, successor) is not True:
                raise ValueError("Authority anchor compare-and-set failed")

    def initialize(self, domain, owner):
        domain, owner = _project(domain), hex_value(owner)
        with self._authority_transaction() as c:
            if c.execute("SELECT 1 FROM ownership WHERE domain=?", (domain,)).fetchone():
                raise ValueError("Ownership already initialized")
            c.execute("INSERT INTO ownership VALUES (?,?,1)", (domain, owner))
        return 1

    @staticmethod
    def _current(c, domain, owner, epoch):
        if type(epoch) is not int or not 1 <= epoch <= MAX_EPOCH:
            raise ValueError("Invalid fencing epoch")
        row = c.execute("SELECT owner,epoch FROM ownership WHERE domain=?",
                        (_project(domain),)).fetchone()
        if row is None or (row["owner"], row["epoch"]) != (hex_value(owner), epoch):
            raise ValueError("Stale execution owner or epoch")

    def handoff(self, domain, *, expected_owner, expected_epoch, successor):
        """Explicit host-reviewed compare-and-swap; no authority from a model."""
        successor = hex_value(successor)
        if successor == expected_owner:
            raise ValueError("Handoff requires a different owner")
        with self._authority_transaction() as c:
            self._current(c, domain, expected_owner, expected_epoch)
            if expected_epoch == MAX_EPOCH:
                raise ValueError("Fencing epoch exhausted")
            epoch = expected_epoch + 1
            c.execute("UPDATE ownership SET owner=?,epoch=? WHERE domain=?",
                      (successor, epoch, domain))
        return epoch

    def authorize_remote(self, domain, *, owner_key, epoch, client_cert):
        """Trusted local operator only: grant a pinned writer for this exact epoch."""
        owner, client_cert = subject_id(owner_key), hex_value(client_cert)
        with self._authority_transaction() as c:
            self._current(c, domain, owner, epoch)
            if c.execute("SELECT 1 FROM remote_commit_grants WHERE domain=? AND owner=? AND epoch=? AND client_cert=?",
                         (domain, owner, epoch, client_cert)).fetchone():
                raise ValueError("Remote commitment grant already exists; revoked grants cannot reopen")
            c.execute("INSERT INTO remote_commit_grants VALUES (?,?,?,?,0)",
                      (domain, owner, epoch, client_cert))

    def revoke_remote(self, domain, *, owner_key, epoch, client_cert):
        """Trusted local operator only: permanently close the exact remote grant."""
        owner, client_cert = subject_id(owner_key), hex_value(client_cert)
        with self._authority_transaction() as c:
            self._current(c, domain, owner, epoch)
            if c.execute("UPDATE remote_commit_grants SET revoked=1 WHERE domain=? AND owner=? AND epoch=? AND client_cert=?",
                         (domain, owner, epoch, client_cert)).rowcount != 1:
                raise ValueError("Unknown remote commitment grant")

    @staticmethod
    def _require_remote_grant(c, domain, owner, epoch, client_cert):
        grant = c.execute("SELECT revoked FROM remote_commit_grants WHERE domain=? AND owner=? AND epoch=? AND client_cert=?",
                          (domain, owner, epoch, hex_value(client_cert))).fetchone()
        if grant is None or grant["revoked"]:
            raise ValueError("Remote commitment grant missing or revoked")

    def commit(self, domain, *, owner, epoch, action_id, payload_digest):
        """Trusted local commitment; not proof of an external action or outcome."""
        return self._commit(domain, owner=owner, epoch=epoch, action_id=action_id,
                            payload_digest=payload_digest, client_cert=None)

    def _commit(self, domain, *, owner, epoch, action_id, payload_digest, client_cert):
        with self._authority_transaction() as c:
            return self._record_commit(c, domain, owner=owner, epoch=epoch,
                                       action_id=action_id, payload_digest=payload_digest,
                                       client_cert=client_cert)

    def _record_commit(self, c, domain, *, owner, epoch, action_id, payload_digest, client_cert):
        action_id, payload_digest = hex_value(action_id), hex_value(payload_digest)
        self._current(c, domain, owner, epoch)
        if client_cert is not None:
            # Same transaction as fencing, deduplication and insertion.
            # Missing legacy grant schema also fails closed (no migration here).
            self._require_remote_grant(c, domain, owner, epoch, client_cert)
        row = c.execute("SELECT * FROM commitments WHERE domain=? AND action_id=?",
                        (domain, action_id)).fetchone()
        if row is not None:
            if row["payload_digest"] != payload_digest:
                raise ValueError("Conflicting action identity")
            return "already_committed"
        c.execute("INSERT INTO commitments VALUES (?,?,?,?,?)",
                  (domain, action_id, owner, epoch, payload_digest))
        return "committed"


# A separate operation on the same authoritative coordinator, not a Passport
# event or a second ownership ledger. Only exact, host-reviewed commitments.
_COMMIT_SCHEMA = "cogcontinuum/federation/fenced-commit/1"
_COMMIT_DOMAIN = b"cogcontinuum/federation/fenced-commit/1\0"
_COMMIT_LIMIT = 4096
_COMMIT_FIELDS = {"schema", "domain", "owner", "epoch", "action_id",
                  "payload_digest", "host", "port", "server_cert", "client_cert"}
_COMMIT_ACK = b"CC-COMMIT/1\0"


def _commit_payload(p):
    if type(p) is not dict or set(p) != _COMMIT_FIELDS or p["schema"] != _COMMIT_SCHEMA:
        raise ValueError("Invalid commitment request")
    _project(p["domain"])
    _host(p["host"])
    if type(p["port"]) is not int or not 1 <= p["port"] <= 65535:
        raise ValueError("Invalid commitment endpoint")
    if type(p["epoch"]) is not int or not 1 <= p["epoch"] <= MAX_EPOCH:
        raise ValueError("Invalid fencing epoch")
    for field in ("owner", "action_id", "payload_digest", "server_cert", "client_cert"):
        hex_value(p[field])
    return p


def make_commit_request(key, *, domain, epoch, action_id, payload_digest,
                        host, port, server_cert, client_cert):
    """Prepare signed digest-only bytes for independent review at both hosts."""
    p = _commit_payload(dict(schema=_COMMIT_SCHEMA, domain=domain,
                            owner=subject_id(public_hex(key)), epoch=epoch,
                            action_id=action_id, payload_digest=payload_digest,
                            host=host, port=port, server_cert=server_cert,
                            client_cert=client_cert))
    return canonical({"payload": p, "signature": key.sign(_COMMIT_DOMAIN + canonical(p)).hex()})


def _verify_commit_request(raw, owner_key):
    if type(raw) is not bytes or not 0 < len(raw) <= _COMMIT_LIMIT:
        raise ValueError("Invalid commitment request length")
    envelope = decode(raw)
    if type(envelope) is not dict or set(envelope) != {"payload", "signature"}:
        raise ValueError("Invalid signed commitment request")
    p = _commit_payload(envelope["payload"])
    if subject_id(owner_key) != p["owner"]:
        raise ValueError("Pinned commitment owner mismatch")
    try:
        public_key(owner_key).verify(bytes.fromhex(hex_value(envelope["signature"], 128)),
                                    _COMMIT_DOMAIN + canonical(p))
    except InvalidSignature as exc:
        raise ValueError("Invalid commitment signature") from exc
    return p


def prepare_remote_commit(raw, *, owner_key, coordinator=None):
    """Private review digest, not consent. Server review binds the local authority file."""
    _verify_commit_request(raw, owner_key)
    if coordinator is not None and not isinstance(coordinator, CommitmentCoordinator):
        raise ValueError("Authoritative commitment coordinator required")
    review = {"schema": _COMMIT_SCHEMA,
              "role": "authority" if coordinator is not None else "writer",
              "request_sha256": hashlib.sha256(raw).hexdigest(),
              "owner_key": owner_key,
              "authority_file": coordinator.path if coordinator is not None else None}
    if coordinator is not None and coordinator._expected_checkpoint is not None:
        review["expected_checkpoint"] = coordinator._expected_checkpoint
    if coordinator is not None and coordinator._anchor is not None:
        identity = getattr(coordinator._anchor, "review_identity", None)
        if not callable(identity):
            raise ValueError("Reviewable authority anchor identity required")
        review["anchor"] = identity()
    return digest(review)


def _recover_anchored_commit(coordinator, raw, *, owner_key, admission_approval,
                             claim, approved_digest=None):
    """Recover only the exact missing insertion of a retained claimed job.

    Offline review rehearses and rolls back the same row mutation. Execution
    recomputes the plan under the sole authority write lock and requires the
    independent anchor to ALREADY contain the exact successor. Never advance
    or rewind the anchor, retry network admission, or perform an external
    effect. Trusted stopped-writer deployment and private claim retention
    remain prerequisites; this is not general two-store crash recovery.
    """
    if coordinator._anchor is None or coordinator._expected_checkpoint is not None:
        raise ValueError("Online anchored authority required for recovery")
    p = _verify_commit_request(raw, owner_key)
    if not hmac.compare_digest(hex_value(admission_approval), prepare_remote_commit(
            raw, owner_key=owner_key, coordinator=coordinator)):
        raise ValueError("Original anchored admission approval required")
    claim = hex_value(claim)
    with _transaction(_existing_authority_path(coordinator.path), create=False) as c:
        previous = _authority_state_digest(c)
        c.execute("SAVEPOINT recovery_candidate")
        status = coordinator._record_commit(
            c, p["domain"], owner=p["owner"], epoch=p["epoch"],
            action_id=p["action_id"], payload_digest=p["payload_digest"],
            client_cert=p["client_cert"])
        if status != "committed":
            raise ValueError("Missing exact commitment required for anchor recovery")
        successor = _authority_state_digest(c)
        if hmac.compare_digest(previous, successor):
            raise ValueError("Recovery must change authority state")
        plan = {"claim": claim, "admission": admission_approval,
                "previous": previous, "successor": successor}
        approval = digest(["cogcontinuum/anchor-commit-recovery/1", plan])
        if approved_digest is None:
            c.execute("ROLLBACK TO recovery_candidate")
            c.execute("RELEASE recovery_candidate")
            return {"status": "review_only", "approval": approval, "plan": plan}
        if not hmac.compare_digest(hex_value(approved_digest), approval):
            raise ValueError("Independent anchor recovery approval required")
        if not hmac.compare_digest(successor, hex_value(coordinator._anchor.read())):
            raise ValueError("Anchor does not contain the exact reviewed successor")
        c.execute("RELEASE recovery_candidate")
        return {"status": "recovered", "approval": approval}


def submit_remote_commit(raw, *, owner_key, context, approved_digest, timeout=30):
    """Submit once; a missing ACK is unknown, never permission to commit locally."""
    p = _verify_commit_request(raw, owner_key)
    if hex_value(approved_digest) != prepare_remote_commit(raw, owner_key=owner_key):
        raise ValueError("Unapproved remote commitment")
    _context(context, client=True)
    deadline = _deadline(timeout)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(_remaining(deadline))
        connection.connect((p["host"], p["port"]))
        connection.settimeout(_remaining(deadline))
        with context.wrap_socket(connection, server_hostname=p["host"]) as tls:
            _pin(tls, p["server_cert"])
            _write(tls, struct.pack("!I", len(raw)) + raw, deadline)
            expected = _COMMIT_ACK + hashlib.sha256(raw).digest()
            reply = _read(tls, len(expected) + 1, deadline)
            if not hmac.compare_digest(reply[:-1], expected) or reply[-1:] not in (b"C", b"D"):
                raise ValueError("Invalid commitment acknowledgement")
    return "committed" if reply[-1:] == b"C" else "already_committed"


def admit_remote_commit(listener, coordinator, raw, *, owner_key, context,
                        approved_digest, timeout=30):
    """Serve one exact approved request on the sole authority; no remote handoff."""
    if not isinstance(coordinator, CommitmentCoordinator):
        raise ValueError("Authoritative commitment coordinator required")
    p = _verify_commit_request(raw, owner_key)
    if hex_value(approved_digest) != prepare_remote_commit(
            raw, owner_key=owner_key, coordinator=coordinator):
        raise ValueError("Unapproved authoritative commitment")
    _context(context, client=False)
    if (not isinstance(listener, socket.socket) or listener.family != socket.AF_INET
            or listener.getsockname() != (p["host"], p["port"])):
        raise ValueError("Listener differs from approved commitment endpoint")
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
            _pin(tls, p["client_cert"])
            size = struct.unpack("!I", _read(tls, 4, deadline))[0]
            if size != len(raw) or not hmac.compare_digest(_read(tls, size, deadline), raw):
                raise ValueError("Commitment differs from exact approved request")
            _remaining(deadline)
            # The same transaction as local commits checks the live owner and
            # epoch, including after a handoff while the connection was open.
            status = coordinator._commit(p["domain"], owner=p["owner"], epoch=p["epoch"],
                                         action_id=p["action_id"], payload_digest=p["payload_digest"],
                                         client_cert=p["client_cert"])
            _write(tls, _COMMIT_ACK + hashlib.sha256(raw).digest()
                   + (b"C" if status == "committed" else b"D"), deadline)
    return status


def _existing_authority_path(path):
    path = Path(path).absolute()
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Existing canonical authority database required")
    if os.name == "posix":
        _check_private_file(path)
        for suffix in ("-journal", "-wal", "-shm"):
            _check_private_file(str(path) + suffix, optional=True)
    return path


_AUTHORITY_CHECKPOINT_SCHEMA = "cogcontinuum/federation/authority-checkpoint/1"


def authority_checkpoint(path):
    """Digest the logical authority state in one existing, read-only snapshot.

    The returned digest is sensitive operator metadata, not a signature or
    a freshness proof. Retain it independently of the database while the
    sole authority is stopped. Never derive the expected digest from a
    candidate recovery file.
    """
    path = _existing_authority_path(path)
    c = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                        timeout=5, isolation_level=None)
    try:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        return _authority_state_digest(c)
    finally:
        c.close()


def _authority_state_digest(c):
    """Hash the same logical state inside an already-held transaction."""
    state = hashlib.sha256()
    state.update(canonical([_AUTHORITY_CHECKPOINT_SCHEMA]) + b"\n")
    # Fixed table/column order, with explicit section boundaries.
    # Stream rows so checkpoint memory does not grow with the ledger.
    for name, query in (
        ("schema", "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"),
        ("ownership", "SELECT domain,owner,epoch FROM ownership ORDER BY domain"),
        ("commitments", "SELECT domain,action_id,owner,epoch,payload_digest "
         "FROM commitments ORDER BY domain,action_id"),
        ("remote_commit_grants", "SELECT domain,owner,epoch,client_cert,revoked "
         "FROM remote_commit_grants ORDER BY domain,owner,epoch,client_cert"),
    ):
        state.update(canonical(["section", name]) + b"\n")
        for row in c.execute(query):
            state.update(canonical(["row", *row]) + b"\n")
    return state.hexdigest()


def verify_authority_checkpoint(path, *, expected_digest):
    """Fail closed on any difference from an independently retained checkpoint.

    This is an offline recovery gate, not an ongoing authority lease.
    """
    expected_digest = hex_value(expected_digest)
    if not hmac.compare_digest(authority_checkpoint(path), expected_digest):
        raise ValueError("Authority recovery checkpoint mismatch")


def observe_remote_commit(path, raw, *, owner_key, anchor=None):
    """Read the sole authority's exact action record; never initialize or retry.

    The result is a local snapshot, not a signed receipt, authorization,
    proof of an external effect, or guarantee about a later transaction.
    With an independently approved anchor, check the same read snapshot
    against the online digest without advancing the anchor.
    """
    p = _verify_commit_request(raw, owner_key)
    path = _existing_authority_path(path)
    c = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                        timeout=5, isolation_level=None)
    try:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        if anchor is not None and not hmac.compare_digest(
                _authority_state_digest(c), hex_value(anchor.read())):
            raise ValueError("Authority anchor mismatch; stop for recovery")
        current = c.execute("SELECT owner,epoch FROM ownership WHERE domain=?",
                            (p["domain"],)).fetchone()
        if current is None:
            raise ValueError("Unknown commitment domain")
        record = c.execute("SELECT payload_digest FROM commitments WHERE domain=? AND action_id=?",
                           (p["domain"], p["action_id"])).fetchone()
        status = ("not_observed" if record is None else
                  "recorded" if record[0] == p["payload_digest"] else "conflict")
        return {"status": status, "current_owner": current == (p["owner"], p["epoch"])}
    finally:
        c.close()


# A historical record attestation, deliberately distinct from a transport ACK.
_RECEIPT_SCHEMA = "cogcontinuum/federation/commit-record-receipt/1"
_RECEIPT_DOMAIN = b"cogcontinuum/federation/commit-record-receipt/1\0"


def _receipt_payload(raw, authority_key):
    return {"schema": _RECEIPT_SCHEMA, "authority_key": hex_value(authority_key),
            "request_sha256": hashlib.sha256(raw).hexdigest(), "status": "recorded"}


def prepare_commit_receipt(path, raw, *, owner_key, authority_key):
    """Review a disclosure from the sole authority; not permission to export."""
    path = _existing_authority_path(path)
    if observe_remote_commit(path, raw, owner_key=owner_key)["status"] != "recorded":
        raise ValueError("Exact commitment not observed")
    return digest([_RECEIPT_SCHEMA, str(path), owner_key,
                   _receipt_payload(raw, authority_key)])


def issue_commit_receipt(path, raw, *, owner_key, authority_key, key, approved_digest):
    """Trusted authority operator only. Sign a reviewed historical observation."""
    if public_hex(key) != authority_key:
        raise ValueError("Receipt signing key mismatch")
    expected = prepare_commit_receipt(path, raw, owner_key=owner_key,
                                      authority_key=authority_key)
    if not hmac.compare_digest(hex_value(approved_digest), expected):
        raise ValueError("Unapproved commitment receipt")
    payload = _receipt_payload(raw, authority_key)
    return canonical({"payload": payload,
                      "signature": key.sign(_RECEIPT_DOMAIN + canonical(payload)).hex()})


def verify_commit_receipt(receipt, raw, *, owner_key, authority_key):
    """Verify against an independently provisioned authority key, never the envelope alone."""
    _verify_commit_request(raw, owner_key)
    if type(receipt) is not bytes or not 0 < len(receipt) <= _COMMIT_LIMIT:
        raise ValueError("Invalid commitment receipt length")
    envelope = decode(receipt)
    payload = _receipt_payload(raw, authority_key)
    if (type(envelope) is not dict or set(envelope) != {"payload", "signature"}
            or envelope["payload"] != payload):
        raise ValueError("Receipt differs from exact request or pinned authority")
    try:
        public_key(authority_key).verify(bytes.fromhex(hex_value(envelope["signature"], 128)),
                                         _RECEIPT_DOMAIN + canonical(payload))
    except InvalidSignature as exc:
        raise ValueError("Invalid commitment receipt signature") from exc
    return payload


def execute_fenced_inspection(coordinator, store, proposal, raw, *, owner_key,
                              authorized_domain, approved_request_sha256,
                              reviewed_digest, authorized_project_id,
                              current_source_revision):
    """Trusted authority host only: execute the existing bounded Core inspection.

    A recorded remote commitment is a prerequisite, not a live grant. Hold
    the sole authority write lock through Core's own claim/observation
    transaction, preventing handoff or revocation between check and effect.
    The independently reviewed request must commit to this exact proposal.
    There is no arbitrary callback, remote dispatch, or automatic retry.
    """
    from memory_server.action_governor import execute_local_inspection

    if not isinstance(coordinator, CommitmentCoordinator):
        raise ValueError("Authoritative commitment coordinator required")
    if coordinator._anchor is not None:
        raise ValueError("Anchored authority requires separately fenced downstream execution")
    p = _verify_commit_request(raw, owner_key)
    reviewed_digest = hex_value(reviewed_digest)
    if (p["domain"] != _project(authorized_domain)
            or p["action_id"] != reviewed_digest
            or p["payload_digest"] != reviewed_digest
            or not hmac.compare_digest(hex_value(approved_request_sha256),
                                       hashlib.sha256(raw).hexdigest())):
        raise ValueError("Commitment differs from reviewed inspection")
    path = _existing_authority_path(coordinator.path)
    _core_path(store, path)
    with coordinator._authority_transaction() as c:
        coordinator._current(c, p["domain"], p["owner"], p["epoch"])
        coordinator._require_remote_grant(c, p["domain"], p["owner"],
                                          p["epoch"], p["client_cert"])
        record = c.execute(
            "SELECT owner,epoch,payload_digest FROM commitments WHERE domain=? AND action_id=?",
            (p["domain"], p["action_id"])).fetchone()
        if record is None or tuple(record) != (p["owner"], p["epoch"], reviewed_digest):
            raise ValueError("Exact current-owner commitment required")
        # The authority transaction is a serialization guard, not a second
        # effect ledger. Core rechecks the full current proposal and consumes
        # it once in its own durable transaction, with its original receipt.
        return execute_local_inspection(
            store, proposal, reviewed_digest=reviewed_digest,
            authorized_project_id=authorized_project_id,
            authorized_scope=("inspect", "responsibility"),
            current_source_revision=current_source_revision,
            owner_id=p["owner"])
