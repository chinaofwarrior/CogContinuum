"""Portable cognitive snapshots and immutable application charter."""
import hashlib
import hmac
import json
import re
from .cognitive_store import canonical, _validate_asset_payload, _verified_history, _span_reference, _resolve_evidence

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


def _referenced_spans(assets):
    # Keep both legacy and digest-bound references visible to explicit selection.
    return {_span_reference(ref)[0] for asset in assets
            for ref in asset["payload"]["evidence"]} - {None}


def _pinned_digests(assets):
    pins = {}
    for asset in assets:
        for ref in asset["payload"]["evidence"]:
            key, span, source = _span_reference(ref)
            if span is not None:
                pins.setdefault(key, set()).add((span, source))
    return pins


def _validate_evidence(items, assets):
    if not isinstance(items, list):
        raise ValueError("Invalid Passport evidence")
    refs = _referenced_spans(assets)
    pins = _pinned_digests(assets)
    seen, sources = set(), {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {
            "id", "source_id", "uri", "version", "source_digest",
            "locator", "quoted_text", "span_digest",
        }:
            raise ValueError("Invalid Passport evidence fields")
        if not all(isinstance(v, str) for v in item.values()):
            raise ValueError("Invalid Passport evidence values")
        key, source = item["id"], item["source_id"]
        if not _asset_id(key) or not _asset_id(source) or key not in refs or key in seen:
            raise ValueError("Unselected or duplicate Passport evidence")
        seen.add(key)
        quote = item["quoted_text"]
        if not quote.strip() or not _matches_digest(
            hashlib.sha256(quote.encode("utf-8")).hexdigest(), item["span_digest"]
        ) or not re.fullmatch(r"[0-9a-f]{64}", item["source_digest"]):
            raise ValueError("Passport evidence integrity mismatch")
        if key in pins and pins[key] != {(item["span_digest"], item["source_digest"])}:
            raise ValueError("Passport evidence does not match reviewed revision")
        identity = (item["uri"], item["version"], item["source_digest"])
        if sources.setdefault(source, identity) != identity:
            raise ValueError("Conflicting Passport source identity")


def _export_evidence(conn, project_id, assets, evidence_ids):
    if not isinstance(evidence_ids, (list, tuple)) or not evidence_ids or not all(
        _asset_id(key) for key in evidence_ids
    ) or len(set(evidence_ids)) != len(evidence_ids):
        raise ValueError("Explicit unique evidence selection required")
    if not set(evidence_ids) <= _referenced_spans(assets):
        raise ValueError("Evidence not referenced by selected asset histories")
    items = []
    for key in sorted(evidence_ids):
        row = conn.execute(
            """SELECT e.id,e.source_id,s.uri,s.version,s.content_hash AS source_digest,
                      e.locator,e.quoted_text,e.content_hash AS span_digest
               FROM evidence_spans e JOIN provenance_sources s ON s.id=e.source_id
               WHERE e.id=? AND s.project_id=?""", (key, project_id)
        ).fetchone()
        if row is None:
            raise ValueError("Selected evidence unavailable in source project")
        items.append(dict(row))
    _validate_evidence(items, assets)
    return items


def _import_evidence(conn, project_id, items):
    # Preserve reference IDs and revision digests. A collision, including with
    # another project, fails closed rather than granting access or rewriting history.
    inserted = 0
    for item in items:
        source = (project_id, item["uri"], item["version"], item["source_digest"])
        old = conn.execute(
            "SELECT project_id,uri,version,content_hash FROM provenance_sources WHERE id=?",
            (item["source_id"],),
        ).fetchone()
        if old is None:
            if conn.execute(
                "SELECT 1 FROM provenance_sources WHERE project_id=? AND uri=? AND version=? AND content_hash=?",
                source,
            ).fetchone():
                raise ValueError("Passport source identity conflict")
            # Portable data does not convey authority or source trust.
            conn.execute(
                """INSERT INTO provenance_sources
                   (id,project_id,uri,version,content_hash,trust_score,source_type)
                   VALUES (?,?,?,?,?,0.0,'passport')""",
                (item["source_id"], *source),
            )
        elif tuple(old) != source:
            raise ValueError("Passport source identity conflict")
        span = (item["source_id"], item["locator"], item["quoted_text"], item["span_digest"])
        old = conn.execute(
            "SELECT source_id,locator,quoted_text,content_hash FROM evidence_spans WHERE id=?",
            (item["id"],),
        ).fetchone()
        if old is None:
            conn.execute(
                "INSERT INTO evidence_spans (id,source_id,locator,quoted_text,content_hash) VALUES (?,?,?,?,?)",
                (item["id"], *span),
            )
            inserted += 1
        elif tuple(old) != span:
            raise ValueError("Passport evidence identity conflict")
    return inserted


def validate_passport(bundle):
    """Validate v1 or explicit-evidence v2; integrity is not authenticity."""
    if not isinstance(bundle, dict) or set(bundle) != {"payload", "digest"}:
        raise ValueError("Invalid passport")
    p = bundle["payload"]
    if not isinstance(p, dict):
        raise ValueError("Invalid passport payload")
    schema = p.get("schema")
    if schema == "cogcontinuum/passport/1":
        fields = {"schema", "assets"}
    elif schema == "cogcontinuum/passport/2":
        fields = {"schema", "assets", "evidence"}
    else:
        raise ValueError("Unsupported passport schema")
    if set(p) != fields or not isinstance(p["assets"], list):
        raise ValueError("Invalid passport payload")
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
    summary = {"valid": True, "assets": len(revisions), "revisions": len(p["assets"]),
               "authenticity": "not verified; hashes are not signatures"}
    if schema == "cogcontinuum/passport/2":
        _validate_evidence(p["evidence"], p["assets"])
        summary["evidence"] = len(p["evidence"])
    return summary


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


def passport(store, project_id, *, asset_ids, evidence_ids=None):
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
            # Use the same integrity gate as recall and import. In particular,
            # do not silently canonicalize damaged stored history for export.
            revisions = {}
            if not _verified_history(conn, project_id, key, revision_index=revisions):
                raise ValueError("Selected asset not found in source project")
            assets.extend(
                {"asset_id": r["asset_id"], "revision": r["revision"],
                 "payload": {field: r[field] for field in
                             ("kind", "statement", "rationale", "evidence")},
                 "digest": r["digest"]}
                for r in revisions.values()
            )
        payload = {"schema": "cogcontinuum/passport/1", "assets": assets}
        if evidence_ids is not None:
            payload["schema"] = "cogcontinuum/passport/2"
            payload["evidence"] = _export_evidence(conn, project_id, assets, evidence_ids)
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
        for key in sorted({a["asset_id"] for a in snapshot["payload"]["assets"]}):
            _verified_history(conn, project_id, key)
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
        # Check the opposite transfer order as well: evidence may already
        # reside in the destination before the reviewed history arrives.
        # Missing or foreign spans remain unresolved, not implicitly imported.
        pinned_refs = sorted({
            ref for asset in snapshot["payload"]["assets"]
            for ref in asset["payload"]["evidence"]
            if _span_reference(ref)[1] is not None
        })
        if any(detail["status"] == "integrity_mismatch"
               for detail in _resolve_evidence(conn, project_id, pinned_refs)):
            raise ValueError("Passport reviewed revision conflicts with destination evidence")
        items = snapshot["payload"].get("evidence", [])
        if pinned_refs or items:
            # An evidence ID is immutable: two different digest pairs cannot
            # both be restored under that ID. Detect the conflict even when
            # neither span has arrived yet, across all historical revisions.
            # Restrict the check to IDs touched by this import.
            revisions = {}
            _verified_history(conn, project_id, revision_index=revisions)
            pins = _pinned_digests(
                {"payload": asset} for asset in revisions.values())
            for key in {_span_reference(ref)[0] for ref in pinned_refs}:
                if len(pins[key]) > 1:
                    raise ValueError("Passport conflicting reviewed evidence pins")
            for item in items:
                key = item["id"]
                if key in pins and pins[key] != {
                    (item["span_digest"], item["source_digest"])
                }:
                    raise ValueError("Passport evidence conflicts with destination reviewed revision")
        if "evidence" in snapshot["payload"]:
            summary["evidence_inserted"] = _import_evidence(
                conn, project_id, items)
    return {**summary, "inserted": inserted, "unchanged": unchanged}
