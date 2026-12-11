"""Shared local single-use disclosure ledger; callers own consent and scope.

All checks and writes below run inside a caller-owned immediate transaction.
The ledger records consumption, not transport or independent authentication.
"""
import hashlib

from .action_governor import _digest_text
from .cognitive_store import canonical


def _disclosure_schema(conn):
    # Persist only scoped digests, never the model wire or response.
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_host_disclosures (
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        wire_digest TEXT NOT NULL,
        PRIMARY KEY(project_id, wire_digest))""")


def _grant_scope(authorization_id, destination_digest):
    if authorization_id is None and destination_digest is None:
        return None
    # Host-generated opaque single-use identity and hash of the reviewed
    # destination/configuration. Neither value authenticates an adapter.
    return (_digest_text(authorization_id), _digest_text(destination_digest))


def _grant_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_host_disclosure_grants (
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        authorization_id TEXT NOT NULL,
        disclosure_digest TEXT NOT NULL,
        PRIMARY KEY(project_id, authorization_id))""")


def _grant_digest(project_id, source_revision, wire_digest, grant):
    return hashlib.sha256(canonical({
        "schema": "cogcontinuum/local-host-disclosure/1",
        "project_id": project_id, "source_revision": source_revision,
        "wire_digest": wire_digest, "authorization_id": grant[0],
        "destination_digest": grant[1],
    }).encode("utf-8")).hexdigest()


def _disclosure_status(conn, project_id, wire_digest, grant):
    """Check whether the applicable single-use identity has been consumed."""
    _disclosure_schema(conn)
    if grant is None:
        return conn.execute(
            "SELECT 1 FROM cognitive_host_disclosures "
            "WHERE project_id=? AND wire_digest=?",
            (project_id, wire_digest)).fetchone() is not None
    _grant_schema(conn)
    return conn.execute(
        "SELECT 1 FROM cognitive_host_disclosure_grants "
        "WHERE project_id=? AND authorization_id=?",
        (project_id, grant[0])).fetchone() is not None


def _consume_disclosure(conn, project_id, source_revision, wire_digest, grant,
                        approved_disclosure_digest):
    """Consume only an exact reviewed grant, retaining the legacy marker."""
    if not conn.in_transaction:
        raise ValueError("Disclosure requires a transaction")
    if _disclosure_status(conn, project_id, wire_digest, grant):
        raise ValueError("Disclosure already consumed")
    if grant is not None:
        if _grant_digest(project_id, source_revision, wire_digest, grant) != approved_disclosure_digest:
            raise ValueError("Host disclosure differs from approved grant")
        conn.execute(
            "INSERT INTO cognitive_host_disclosure_grants "
            "(project_id,authorization_id,disclosure_digest) VALUES (?,?,?)",
            (project_id, grant[0], approved_disclosure_digest))
    conn.execute(
        "INSERT INTO cognitive_host_disclosures(project_id,wire_digest) "
        "VALUES (?,?) ON CONFLICT(project_id,wire_digest) DO NOTHING",
        (project_id, wire_digest))
