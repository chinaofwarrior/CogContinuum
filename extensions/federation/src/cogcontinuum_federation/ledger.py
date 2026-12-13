"""Local trusted-host membership, causal inbox and outbox.

One immutable directional grant per channel; revoke permanently, create a
fresh explicitly reviewed channel to reauthorize. No automatic transport.
The core Passport validator and importer remain authoritative.
"""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import re
import sqlite3
import stat

from .identity import hex_value, public_hex, subject_id
from .protocol import (digest, inspect, make_payload, seal, snapshot_bundle, verify,
                       revocation_payload, seal_revocation, inspect_revocation, verify_revocation)


def _project(value):
    if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value) is None:
        raise ValueError("Invalid local project identity")
    return value


def _direction(value):
    if value not in ("send", "receive"):
        raise ValueError("Invalid grant direction")
    return value


def _validate_bundle(bundle):
    # The independently installed local core owns all v1-v5 schema semantics.
    from memory_server.cognitive_continuity import validate_passport
    bundle = snapshot_bundle(bundle)
    validate_passport(bundle)
    return bundle


def _core_path(store, ledger_path):
    """Bind a grant to the actual main file of the trusted core connection.

    This is a local file-location boundary, not rollback-resistant identity.
    Moving, replacing or restoring databases requires owner reconciliation.
    """
    conn = store.db.conn
    if conn.in_transaction:
        raise ValueError("Core operation requires its own transaction")
    main = next((row[2] for row in conn.execute("PRAGMA database_list")
                 if row[1] == "main"), None)
    if not main:
        raise ValueError("Federation requires a file-backed core database")
    path = Path(main).resolve(strict=True)
    if path.samefile(ledger_path):
        raise ValueError("Federation ledger must be separate from core database")
    return str(path)


def _check_private_file(path, *, optional=False):
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        if optional:
            return
        raise
    if not stat.S_ISREG(mode) or stat.S_IMODE(mode) & 0o077:
        raise ValueError("Private regular ledger file required; review ownership and restrict permissions")


def _private_database_file(path, *, create=True):
    """Create POSIX ledger files privately, never widen or silently fix existing modes.

    Trusted private parent directories remain a prerequisite: this is not
    protection against a local attacker who can replace the database path.
    Windows storage ACLs must be provisioned by the host.
    """
    if os.name != "posix":
        return
    # Inspect persisted SQLite sidecars before SQLite can recover or modify
    # them. Never unlink, chmod or follow an unsafe sidecar.
    for suffix in ("-journal", "-wal", "-shm"):
        _check_private_file(str(path) + suffix, optional=True)
    if create:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    _check_private_file(path)


@contextmanager
def _transaction(path, *, create=True):
    _private_database_file(path, create=create)
    # Operational authority transactions must not create a replacement file
    # even if the selected database disappears after the private-file check.
    target = path if create else Path(path).absolute().as_uri() + "?mode=rw"
    conn = sqlite3.connect(target, uri=not create, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


@contextmanager
def _local_snapshot(path, local_public_key):
    subject = subject_id(local_public_key)
    path = Path(path).absolute()
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Existing regular ledger required")
    if os.name == "posix":
        _check_private_file(path)
        for suffix in ("-journal", "-wal", "-shm"):
            _check_private_file(str(path) + suffix, optional=True)
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                           timeout=5, isolation_level=None)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        if conn.execute("SELECT subject FROM node WHERE id=1").fetchone() != (subject,):
            raise ValueError("Federation ledger identity mismatch")
        yield conn
    finally:
        conn.close()


