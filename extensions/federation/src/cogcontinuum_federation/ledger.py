"""Local trusted-host membership, causal inbox and outbox.

One immutable directional grant per channel; revoke permanently, create a
fresh explicitly reviewed channel to reauthorize. No automatic transport.
The core Passport validator and importer remain authoritative.
"""
from contextlib import contextmanager
from pathlib import Path
import os
import re
import sqlite3
import stat

from .identity import hex_value, public_hex, subject_id
from .protocol import digest, inspect, make_payload, seal, snapshot_bundle, verify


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


def _private_database_file(path):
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
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    _check_private_file(path)


@contextmanager
def _transaction(path):
    _private_database_file(path)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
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


class FederationLedger:
    """Use a private, durable SQLite file distinct from all core stores.

    Methods are for an authorized local host, not untrusted clients or models.
    This database contains disclosed Passport bodies; never publish it.
    """
    def __init__(self, path, local_public_key):
        self.path = str(Path(path).resolve())
        self.subject = subject_id(local_public_key)
        self._local_public_key = local_public_key
        with _transaction(self.path) as c:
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

    def authorize(self, store, *, channel, peer_key, project, direction):
        """Trusted operator explicitly pins a peer, core file and local project."""
        from memory_server.cognitive_continuity import _require_project
        channel = hex_value(channel)
        peer = subject_id(peer_key)
        project = _project(project)
        direction = _direction(direction)
        if peer == self.subject:
            raise ValueError("Self membership is not supported")
        with _transaction(self.path) as c:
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
        with _transaction(self.path) as c:
            if c.execute("UPDATE grants SET revoked=1 WHERE channel=?", (channel,)).rowcount != 1:
                raise ValueError("Unknown channel")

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
        with _transaction(self.path) as c:
            g, p, identity = self._outbound(c, store, channel,
                                            {"asset_ids": asset_ids, **selection})
            return {"project": g["project"], "local_database": g["core_path"],
                    "recipient": g["peer"], "payload": p,
                    "event_id": identity, "approval": self._approval("send", g, identity)}

    def publish(self, key, store, channel, *, approved_digest, asset_ids, **selection):
        """Re-export exact selection; sign only the independently approved snapshot."""
        if subject_id(public_hex(key)) != self.subject:
            raise ValueError("Local signing key mismatch")
        with _transaction(self.path) as c:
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
        with _transaction(self.path) as c:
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
        with _transaction(self.path) as c:
            g, env = self._incoming(c, raw)
            return {"project": g["project"], "local_database": g["core_path"], "event": env,
                    "approval": self._approval("receive", g, env["event_id"])}

    def receive(self, raw, *, approved_digest):
        """Journal a reviewed event. Reject gaps and forks; never last-write-wins."""
        with _transaction(self.path) as c:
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
                return {"event_id": identity, "status": "applied" if existing["applied"] else "pending"}
            seq, parent = self._head(c, p["channel"])
            if (seq, parent) != (p["sequence"], p["previous"]):
                raise ValueError("Missing or mismatched causal parent")
            c.execute("INSERT INTO events(channel,sequence,event_id,wire,approval) VALUES (?,?,?,?,?)",
                      (p["channel"], seq, identity, raw, approval))
            return {"event_id": identity, "status": "pending"}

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
        if c.execute("SELECT 1 FROM events WHERE channel=? AND sequence<? AND applied=0",
                     (channel, row["sequence"])).fetchone():
            raise ValueError("Earlier event remains unapplied")
        return g, row, p

    def prepare_apply(self, store, channel, event_id):
        with _transaction(self.path) as c:
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            return {"project": g["project"], "local_database": g["core_path"], "bundle": p["bundle"],
                    "event_id": event_id, "already_applied": bool(row["applied"]),
                    "approval": self._approval("apply", g, event_id),
                    "preview_approval": self._approval("preview_apply", g, event_id)}

    def preview_apply(self, store, channel, event_id, *, approved_digest):
        """Explicitly rehearse the current destination import without admitting it.

        A preview is local, does not modify the durable inbox state and cannot
        authorize the eventual apply. A conflict remains pending for review.
        """
        from memory_server.cognitive_continuity import preview_passport_import

        with _transaction(self.path) as c:
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            if hex_value(approved_digest) != self._approval("preview_apply", g, event_id):
                raise ValueError("Unapproved import preview")
            if row["applied"]:
                raise ValueError("Event already applied")
            bundle = p["bundle"]
            result = preview_passport_import(store, g["project"], bundle,
                                             expected_digest=bundle["digest"])
            return {"event_id": event_id, **result}

    def apply(self, store, channel, event_id, *, approved_digest):
        """Import through the existing atomic Passport kernel, then journal receipt.

        Two separate databases are intentionally NOT described as one atomic
        transaction. A crash after core commit leaves a pending event; explicit
        replay uses idempotent Passport import. No external effects or automatic
        retry. The grant pins the authorized core file and project; the host
        must protect those files and their coordinated backups.
        """
        from memory_server.cognitive_continuity import import_passport

        with _transaction(self.path) as c:
            g, row, p = self._pending(c, channel, event_id)
            self._require_store(store, g)
            if hex_value(approved_digest) != self._approval("apply", g, event_id):
                raise ValueError("Unapproved core import")
            if row["applied"]:
                return {"event_id": event_id, "status": "already_applied"}
            bundle = p["bundle"]
            # Core import owns its own transaction. A revision collision leaves
            # the inbox event intact and pending, without overwriting local history.
            result = import_passport(store, g["project"], bundle,
                                     expected_digest=bundle["digest"])
            c.execute("UPDATE events SET applied=1 WHERE event_id=?", (event_id,))
            return {"event_id": event_id, "status": "applied", "import": result}
