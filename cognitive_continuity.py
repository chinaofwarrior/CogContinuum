"""Portable cognitive snapshots and immutable application charter."""
import hashlib
import hmac
import json
import re
from .cognitive_store import KINDS, canonical

CHARTER = (
    ("love", "Respect life and human dignity; avoid harm."),
    ("faith", "Respect the creator's faith in God and love of neighbor; do not impose belief."),
    ("honesty", "Do not fabricate evidence, memory or completion."),
    ("humility", "Expose uncertainty and accept correction."),
    ("responsibility", "Assess consequences and preserve accountability."),
    ("authority", "Never expand permissions autonomously; respect consent and revocation."),
    ("privacy", "Keep private memory local unless explicitly authorized."),
)

def charter():
    return [{"id": key, "statement": value} for key, value in CHARTER]

def digest(payload):
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()

def _asset_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value) is not None


def _matches_digest(expected, actual):
    return (
        isinstance(actual, str)
        and re.fullmatch(r"[0-9a-f]{64}", actual) is not None
        and hmac.compare_digest(expected, actual)
    )


def _validate_asset_payload(payload):
    if not isinstance(payload, dict) or set(payload) != {"kind", "statement", "rationale", "evidence"}:
        raise ValueError("Invalid asset payload fields")
    if not isinstance(payload["kind"], str) or payload["kind"] not in KINDS:
        raise ValueError("Invalid asset kind")
    for key in ("statement", "rationale"):
        if not isinstance(payload[key], str) or not payload[key].strip():
            raise ValueError("Statement and rationale required")
    evidence = payload["evidence"]
    if not isinstance(evidence, list) or not evidence or not all(
        isinstance(ref, str) and ref.strip() for ref in evidence
    ):
        raise ValueError("Source references required")


def validate_passport(bundle):
    """Validate the complete v1 envelope; integrity is not authenticity."""
    if not isinstance(bundle, dict) or set(bundle) != {"payload", "digest"}:
        raise ValueError("Invalid passport")
    p = bundle["payload"]
    if not isinstance(p, dict) or set(p) != {"schema", "assets"}:
        raise ValueError("Invalid passport payload")
    if p["schema"] != "cogcontinuum/passport/1" or not isinstance(p["assets"], list):
        raise ValueError("Unsupported passport schema")
    try:
        actual_digest = digest(p)
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Passport is not canonical JSON") from exc
    if not _matches_digest(actual_digest, bundle["digest"]):
        raise ValueError("Passport integrity mismatch")
    revisions = {}
    for a in p["assets"]:
        if not isinstance(a, dict) or set(a) != {"asset_id", "revision", "payload", "digest"}:
            raise ValueError("Invalid asset envelope")
        key, rev = a["asset_id"], a["revision"]
        if not _asset_id(key):
            raise ValueError("Invalid asset identity")
        if type(rev) is not int or rev != revisions.get(key, 0) + 1:
            raise ValueError("Non-contiguous revision history")
        _validate_asset_payload(a["payload"])
        if not _matches_digest(digest([key, rev, a["payload"]]), a["digest"]):
            raise ValueError("Asset integrity mismatch")
        revisions[key] = rev
    return {"valid": True, "assets": len(revisions), "revisions": len(p["assets"]),
            "authenticity": "not verified; hashes are not signatures"}


def _local_connection(store):
    conn = store.db.conn
    if conn.in_transaction:
        raise ValueError("Passport operation requires its own transaction")
    store._init()
    return conn


def _require_project(conn, project_id):
    if not isinstance(project_id, str) or not conn.execute(
        "SELECT 1 FROM projects WHERE id=?", (project_id,)
    ).fetchone():
        raise ValueError("Unknown destination or source project")


def passport(store, project_id, *, asset_ids):
    """Local host-only export of explicitly selected complete histories.

    The calling host must establish user authorization for these IDs and all
    their revisions. Selection is not authentication. Do not expose this
    helper as an MCP tool without a trusted consent mechanism.
    """
    if not isinstance(asset_ids, (list, tuple)) or not asset_ids or not all(
        _asset_id(key) for key in asset_ids
    ) or len(set(asset_ids)) != len(asset_ids):
        raise ValueError("Explicit unique asset selection required")
    conn = _local_connection(store)
    with conn:
        conn.execute("BEGIN")
        _require_project(conn, project_id)
        assets = []
        for key in sorted(asset_ids):
            rows = conn.execute(
                "SELECT asset_id,revision,payload,digest FROM cognitive_revisions "
                "WHERE project_id=? AND asset_id=? ORDER BY revision",
                (project_id, key),
            ).fetchall()
            if not rows:
                raise ValueError("Selected asset not found in source project")
            assets.extend(
                {"asset_id": r["asset_id"], "revision": r["revision"],
                 "payload": json.loads(r["payload"]), "digest": r["digest"]}
                for r in rows
            )
        payload = {"schema": "cogcontinuum/passport/1", "assets": assets}
        bundle = {"payload": payload, "digest": digest(payload)}
        validate_passport(bundle)
    return bundle


def import_passport(store, project_id, bundle, *, expected_digest):
    """Local host-only, atomic, append-only import; never overwrites history.

    The host must separately authorize the destination and confirm the exact
    bundle digest through a trusted channel. A digest is not a signature
    or proof of consent. This function intentionally is not an MCP tool.
    """
    # Detach from mutable caller data before validation and database writes.
    try:
        snapshot = json.loads(canonical(bundle))
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Passport is not canonical JSON") from exc
    summary = validate_passport(snapshot)
    if not _matches_digest(snapshot["digest"], expected_digest):
        raise ValueError("Passport does not match confirmed digest")
    conn = _local_connection(store)
    inserted = unchanged = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_project(conn, project_id)
        for a in snapshot["payload"]["assets"]:
            key, rev = a["asset_id"], a["revision"]
            payload = canonical(a["payload"])
            row = conn.execute(
                "SELECT payload,digest FROM cognitive_revisions "
                "WHERE project_id=? AND asset_id=? AND revision=?",
                (project_id, key, rev),
            ).fetchone()
            if row is not None:
                if row["payload"] != payload or row["digest"] != a["digest"]:
                    raise ValueError("Passport revision conflict")
                unchanged += 1
                continue
            current = conn.execute(
                "SELECT COALESCE(MAX(revision),0) FROM cognitive_revisions "
                "WHERE project_id=? AND asset_id=?", (project_id, key),
            ).fetchone()[0]
            if current != rev - 1:
                raise ValueError("Local revision history conflict")
            conn.execute(
                "INSERT INTO cognitive_revisions "
                "(project_id,asset_id,revision,payload,digest) VALUES (?,?,?,?,?)",
                (project_id, key, rev, payload, a["digest"]),
            )
            inserted += 1
    return {**summary, "inserted": inserted, "unchanged": unchanged}
