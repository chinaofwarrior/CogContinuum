"""Local, project-scoped responsibility history for trusted hosts.

The existing task snapshots are descriptive records, not execution authority.
This ledger is an explicit host commitment; it grants no tool permission.
"""
import hashlib
import json
import re

from .cognitive_continuity import _require_project
from .cognitive_store import (CognitiveIntegrityError, _resolve_cognitive_reference,
                              _verified_history, canonical)


def _ref(asset):
    return "cognitive:{asset_id}@{revision}:{digest}".format(**asset)


def _digest(project_id, sequence, parent, payload):
    return hashlib.sha256(canonical(
        ["cogcontinuum/responsibility/1", project_id, sequence, parent, payload]
    ).encode("utf-8")).hexdigest()


def _validate(payload):
    fields = {"task_id", "goal", "next_action", "blockers", "source_revision",
              "cognitive_refs", "constraint_refs", "supersession_reason"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise ValueError("Invalid responsibility fields")
    if not isinstance(payload["task_id"], str) or not re.fullmatch(
            r"[A-Za-z0-9_.-]{1,128}", payload["task_id"]):
        raise ValueError("Invalid task identity")
    for key in ("goal", "next_action"):
        if not isinstance(payload[key], str) or not payload[key].strip() or len(payload[key]) > 8192:
            raise ValueError("Goal and next action required")
    source = payload["source_revision"]
    if not isinstance(source, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", source):
        raise ValueError("Exact source revision required")
    reason = payload["supersession_reason"]
    if reason is not None and (not isinstance(reason, str) or not reason.strip() or len(reason) > 8192):
        raise ValueError("Invalid supersession reason")
    for key in ("blockers", "cognitive_refs", "constraint_refs"):
        items = payload[key]
        if not isinstance(items, list) or len(items) > 1024 or any(
                not isinstance(s, str) or not s.strip() or len(s) > 8192 for s in items):
            raise ValueError("Invalid responsibility list")
        if len(set(items)) != len(items):
            raise ValueError("Duplicate responsibility list entries")
        if key != "blockers" and (items != sorted(items) or any(not re.fullmatch(
                r"cognitive:[A-Za-z0-9_.-]{1,128}@[1-9][0-9]{0,18}:[0-9a-f]{64}", s)
                for s in items)):
            raise ValueError("Exact cognitive references required")


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_responsibility_history (
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL, parent TEXT, payload TEXT NOT NULL,
        digest TEXT NOT NULL, PRIMARY KEY(project_id, sequence))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_responsibility_head (
        project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL, digest TEXT NOT NULL)""")


def _verify(conn, project_id, index):
    previous = None
    for row in conn.execute(
            "SELECT sequence,parent,payload,digest FROM cognitive_responsibility_history "
            "WHERE project_id=? ORDER BY sequence", (project_id,)):
        try:
            sequence = 1 if previous is None else previous["sequence"] + 1
            parent = None if previous is None else previous["digest"]
            payload = json.loads(row["payload"])
            _validate(payload)
            switched = previous is not None and previous["task_id"] != payload["task_id"]
            if switched != (payload["supersession_reason"] is not None):
                raise ValueError("Unacknowledged task switch")
            if any(_resolve_cognitive_reference(ref, index) is None
                   for ref in payload["cognitive_refs"] + payload["constraint_refs"]):
                raise ValueError("Missing exact cognitive revision")
            if any(_resolve_cognitive_reference(ref, index)["kind"] != "constraint"
                   for ref in payload["constraint_refs"]):
                raise ValueError("Invalid constraint reference")
            if (type(row["sequence"]) is not int or row["sequence"] != sequence
                    or row["parent"] != parent or canonical(payload) != row["payload"]
                    or row["digest"] != _digest(project_id, sequence, parent, payload)):
                raise ValueError("Invalid responsibility history")
            previous = dict(sequence=sequence, digest=row["digest"], **payload)
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise CognitiveIntegrityError("Responsibility history integrity check failed") from None
    head = conn.execute("SELECT sequence,digest FROM cognitive_responsibility_head WHERE project_id=?",
                        (project_id,)).fetchone()
    expected = None if previous is None else (previous["sequence"], previous["digest"])
    if (None if head is None else tuple(head)) != expected:
        raise CognitiveIntegrityError("Responsibility head integrity check failed")
    return previous


def _snapshot(conn, project_id):
    _require_project(conn, project_id)
    index = {}
    latest = _verified_history(conn, project_id, revision_index=index)
    return _verify(conn, project_id, index), latest


def _constraints(latest):
    return sorted(_ref(a) for a in latest.values() if a["kind"] == "constraint")


def _projection(record, latest):
    if record is None:
        return None
    current = {_ref(a) for a in latest.values()}
    return dict(record,
                stale_cognitive_refs=sorted(set(record["cognitive_refs"]) - current),
                constraints_changed=record["constraint_refs"] != _constraints(latest),
                semantic_validity="not_assessed")


class ResponsibilityLedger:
    """One unresolved engineering responsibility per authorized local project.

    No completion or external execution is inferred from a stored declaration.
    The caller establishes project authorization and source provenance.
    """

    def __init__(self, store):
        self.store = store

    def _connection(self):
        conn = self.store.db.conn
        if conn.in_transaction:
            raise ValueError("Responsibility operation requires its own transaction")
        return conn

    def restore(self, project_id):
        """Restore the exact latest commitment, flagging stale cognitive bindings."""
        conn = self._connection()
        with conn:
            conn.execute("BEGIN")
            self.store._init_schema(conn)
            _schema(conn)
            prior, latest = _snapshot(conn, project_id)
            return _projection(prior, latest)

    def commit(self, project_id, *, expected_digest, task_id, goal, next_action,
               blockers, source_revision, cognitive_refs, supersession_reason=None):
        """Append by compare-and-swap; switching task requires explicit reason.

        A null expected digest is valid only for a project's first commitment.
        Current constraint identities are captured inside the write transaction.
        """
        if expected_digest is not None and (not isinstance(expected_digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", expected_digest)):
            raise ValueError("Invalid expected responsibility digest")
        # Freeze caller-owned containers before the transaction.
        payload = json.loads(canonical(dict(task_id=task_id, goal=goal, next_action=next_action,
                    blockers=blockers, source_revision=source_revision,
                    cognitive_refs=cognitive_refs, constraint_refs=[],
                    supersession_reason=supersession_reason)))
        _validate(payload)
        conn = self._connection()
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            self.store._init_schema(conn)
            _schema(conn)
            prior, latest = _snapshot(conn, project_id)
            parent = None if prior is None else prior["digest"]
            if expected_digest != parent:
                raise ValueError("Responsibility revision conflict")
            switched = prior is not None and prior["task_id"] != task_id
            if switched != (supersession_reason is not None):
                raise ValueError("Task switch requires an explicit supersession reason")
            if not set(payload["cognitive_refs"]).issubset({_ref(a) for a in latest.values()}):
                raise ValueError("Responsibility requires current local cognitive revisions")
            payload["constraint_refs"] = _constraints(latest)
            _validate(payload)
            sequence = 1 if prior is None else prior["sequence"] + 1
            digest = _digest(project_id, sequence, parent, payload)
            conn.execute("INSERT INTO cognitive_responsibility_history VALUES (?,?,?,?,?)",
                         (project_id, sequence, parent, canonical(payload), digest))
            conn.execute("""INSERT INTO cognitive_responsibility_head VALUES (?,?,?)
                ON CONFLICT(project_id) DO UPDATE SET sequence=excluded.sequence,
                digest=excluded.digest""", (project_id, sequence, digest))
            return _projection(dict(sequence=sequence, digest=digest, **payload), latest)