class FederationLedger:
    """Use a private, durable SQLite file distinct from all core stores.

    Methods are for an authorized local host, not untrusted clients or models.
    This database contains disclosed Passport bodies; never publish it.
    """
    def __init__(self, path, local_public_key, *, create=True):
        self.path = str(Path(path).resolve(strict=not create))
        self.subject = subject_id(local_public_key)
        self._local_public_key = local_public_key
        with _transaction(self.path, create=create) as c:
            if not create:
                self._require_local_subject(c)
            c.execute("CREATE TABLE IF NOT EXISTS node (id INTEGER PRIMARY KEY CHECK(id=1), subject TEXT NOT NULL)")
            c.execute("INSERT OR IGNORE INTO node VALUES (1,?)", (self.subject,))
            if c.execute("SELECT subject FROM node WHERE id=1").fetchone()[0] != self.subject:
                raise ValueError("Federation ledger identity mismatch")
            c.execute("""CREATE TABLE IF NOT EXISTS grants (
                channel TEXT PRIMARY KEY, peer_key TEXT NOT NULL, peer TEXT NOT NULL,
                project TEXT NOT NULL, core_path TEXT NOT NULL, direction TEXT NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)))""")
            if "core_path" not in {row[1] for row in c.execute("PRAGMA table_info(grants)")}:
                # Prior reference ledgers did not bind grants to a database.
                # Never infer new authority from a legacy project UUID.
                raise ValueError("Legacy unbound federation ledger; preserve it and provision fresh channels")
            c.execute("""CREATE TABLE IF NOT EXISTS events (
                channel TEXT NOT NULL REFERENCES grants(channel),
                sequence INTEGER NOT NULL, event_id TEXT NOT NULL UNIQUE,
                wire BLOB NOT NULL, approval TEXT NOT NULL,
                applied INTEGER NOT NULL DEFAULT 0 CHECK(applied IN (0,1)),
                PRIMARY KEY(channel,sequence))""")
            columns = {row[1] for row in c.execute("PRAGMA table_info(events)")}
            if "apply_attempts" not in columns:
                # Legacy pending rows may already have committed to Core.
                c.execute("ALTER TABLE events ADD COLUMN apply_attempts INTEGER NOT NULL DEFAULT 1 CHECK(apply_attempts>=0)")
            if "decline_record" not in columns:
                c.execute("ALTER TABLE events ADD COLUMN decline_record TEXT")
            c.execute("""CREATE TABLE IF NOT EXISTS transport_acks (
                event_id TEXT NOT NULL REFERENCES events(event_id),
                offer_digest TEXT NOT NULL,
                PRIMARY KEY(event_id,offer_digest))""")

            c.execute("""CREATE TABLE IF NOT EXISTS revocation_transport_acks (
                channel TEXT NOT NULL REFERENCES grants(channel),
                offer_digest TEXT NOT NULL, wire_digest TEXT NOT NULL,
                PRIMARY KEY(channel,offer_digest))""")

            # A durable intent is scoped to one exact reviewed offer. It is
            # not proof of network activity and never grants retry authority.
            c.execute("""CREATE TABLE IF NOT EXISTS transport_intents (
                channel TEXT NOT NULL REFERENCES grants(channel),
                offer_digest TEXT NOT NULL, event_id TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('passport','closure')),
                PRIMARY KEY(channel,offer_digest))""")

            c.execute("""CREATE TABLE IF NOT EXISTS transport_recovery (
                channel TEXT NOT NULL, offer_digest TEXT NOT NULL,
                max_attempts INTEGER NOT NULL CHECK(max_attempts BETWEEN 1 AND 5),
                admitted INTEGER NOT NULL DEFAULT 0 CHECK(admitted BETWEEN 0 AND max_attempts),
                stopped INTEGER NOT NULL DEFAULT 0 CHECK(stopped IN (0,1)),
                PRIMARY KEY(channel,offer_digest),
                FOREIGN KEY(channel,offer_digest) REFERENCES transport_intents(channel,offer_digest))""")

            c.execute("""CREATE TABLE IF NOT EXISTS remote_revocations (
                channel TEXT PRIMARY KEY REFERENCES grants(channel),
                wire BLOB NOT NULL, approval TEXT NOT NULL)""")

    def _require_local_subject(self, c):
        row = c.execute("SELECT subject FROM node WHERE id=1").fetchone()
        if row is None or row[0] != self.subject:
            raise ValueError("Federation ledger identity mismatch")

    @contextmanager
    def _existing_transaction(self):
        """Never provision a replacement ledger or operate on a different subject."""
        with _transaction(self.path, create=False) as c:
            self._require_local_subject(c)
            yield c

    @staticmethod
    def local_status(path, local_public_key):
        """Local owner-only operational counts, not authorization or delivery proof.

        Open an existing ledger in read-only SQLite mode; do not initialize or
        migrate it. Return no identities, paths, event bodies or approval data.
        A trusted private directory and host storage ACLs remain prerequisites.
        """
        with _local_snapshot(path, local_public_key) as conn:
            result = {}
            # Read-only inspection of pre-receipt ledgers remains supported.
            has_acks = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='transport_acks'"
            ).fetchone() is not None
            has_revocations = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_revocations'"
            ).fetchone() is not None
            has_closure_acks = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='revocation_transport_acks'"
            ).fetchone() is not None
            has_intents = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='transport_intents'"
            ).fetchone() is not None
            for scope, revoked in (("active", 0), ("revoked", 1)):
                send, receive = (conn.execute(
                    "SELECT COUNT(*) FROM grants WHERE revoked=? AND direction=?",
                    (revoked, direction)).fetchone()[0] for direction in ("send", "receive"))
                published = conn.execute(
                    "SELECT COUNT(*) FROM events e JOIN grants g ON e.channel=g.channel "
                    "WHERE g.revoked=? AND g.direction='send'", (revoked,)).fetchone()[0]
                ack_recorded = conn.execute(
                    "SELECT COUNT(DISTINCT a.event_id) FROM transport_acks a "
                    "JOIN events e ON e.event_id=a.event_id JOIN grants g ON e.channel=g.channel "
                    "WHERE g.revoked=? AND g.direction='send'", (revoked,)).fetchone()[0] if has_acks else 0
                peer_closure_recorded = conn.execute(
                    "SELECT COUNT(*) FROM remote_revocations r JOIN grants g ON r.channel=g.channel "
                    "WHERE g.revoked=?", (revoked,)).fetchone()[0] if has_revocations else 0
                closure_ack_recorded = conn.execute(
                    "SELECT COUNT(DISTINCT a.channel) FROM revocation_transport_acks a "
                    "JOIN grants g ON a.channel=g.channel WHERE g.revoked=?", (revoked,)
                ).fetchone()[0] if has_closure_acks else 0
                started = unconfirmed = 0
                if has_intents:
                    started = conn.execute(
                        "SELECT COUNT(*) FROM transport_intents i JOIN grants g ON i.channel=g.channel "
                        "WHERE g.revoked=?", (revoked,)).fetchone()[0]
                    # A missing receipt means unknown, not failed. Match the
                    # exact offer, never an ACK for a different endpoint.
                    passport_ack = ("NOT EXISTS (SELECT 1 FROM transport_acks a "
                                    "WHERE a.event_id=i.event_id AND a.offer_digest=i.offer_digest)"
                                    if has_acks else "1")
                    closure_ack = ("NOT EXISTS (SELECT 1 FROM revocation_transport_acks a "
                                   "WHERE a.channel=i.channel AND a.offer_digest=i.offer_digest)"
                                   if has_closure_acks else "1")
                    unconfirmed = conn.execute(
                        "SELECT COUNT(*) FROM transport_intents i JOIN grants g ON i.channel=g.channel "
                        "WHERE g.revoked=? AND ((i.kind='passport' AND " + passport_ack +
                        ") OR (i.kind='closure' AND " + closure_ack + "))",
                        (revoked,)).fetchone()[0]
                counts = dict.fromkeys(("pending", "reconcile_required", "applied", "declined"), 0)
                for state, count in conn.execute("""
                    SELECT CASE WHEN e.applied=1 THEN 'applied'
                                WHEN e.decline_record IS NOT NULL THEN 'declined'
                                WHEN e.apply_attempts>0 THEN 'reconcile_required'
                                ELSE 'pending' END, COUNT(*)
                    FROM events e JOIN grants g ON e.channel=g.channel
                    WHERE g.revoked=? AND g.direction='receive' GROUP BY 1
                    """, (revoked,)):
                    counts[state] = count
                result[scope] = {"send_grants": send, "receive_grants": receive,
                                 "outbox_published": published, "outbox_ack_recorded": ack_recorded,
                                 "peer_closure_recorded": peer_closure_recorded,
                                 "closure_ack_recorded": closure_ack_recorded,
                                 "transport_offers_started": started,
                                 "transport_offers_unconfirmed": unconfirmed, "inbox": counts}
            return {"status": "local_ledger_snapshot", **result}
    @staticmethod
    def local_offer_status(path, local_public_key, offer):
        """Inspect one supplied exact offer without creating authority or sending bytes."""
        from .transport import CLOSURE_SCHEMA, _offer, prepare_send
        offer = _offer(offer)
        subject = subject_id(local_public_key)
        if subject_id(offer["origin_key"]) != subject:
            raise ValueError("Offer origin differs from local identity")
        channel, event_id = offer["channel"], offer["event_id"]
        offer_digest = prepare_send(offer)
        closure = offer["schema"] == CLOSURE_SCHEMA
        kind = "closure" if closure else "passport"
        with _local_snapshot(path, local_public_key) as conn:
            grant = conn.execute(
                "SELECT peer,direction,revoked FROM grants WHERE channel=?", (channel,)
            ).fetchone()
            if grant is None or grant[0] != offer["recipient"]:
                raise ValueError("Unknown local offer scope")
            peer, direction, revoked = grant
            if closure:
                if event_id != digest(revocation_payload(subject, peer, channel, direction)):
                    raise ValueError("Closure offer scope mismatch")
            elif direction != "send" or not conn.execute(
                    "SELECT 1 FROM events WHERE channel=? AND event_id=?",
                    (channel, event_id)).fetchone():
                raise ValueError("Unknown outbound event")

            def has_table(name):
                return conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
                ).fetchone() is not None

            intent = (conn.execute(
                "SELECT event_id,kind FROM transport_intents WHERE channel=? AND offer_digest=?",
                (channel, offer_digest)).fetchone() if has_table("transport_intents") else None)
            if intent is not None and intent != (event_id, kind):
                raise ValueError("Transport intent scope mismatch")
            if closure:
                ack = (conn.execute(
                    "SELECT wire_digest FROM revocation_transport_acks WHERE channel=? AND offer_digest=?",
                    (channel, offer_digest)).fetchone()
                    if has_table("revocation_transport_acks") else None)
                if ack is not None and ack != (offer["wire_sha256"],):
                    raise ValueError("Closure acknowledgement record mismatch")
            else:
                ack = (conn.execute(
                    "SELECT 1 FROM transport_acks WHERE event_id=? AND offer_digest=?",
                    (event_id, offer_digest)).fetchone() if has_table("transport_acks") else None)
            return {
                "status": "local_offer_snapshot",
                "kind": kind,
                "grant": "revoked" if revoked else "active",
                "intent_recorded": intent is not None,
                "ack_recorded": ack is not None,
                "observation": ("ack_recorded" if ack is not None else
                                "unconfirmed" if intent is not None else "not_recorded"),
            }

    def authorize(self, store, *, channel, peer_key, project, direction):
        """Trusted operator explicitly pins a peer, core file and local project."""
        from memory_server.cognitive_continuity import _require_project
        channel = hex_value(channel)
        peer = subject_id(peer_key)
        project = _project(project)
        direction = _direction(direction)
        if peer == self.subject:
            raise ValueError("Self membership is not supported")
        with self._existing_transaction() as c:
            if c.execute("SELECT 1 FROM grants WHERE channel=?", (channel,)).fetchone():
                raise ValueError("Channel already provisioned; never reuse or reopen")
            core_path = _core_path(store, self.path)
            _require_project(store.db.conn, project)
            c.execute("INSERT INTO grants(channel,peer_key,peer,project,core_path,direction) VALUES (?,?,?,?,?,?)",
                      (channel, peer_key, peer, project, core_path, direction))

    def _require_store(self, store, grant):
        from memory_server.cognitive_continuity import _require_project
        if _core_path(store, self.path) != grant["core_path"]:
            raise ValueError("Store is not the bound core database")
        _require_project(store.db.conn, grant["project"])

    def revoke(self, channel):
        """Local revocation is durable; cannot recall already released bytes."""
        channel = hex_value(channel)
        with self._existing_transaction() as c:
            if c.execute("UPDATE grants SET revoked=1 WHERE channel=?", (channel,)).rowcount != 1:
                raise ValueError("Unknown channel")

    @staticmethod
    def _known_grant(c, channel):
        g = c.execute("SELECT * FROM grants WHERE channel=?", (hex_value(channel),)).fetchone()
        if g is None:
            raise ValueError("Unknown channel")
        return g

    def _revocation_export(self, c, channel):
        g = self._known_grant(c, channel)
        if not g["revoked"]:
            raise ValueError("Revoke locally before exporting a notice")
        p = revocation_payload(self.subject, g["peer"], g["channel"], g["direction"])
        return p, self._approval("export_revocation", g, digest(p))

    def prepare_revocation_export(self, channel):
        """Review a minimal terminal notice for an already closed channel."""
        with self._existing_transaction() as c:
            p, approval = self._revocation_export(c, channel)
            return {"payload": p, "approval": approval}

    def export_revocation(self, key, channel, *, approved_digest):
        """Sign a reviewed notice; never send automatically or reopen a grant."""
        with self._existing_transaction() as c:
            p, approval = self._revocation_export(c, channel)
            if hex_value(approved_digest) != approval:
                raise ValueError("Unapproved revocation export")
            return seal_revocation(key, p)

    def _check_outbound_revocation(self, c, raw):
        env = verify_revocation(raw, self._local_public_key)
        p, _ = self._revocation_export(c, env["payload"]["channel"])
        if env["payload"] != p:
            raise ValueError("Outbound revocation scope mismatch")
        return p["channel"]

    def validate_outbound_revocation(self, raw):
        """Recheck an existing signed closure against the closed local grant."""
        with self._existing_transaction() as c:
            return self._check_outbound_revocation(c, raw)

    def _record_revocation_transport_ack(self, raw, *, offer_digest):
        """Record a local pinned-TLS observation, not peer acceptance."""
        import hashlib
        offer_digest = hex_value(offer_digest)
        wire_digest = hashlib.sha256(raw).hexdigest()
        with self._existing_transaction() as c:
            channel = self._check_outbound_revocation(c, raw)
            prior = c.execute(
                "SELECT wire_digest FROM revocation_transport_acks WHERE channel=? AND offer_digest=?",
                (channel, offer_digest)).fetchone()
            if prior is not None and prior["wire_digest"] != wire_digest:
                raise ValueError("Revocation acknowledgement record mismatch")
            c.execute("INSERT OR IGNORE INTO revocation_transport_acks VALUES (?,?,?)",
                      (channel, offer_digest, wire_digest))

    def _remote_revocation(self, c, raw):
        p = inspect_revocation(raw)["payload"]
        g = self._known_grant(c, p["channel"])
        env = verify_revocation(raw, g["peer_key"])
        if (p["recipient"] != self.subject or p["origin"] != g["peer"]
                or p["direction"] == g["direction"]):
            raise ValueError("Remote revocation scope mismatch")
        return g, env, self._approval("accept_remote_revocation", g, digest(env))

    def prepare_remote_revocation(self, raw):
        """Authenticate a peer's terminal notice; review local scope separately."""
        with self._existing_transaction() as c:
            g, env, approval = self._remote_revocation(c, raw)
            return {"notice": env, "project": g["project"], "local_database": g["core_path"],
                    "already_revoked": bool(g["revoked"]), "approval": approval}

    def accept_remote_revocation(self, raw, *, approved_digest):
        """Close the matching local grant and journal the notice atomically.

        A duplicate may be checked after closure. No Core or event history is
        altered; the existing active-grant gate rejects subsequent operations.
        """
        with self._existing_transaction() as c:
            g, env, approval = self._remote_revocation(c, raw)
            if hex_value(approved_digest) != approval:
                raise ValueError("Unapproved remote revocation")
            prior = c.execute("SELECT wire,approval FROM remote_revocations WHERE channel=?",
                              (g["channel"],)).fetchone()
            if prior is not None:
                if prior["wire"] != raw or prior["approval"] != approval or not g["revoked"]:
                    raise ValueError("Remote revocation record mismatch")
            else:
                c.execute("UPDATE grants SET revoked=1 WHERE channel=?", (g["channel"],))
                c.execute("INSERT INTO remote_revocations VALUES (?,?,?)",
                          (g["channel"], raw, approval))
            return {"status": "channel_revoked", "channel": g["channel"]}

    @staticmethod
    def _grant(c, channel, direction):
        row = c.execute("SELECT * FROM grants WHERE channel=? AND direction=? AND revoked=0",
                        (hex_value(channel), _direction(direction))).fetchone()
        if row is None:
            raise ValueError("No active scoped grant")
        return row

    @staticmethod
    def _head(c, channel):
        row = c.execute("SELECT sequence,event_id FROM events WHERE channel=? ORDER BY sequence DESC LIMIT 1",
                        (channel,)).fetchone()
        return (1, None) if row is None else (row["sequence"] + 1, row["event_id"])

    @staticmethod
    def _approval(action, grant, event_id):
        return digest(["cogcontinuum/federation/host-approval/1", action,
                       grant["channel"], grant["direction"], grant["peer"],
                       grant["project"], grant["core_path"], event_id])

    def _outbound(self, c, store, channel, selection):
        from memory_server.cognitive_continuity import passport
        g = self._grant(c, channel, "send")
        self._require_store(store, g)
        # Source scope is enforced at export, not merely attached as metadata.
        bundle = passport(store, g["project"], **selection)
        seq, parent = self._head(c, channel)
        p = make_payload(self.subject, g["peer"], channel, seq, parent, bundle)
        event_id = digest(p)
        return g, p, event_id

    def prepare_send(self, store, channel, *, asset_ids, **selection):
        """Review an exact scoped core export, recipient and causal head."""
        with self._existing_transaction() as c:
            g, p, identity = self._outbound(c, store, channel,
                                            {"asset_ids": asset_ids, **selection})
            return {"project": g["project"], "local_database": g["core_path"],
                    "recipient": g["peer"], "payload": p,
                    "event_id": identity, "approval": self._approval("send", g, identity)}

    def publish(self, key, store, channel, *, approved_digest, asset_ids, **selection):
        """Re-export exact selection; sign only the independently approved snapshot."""
        if subject_id(public_hex(key)) != self.subject:
            raise ValueError("Local signing key mismatch")
        with self._existing_transaction() as c:
            g, p, identity = self._outbound(c, store, channel,
                                            {"asset_ids": asset_ids, **selection})
            approval = self._approval("send", g, identity)
            if hex_value(approved_digest) != approval:
                raise ValueError("Stale or unapproved outbound event")
            wire = seal(key, p)
            c.execute("INSERT INTO events(channel,sequence,event_id,wire,approval) VALUES (?,?,?,?,?)",
                      (channel, p["sequence"], identity, wire, approval))
        return wire

    def read_outbound(self, channel, event_id, *, approved_digest):
        """Explicitly recover the exact durable outbox; never resend automatically."""
        event_id = hex_value(event_id)
        with self._existing_transaction() as c:
            g = self._grant(c, channel, "send")
            row = c.execute("SELECT * FROM events WHERE channel=? AND event_id=?",
                            (channel, event_id)).fetchone()
            if row is None or hex_value(approved_digest) != self._approval("send", g, event_id):
                raise ValueError("Unapproved outbound recovery")
            env = verify(row["wire"], self._local_public_key)
            # A caller with direct DB write access is trusted. Never silently
            # return a corrupt or mismatched outbox envelope.
            p = env["payload"]
            if (env["event_id"] != event_id or p["origin"] != self.subject
                    or p["recipient"] != g["peer"] or p["channel"] != channel
                    or p["sequence"] != row["sequence"] or row["approval"] != approved_digest):
                raise ValueError("Outbox integrity mismatch")
            return row["wire"]

    @staticmethod
    def _recovery_ack(c, channel, event_id, offer_digest, closure):
        if closure:
            return c.execute("SELECT 1 FROM revocation_transport_acks WHERE channel=? AND offer_digest=?",
                             (channel, offer_digest)).fetchone() is not None
        return c.execute("SELECT 1 FROM transport_acks WHERE event_id=? AND offer_digest=?",
                         (event_id, offer_digest)).fetchone() is not None

    def create_recovery(self, offer, *, max_attempts, approved_digest):
        """Adopt one previously admitted, unconfirmed exact offer; no network or consent."""
        from .transport import CLOSURE_SCHEMA, _offer, prepare_send, prepare_recovery
        offer = _offer(offer)
        if hex_value(approved_digest) != prepare_recovery(offer, max_attempts):
            raise ValueError("Unapproved recovery plan")
        if subject_id(offer["origin_key"]) != self.subject:
            raise ValueError("Recovery origin mismatch")
        channel, event_id, commitment = offer["channel"], offer["event_id"], prepare_send(offer)
        closure = offer["schema"] == CLOSURE_SCHEMA
        with self._existing_transaction() as c:
            g = c.execute("SELECT peer,direction,revoked FROM grants WHERE channel=?", (channel,)).fetchone()
            if (g is None or g["peer"] != offer["recipient"]
                    or (closure and not g["revoked"])
                    or (not closure and (g["revoked"] or g["direction"] != "send"))):
                raise ValueError("Recovery grant unavailable")
            intent = c.execute("SELECT event_id,kind FROM transport_intents WHERE channel=? AND offer_digest=?",
                               (channel, commitment)).fetchone()
            if intent is None or tuple(intent) != (event_id, "closure" if closure else "passport"):
                raise ValueError("Exact prior intent required")
            if self._recovery_ack(c, channel, event_id, commitment, closure):
                raise ValueError("Exact offer already acknowledged")
            prior = c.execute("SELECT max_attempts FROM transport_recovery WHERE channel=? AND offer_digest=?",
                              (channel, commitment)).fetchone()
            if prior is not None:
                if prior[0] != max_attempts:
                    raise ValueError("Recovery budget cannot be replaced")
            else:
                c.execute("INSERT INTO transport_recovery(channel,offer_digest,max_attempts) VALUES (?,?,?)",
                          (channel, commitment, max_attempts))
        return {"status": "recovery_plan_recorded"}

    def stop_recovery(self, offer):
        """Trusted local stop is permanent for this plan, and grants nothing."""
        from .transport import _offer, prepare_send
        offer = _offer(offer)
        if subject_id(offer["origin_key"]) != self.subject:
            raise ValueError("Recovery origin mismatch")
        with self._existing_transaction() as c:
            changed = c.execute("UPDATE transport_recovery SET stopped=1 WHERE channel=? AND offer_digest=?",
                                (offer["channel"], prepare_send(offer))).rowcount
            if changed != 1:
                raise ValueError("Unknown recovery plan")
        return {"status": "recovery_stopped"}

    @staticmethod
    def local_recovery_status(path, local_public_key, offer):
        """Read only the exact plan counters; no migration or execution authority."""
        from .transport import CLOSURE_SCHEMA, _offer, prepare_send
        offer = _offer(offer)
        if subject_id(offer["origin_key"]) != subject_id(local_public_key):
            raise ValueError("Recovery origin mismatch")
        with _local_snapshot(path, local_public_key) as c:
            channel, commitment = offer["channel"], prepare_send(offer)
            grant = c.execute("SELECT peer,direction,revoked FROM grants WHERE channel=?", (channel,)).fetchone()
            if grant is None or grant[0] != offer["recipient"]:
                raise ValueError("Recovery scope mismatch")
            if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='transport_recovery'").fetchone():
                return {"status": "not_planned"}
            row = c.execute("SELECT max_attempts,admitted,stopped FROM transport_recovery WHERE channel=? AND offer_digest=?",
                            (channel, commitment)).fetchone()
            if row is None:
                return {"status": "not_planned"}
            limit, admitted, stopped = row
            closure = offer["schema"] == CLOSURE_SCHEMA
            eligible = bool(grant[2]) if closure else grant[1] == "send" and not grant[2]
            ack = FederationLedger._recovery_ack(c, channel, offer["event_id"], commitment, closure)
            state = ("stopped" if stopped else "ack_recorded" if ack else
                     "grant_unavailable" if not eligible else "exhausted" if admitted >= limit else "ready")
            return {"status": state, "max_attempts": limit, "admitted": admitted,
                    "remaining_budget": limit - admitted, "stopped": bool(stopped), "ack_recorded": ack}

    def _record_transport_intent(self, channel, event_id, raw, *, offer_digest, closure,
                                 recovery_attempt=None):
        """Durably mark an exact offer before network I/O; no retry authority."""
        event_id, offer_digest = hex_value(event_id), hex_value(offer_digest)
        kind = "closure" if closure else "passport"
        with self._existing_transaction() as c:
            if closure:
                if self._check_outbound_revocation(c, raw) != channel:
                    raise ValueError("Closure intent scope mismatch")
            else:
                self._grant(c, channel, "send")
                row = c.execute("SELECT wire FROM events WHERE channel=? AND event_id=?",
                                (channel, event_id)).fetchone()
                if row is None or row["wire"] != raw:
                    raise ValueError("Transport intent outbox mismatch")
            prior = c.execute(
                "SELECT event_id,kind FROM transport_intents WHERE channel=? AND offer_digest=?",
                (channel, offer_digest)).fetchone()
            if prior is not None and (prior["event_id"], prior["kind"]) != (event_id, kind):
                raise ValueError("Transport intent scope mismatch")
            # A managed offer cannot bypass its finite budget via ordinary send.
            # Consume one ordinal in the same transaction as the final grant gate.
            plan = c.execute("SELECT max_attempts,admitted,stopped FROM transport_recovery "
                             "WHERE channel=? AND offer_digest=?", (channel, offer_digest)).fetchone()
            if plan is None:
                if recovery_attempt is not None:
                    raise ValueError("No approved recovery plan")
            else:
                limit, admitted, stopped = plan
                if (type(recovery_attempt) is not int or recovery_attempt != admitted + 1
                        or stopped or admitted >= limit
                        or self._recovery_ack(c, channel, event_id, offer_digest, closure)):
                    raise ValueError("Recovery admission refused")
                c.execute("UPDATE transport_recovery SET admitted=admitted+1 WHERE channel=? AND offer_digest=?",
                          (channel, offer_digest))
            c.execute("INSERT OR IGNORE INTO transport_intents VALUES (?,?,?,?)",
                      (channel, offer_digest, event_id, kind))

    def _record_transport_ack(self, channel, event_id, raw, *, offer_digest):
        """Trusted transport only: persist an observed exact mTLS ACK, not import.

        Historical observation can be recorded after local revocation: this
        method grants no permission to read or send an event again. It is not
        a remotely verifiable receipt or a public assertion API.
        """
        event_id, offer_digest = hex_value(event_id), hex_value(offer_digest)
        with self._existing_transaction() as c:
            row = c.execute(
                "SELECT e.wire FROM events e JOIN grants g ON e.channel=g.channel "
                "WHERE e.channel=? AND e.event_id=? AND g.direction='send'",
                (channel, event_id)).fetchone()
            if row is None or row["wire"] != raw:
                raise ValueError("Transport acknowledgement outbox mismatch")
            c.execute("INSERT OR IGNORE INTO transport_acks VALUES (?,?)",
                      (event_id, offer_digest))

    def _incoming(self, c, raw):
        # Inspect only to find the local grant; verify with its pinned key.
        preliminary = inspect(raw)
        channel = preliminary["payload"]["channel"]
        g = self._grant(c, channel, "receive")
        env = verify(raw, g["peer_key"])
        p = env["payload"]
        if p["recipient"] != self.subject:
            raise ValueError("Event recipient mismatch")
        _validate_bundle(p["bundle"])
        return g, env

    def prepare_receive(self, raw):
        """Authenticate the origin; return exact local import scope for review."""
        with self._existing_transaction() as c:
            g, env = self._incoming(c, raw)
            return {"project": g["project"], "local_database": g["core_path"], "event": env,
                    "approval": self._approval("receive", g, env["event_id"])}

    def receive(self, raw, *, approved_digest):
        """Journal a reviewed event. Reject gaps and forks; never last-write-wins."""
        with self._existing_transaction() as c:
            g, env = self._incoming(c, raw)
            p, identity = env["payload"], env["event_id"]
            approval = self._approval("receive", g, identity)
            if hex_value(approved_digest) != approval:
                raise ValueError("Unapproved inbound event")
            existing = c.execute("SELECT * FROM events WHERE channel=? AND sequence=?",
                                 (p["channel"], p["sequence"])).fetchone()
            if existing is not None:
                if (existing["event_id"] != identity or existing["wire"] != raw
                        or existing["approval"] != approval):
                    raise ValueError("Conflicting causal event")
                return {"event_id": identity, "status": self._status(existing)}
            seq, parent = self._head(c, p["channel"])
            if (seq, parent) != (p["sequence"], p["previous"]):
                raise ValueError("Missing or mismatched causal parent")
            c.execute("INSERT INTO events(channel,sequence,event_id,wire,approval,apply_attempts) VALUES (?,?,?,?,?,0)",
                      (p["channel"], seq, identity, raw, approval))
            return {"event_id": identity, "status": "pending"}

    @staticmethod
    def _status(row):
        if row["applied"]:
            return "applied"
        return "declined" if row["decline_record"] is not None else "pending"

    def _pending(self, c, channel, event_id):
        g = self._grant(c, channel, "receive")
        row = c.execute("SELECT * FROM events WHERE channel=? AND event_id=?",
                        (channel, hex_value(event_id))).fetchone()
        if row is None:
            raise ValueError("Unknown received event")
        _, env = self._incoming(c, row["wire"])
        p = env["payload"]
        if (p["channel"] != channel or p["sequence"] != row["sequence"]
                or env["event_id"] != event_id
                or row["approval"] != self._approval("receive", g, event_id)):
            raise ValueError("Inbox integrity mismatch")
        if c.execute("SELECT 1 FROM events WHERE channel=? AND sequence<? AND applied=0 AND decline_record IS NULL",
                     (channel, row["sequence"])).fetchone():
            raise ValueError("Earlier event remains unapplied")
        return g, row, p

    def prepare_apply(self, store, channel, event_id):
        with self._existing_transaction() as c:
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            return {"project": g["project"], "local_database": g["core_path"], "bundle": p["bundle"],
                    "event_id": event_id, "already_applied": bool(row["applied"]),
                    "already_declined": self._status(row) == "declined",
                    "approval": self._approval("apply", g, event_id),
                    "preview_approval": self._approval("preview_apply", g, event_id)}

    def preview_apply(self, store, channel, event_id, *, approved_digest):
        """Explicitly rehearse the current destination import without admitting it.

        A preview is local, does not modify the durable inbox state and cannot
        authorize the eventual apply. A conflict remains pending for review.
        """
        from memory_server.cognitive_continuity import preview_passport_import

        with self._existing_transaction() as c:
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            if hex_value(approved_digest) != self._approval("preview_apply", g, event_id):
                raise ValueError("Unapproved import preview")
            if self._status(row) != "pending":
                raise ValueError("Event already " + self._status(row))
            bundle = p["bundle"]
            result = preview_passport_import(store, g["project"], bundle,
                                             expected_digest=bundle["digest"])
            return {"event_id": event_id, **result}

    def _decline_review(self, store, g, row, p):
        from memory_server.cognitive_continuity import (
            PassportRevisionConflict, preview_passport_import,
        )
        if row["applied"]:
            raise ValueError("Event already applied")
        if row["decline_record"] is not None:
            return json.loads(row["decline_record"])
        if row["apply_attempts"]:
            raise ValueError("Uncertain prior import; reconcile by apply before decline")
        bundle = p["bundle"]
        try:
            preview_passport_import(store, g["project"], bundle,
                                    expected_digest=bundle["digest"])
        except PassportRevisionConflict as conflict:
            refs = {"local_ref": conflict.local_ref, "incoming_ref": conflict.incoming_ref}
            return {**refs, "approval": self._approval(
                "decline", g, digest([row["event_id"], refs]))}
        raise ValueError("No verified revision conflict to decline")

    def prepare_decline(self, store, channel, event_id, *, approved_preview_digest):
        """Review a verified revision conflict; no state change or new authority."""
        with self._existing_transaction() as c:
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            if hex_value(approved_preview_digest) != self._approval("preview_apply", g, event_id):
                raise ValueError("Unapproved import preview")
            return {"event_id": event_id, **self._decline_review(store, g, row, p)}

    def decline(self, store, channel, event_id, *, approved_digest):
        """Persist an independently approved refusal, never admit its cognition."""
        with self._existing_transaction() as c:
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            review = self._decline_review(store, g, row, p)
            if hex_value(approved_digest) != review["approval"]:
                raise ValueError("Unapproved or stale conflict decline")
            if row["decline_record"] is None:
                c.execute("UPDATE events SET decline_record=? WHERE event_id=?",
                          (json.dumps(review, sort_keys=True), event_id))
            return {"event_id": event_id, "status": "declined", **review}

    def apply(self, store, channel, event_id, *, approved_digest):
        """Journal intent before Core import; reconcile uncertain attempts by replay.

        Core and federation remain separate databases. A durable attempt marker
        prevents refusal after a possible Core commit, including legacy rows.
        """
        from memory_server.cognitive_continuity import import_passport, PassportRevisionConflict

        def checked(c):
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            if hex_value(approved_digest) != self._approval("apply", g, event_id):
                raise ValueError("Unapproved core import")
            if self._status(row) == "declined":
                raise ValueError("Event already declined")
            return g, row, p

        with self._existing_transaction() as c:
            g, row, p = checked(c)
            if row["applied"]:
                return {"event_id": event_id, "status": "already_applied"}
            attempt = row["apply_attempts"] + 1
            c.execute("UPDATE events SET apply_attempts=? WHERE event_id=?", (attempt, event_id))

        conflict = None
        with self._existing_transaction() as c:
            g, row, p = checked(c)
            if row["applied"]:
                return {"event_id": event_id, "status": "already_applied"}
            if row["apply_attempts"] != attempt:
                raise ValueError("Import attempt superseded; reconcile by explicit replay")
            bundle = p["bundle"]
            try:
                result = import_passport(store, g["project"], bundle,
                                         expected_digest=bundle["digest"])
            except PassportRevisionConflict as exc:
                # Only a first attempt's definite Core rollback proves no
                # earlier attempt could have committed. Any ambiguous history
                # stays fenced, including failure of this ledger transaction.
                if attempt == 1 and not store.db.conn.in_transaction:
                    c.execute("UPDATE events SET apply_attempts=0 WHERE event_id=?", (event_id,))
                conflict = exc
            else:
                c.execute("UPDATE events SET applied=1 WHERE event_id=?", (event_id,))
                return {"event_id": event_id, "status": "applied", "import": result}
        raise conflict
