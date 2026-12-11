"""Portable cognitive snapshots and immutable application charter."""
import hashlib
import hmac
import json
import re
from .cognitive_store import CognitiveStore, CognitiveIntegrityError, canonical, _validate_asset_payload, _verified_history, _span_reference, _resolve_evidence

from .steelprint import _LOCATION_FIELDS, _validate_location, validate_historical_snapshot
from .cognitive_store import _receipt_current_evidence, _review_evidence_identity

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


def _validate_evidence(items, assets, *, locations=False):
    if not isinstance(items, list):
        raise ValueError("Invalid Passport evidence")
    refs = _referenced_spans(assets)
    pins = _pinned_digests(assets)
    seen, sources = set(), {}
    for item in items:
        fields = {"id", "source_id", "uri", "version", "source_digest",
                  "locator", "quoted_text", "span_digest"}
        if not isinstance(item, dict) or set(item) != (fields | {"location"} if locations else fields):
            raise ValueError("Invalid Passport evidence fields")
        if not all(isinstance(item[key], str) for key in fields):
            raise ValueError("Invalid Passport evidence values")
        if locations:
            _validate_location(item["location"])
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


def _export_evidence(conn, project_id, assets, evidence_ids, *, locations=False):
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
        item = dict(row)
        # Validate local coordinates even when the selected protocol does not
        # disclose them. Legacy envelopes must not launder damaged evidence.
        position = conn.execute(
            "SELECT " + ",".join(_LOCATION_FIELDS) + " FROM evidence_spans WHERE id=?",
            (key,),
        ).fetchone()
        position = dict(position)
        _validate_location(position)
        if locations:
            item["location"] = position
        items.append(item)
    _validate_evidence(items, assets, locations=locations)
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
        fields = ("source_id", "locator", "quoted_text", "content_hash")
        if "location" in item:
            fields += _LOCATION_FIELDS
            span += tuple(item["location"][key] for key in _LOCATION_FIELDS)
        # Inspect the full local location even for older evidence envelopes.
        # Compare only the fields authorized for transfer, never overwrite a
        # valid local location that was not part of the imported envelope.
        read_fields = ("source_id", "locator", "quoted_text", "content_hash") + _LOCATION_FIELDS
        old = conn.execute(
            "SELECT " + ",".join(read_fields) + " FROM evidence_spans WHERE id=?",
            (item["id"],),
        ).fetchone()
        if old is None:
            conn.execute(
                "INSERT INTO evidence_spans (id," + ",".join(fields) + ") VALUES ("
                + ",".join("?" for _ in range(len(fields) + 1)) + ")",
                (item["id"], *span),
            )
            inserted += 1
        else:
            if tuple(old[key] for key in fields) != span:
                raise ValueError("Passport evidence identity conflict")
            _validate_location({key: old[key] for key in _LOCATION_FIELDS})
    return inserted


def _receipt_index(assets):
    return {(a["asset_id"], a["revision"]): dict(
        asset_id=a["asset_id"], revision=a["revision"], digest=a["digest"], **a["payload"])
        for a in assets}


def _validate_archived_receipt(item, index):
    if not isinstance(item, dict) or set(item) != {"source_project", "receipt", "digest"}:
        raise ValueError("Invalid archived receipt envelope")
    origin = item["source_project"]
    if not isinstance(origin, str) or not origin.strip() or len(origin) > 128:
        raise ValueError("Invalid archived receipt origin")
    if not _matches_digest(digest([origin, item["receipt"]]), item["digest"]):
        raise ValueError("Archived receipt digest mismatch")
    try:
        return CognitiveStore._validate_revision_receipt_history(item["receipt"], index)
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise ValueError("Archived receipt history mismatch") from None


def _validate_archived_receipts(items, assets, *, allow_empty=False):
    if not isinstance(items, list) or not (0 if allow_empty else 1) <= len(items) <= 128:
        raise ValueError("Invalid Passport receipt selection")
    index = _receipt_index(assets)
    seen = set()
    for item in items:
        _validate_archived_receipt(item, index)
        if item["digest"] in seen:
            raise ValueError("Duplicate Passport receipt")
        seen.add(item["digest"])


def _export_receipts(conn, project_id, assets, receipt_successors):
    if (not isinstance(receipt_successors, (list, tuple))
            or not 1 <= len(receipt_successors) <= 128
            or not all(isinstance(ref, str) for ref in receipt_successors)
            or len(set(receipt_successors)) != len(receipt_successors)):
        raise ValueError("Explicit unique receipt selection required")
    index = _receipt_index(assets)
    exact = {"cognitive:{asset_id}@{revision}:{digest}".format(**a): key
             for key, a in index.items()}
    items = {}
    for ref in receipt_successors:
        if ref not in exact:
            raise ValueError("Receipt successor not in selected histories")
        row = conn.execute(
            "SELECT payload,digest FROM cognitive_revision_receipts "
            "WHERE project_id=? AND asset_id=? AND revision=?",
            (project_id, *exact[ref])).fetchone()
        if row is None:
            raise ValueError("Selected local receipt unavailable")
        receipt = json.loads(row["payload"])
        item = {"source_project": project_id, "receipt": receipt, "digest": row["digest"]}
        keys = _validate_archived_receipt(item, index)
        if exact[ref] not in keys or canonical(receipt) != row["payload"]:
            raise ValueError("Invalid selected receipt binding")
        for key in keys:
            sibling = conn.execute(
                "SELECT payload,digest FROM cognitive_revision_receipts "
                "WHERE project_id=? AND asset_id=? AND revision=?",
                (project_id, *key)).fetchone()
            if sibling is None or tuple(sibling) != tuple(row):
                raise ValueError("Incomplete selected joint receipt")
        items[item["digest"]] = item
    return [items[key] for key in sorted(items)]


def _init_receipt_archive(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_imported_receipts (
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        digest TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(project_id, digest))""")


def _load_archived_receipt(conn, project_id, receipt_digest, index):
    row = conn.execute(
        "SELECT payload FROM cognitive_imported_receipts WHERE project_id=? AND digest=?",
        (project_id, receipt_digest)).fetchone()
    if row is None:
        return None
    try:
        item = json.loads(row["payload"])
        if canonical(item) != row["payload"] or item["digest"] != receipt_digest:
            raise ValueError("Invalid archive row")
        _validate_archived_receipt(item, index)
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise CognitiveIntegrityError("Imported receipt integrity check failed") from None
    return item


def _export_archived_receipts(conn, project_id, assets, receipt_digests):
    if (not isinstance(receipt_digests, (list, tuple))
            or not 1 <= len(receipt_digests) <= 128
            or not all(isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key)
                       for key in receipt_digests)
            or len(set(receipt_digests)) != len(receipt_digests)):
        raise ValueError("Explicit unique imported receipt digest selection required")
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='cognitive_imported_receipts'").fetchone():
        raise ValueError("Selected imported receipt unavailable")
    index = _receipt_index(assets)
    items = []
    for key in sorted(receipt_digests):
        item = _load_archived_receipt(conn, project_id, key, index)
        if item is None:
            raise ValueError("Selected imported receipt unavailable")
        items.append(item)
    return items


def recall_imported_receipt(store, project_id, receipt_digest, *, verify_current_evidence=False):
    """Recall an archived record; optionally compare evidence in the destination.

    A matching commitment is not a local review, authenticated provenance,
    semantic validation, or permission to disclose additional evidence.
    """
    if type(verify_current_evidence) is not bool:
        raise ValueError("verify_current_evidence must be boolean")
    if not isinstance(receipt_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", receipt_digest):
        return None
    conn = _local_connection(store)
    with conn:
        conn.execute("BEGIN")
        _require_project(conn, project_id)
        _init_receipt_archive(conn)
        row = conn.execute(
            "SELECT payload FROM cognitive_imported_receipts WHERE project_id=? AND digest=?",
            (project_id, receipt_digest)).fetchone()
        if row is None:
            return None
        index = {}
        _verified_history(conn, project_id, revision_index=index)
        item = _load_archived_receipt(conn, project_id, receipt_digest, index)
        result = {"scope": "imported_history_not_local_review", **item}
        if verify_current_evidence:
            result["current_evidence"] = _receipt_current_evidence(
                conn, project_id, item["receipt"], scope="entire_imported_joint_receipt")
        return result


def _passport_evidence_identity(item):
    return _review_evidence_identity({
        "id": item["id"], "content_hash": item["span_digest"],
        "source_id": item["source_id"], "uri": item["uri"],
        "version": item["version"],
        "source_content_hash": item["source_digest"],
        "locator": item["locator"], **item["location"],
    })


def _record_v4_evidence_commitments(conn, project_id, items):
    """Record only the digest of explicitly transferred full identity."""
    if not items:
        return
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_v4_evidence_commitments (
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        span_id TEXT NOT NULL REFERENCES evidence_spans(id) ON DELETE CASCADE,
        identity_digest TEXT NOT NULL,
        PRIMARY KEY(project_id, span_id))""")
    for item in items:
        identity = _passport_evidence_identity(item)
        conn.execute(
            "INSERT OR IGNORE INTO cognitive_v4_evidence_commitments "
            "(project_id,span_id,identity_digest) VALUES (?,?,?)",
            (project_id, item["id"], identity))
        saved = conn.execute(
            "SELECT identity_digest FROM cognitive_v4_evidence_commitments "
            "WHERE project_id=? AND span_id=?", (project_id, item["id"])).fetchone()
        if not _matches_digest(identity, saved[0]):
            raise ValueError("Passport evidence conflicts with prior V4 commitment")


def _validate_destination_receipt_evidence(conn, project_id, receipts):
    """Check only identities whose full location was explicitly transferred.

    Pre-existing or legacy evidence has no such commitment; do not infer
    disclosure from its current coordinates. No local review is granted.
    """
    if not receipts or not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' "
        "AND name='cognitive_v4_evidence_commitments'").fetchone():
        return
    for archived in receipts:
        for review in archived["receipt"]["reviews"]:
            for challenge in review["challenges"]:
                for approved in challenge["reviewed_evidence"]:
                    span_id, _, _ = _span_reference(approved["reference"])
                    saved = conn.execute(
                        """SELECT c.identity_digest
                           FROM cognitive_v4_evidence_commitments c
                           JOIN evidence_spans e ON e.id=c.span_id
                           JOIN provenance_sources s ON s.id=e.source_id
                           WHERE c.project_id=? AND c.span_id=? AND s.project_id=?""",
                        (project_id, span_id, project_id)).fetchone()
                    if saved is None:
                        continue
                    actual = _resolve_evidence(conn, project_id, [approved["reference"]],
                                               include_identity=True)[0]
                    if (actual["status"] != "registered_local_span"
                            or not _matches_digest(actual["identity_digest"], saved[0])
                            or any(not _matches_digest(actual[k], approved[k])
                                   for k in ("span_digest", "source_digest"))
                            or ("identity_digest" in approved and not _matches_digest(
                                saved[0], approved["identity_digest"]))):
                        raise ValueError("Passport archived receipt conflicts with destination V4 evidence")


def _validate_receipt_evidence_consistency(receipts, evidence):
    """Check the overlap actually disclosed by a full-location envelope.

    Missing evidence remains an allowed historical reference; legacy receipts
    cannot prove location identity. Never upgrade a historical review.
    """
    selected = {item["id"]: item for item in evidence}
    identities = {}
    for archived in receipts:
        for review in archived["receipt"]["reviews"]:
            for challenge in review["challenges"]:
                for approved in challenge["reviewed_evidence"]:
                    span_id, _, _ = _span_reference(approved["reference"])
                    item = selected.get(span_id)
                    if item is None:
                        continue
                    if any(not _matches_digest(item[k], approved[k])
                           for k in ("span_digest", "source_digest")):
                        raise ValueError("Passport evidence conflicts with archived receipt")
                    if "identity_digest" not in approved:
                        continue
                    if span_id not in identities:
                        identities[span_id] = _passport_evidence_identity(item)
                    if not _matches_digest(identities[span_id], approved["identity_digest"]):
                        raise ValueError("Passport evidence conflicts with archived receipt")


def _validate_historical_snapshots(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 128:
        raise ValueError("Invalid Passport historical snapshot selection")
    identities = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid historical snapshot envelope")
        validate_historical_snapshot(item, expected_digest=item.get("digest"))
        p = item["payload"]
        key = (p["project_id_at_export"], p["stamp_id"])
        if key in identities:
            raise ValueError("Duplicate historical snapshot identity")
        identities.add(key)


def _init_historical_archive(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cognitive_imported_steelprints ("
        "project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,"
        "origin TEXT NOT NULL, stamp_id TEXT NOT NULL, digest TEXT NOT NULL,"
        "payload TEXT NOT NULL, PRIMARY KEY(project_id, origin, stamp_id),"
        "UNIQUE(project_id, digest))")


def _archive_historical_snapshots(conn, project_id, items):
    _init_historical_archive(conn)
    count = 0
    for item in items:
        p = item["payload"]
        key = (project_id, p["project_id_at_export"], p["stamp_id"])
        raw = canonical(item)
        old = conn.execute(
            "SELECT digest,payload FROM cognitive_imported_steelprints "
            "WHERE project_id=? AND origin=? AND stamp_id=?", key).fetchone()
        if old is None:
            conn.execute(
                "INSERT INTO cognitive_imported_steelprints "
                "(project_id,origin,stamp_id,digest,payload) VALUES (?,?,?,?,?)",
                (*key, item["digest"], raw))
            count += 1
        elif old["digest"] != item["digest"] or old["payload"] != raw:
            raise ValueError("Passport historical snapshot conflict")
    return count


def _historical_archive_exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='cognitive_imported_steelprints'").fetchone() is not None


def recall_imported_historical_snapshot(store, project_id, snapshot_digest, *, disclose=False):
    """Trusted host only: explicitly disclose one exact archived snapshot."""
    if disclose is not True or not (
            isinstance(snapshot_digest, str) and re.fullmatch(r"[0-9a-f]{64}", snapshot_digest)):
        raise ValueError("Explicit historical snapshot disclosure required")
    conn = _local_connection(store, initialize=False)
    with conn:
        conn.execute("BEGIN")
        _require_project(conn, project_id)
        row = (conn.execute(
            "SELECT origin,stamp_id,payload FROM cognitive_imported_steelprints "
            "WHERE project_id=? AND digest=?", (project_id, snapshot_digest)).fetchone()
            if _historical_archive_exists(conn) else None)
        if row is None:
            raise ValueError("Historical snapshot unavailable")
        try:
            item = json.loads(row["payload"])
            validate_historical_snapshot(item, expected_digest=snapshot_digest)
            p = item["payload"]
            if (canonical(item) != row["payload"] or p["project_id_at_export"] != row["origin"]
                    or p["stamp_id"] != row["stamp_id"]):
                raise ValueError("Historical archive identity mismatch")
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise CognitiveIntegrityError("Historical snapshot archive integrity check failed") from None
        return item


def delete_imported_historical_snapshot(store, project_id, snapshot_digest, *, confirm=False):
    """Trusted host only: revoke local retention of the selected archive entry."""
    if confirm is not True or not isinstance(snapshot_digest, str) or not re.fullmatch(
            r"[0-9a-f]{64}", snapshot_digest):
        raise ValueError("Explicit historical snapshot deletion required")
    conn = _local_connection(store, initialize=False)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_project(conn, project_id)
        if not _historical_archive_exists(conn):
            return False
        return bool(conn.execute(
            "DELETE FROM cognitive_imported_steelprints WHERE project_id=? AND digest=?",
            (project_id, snapshot_digest)).rowcount)


def validate_passport(bundle):
    """Validate Passport v1-v5 structure and integrity; not authenticity."""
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
    elif schema in ("cogcontinuum/passport/3", "cogcontinuum/passport/4"):
        fields = {"schema", "assets", "evidence", "receipts"}
    elif schema == "cogcontinuum/passport/5":
        fields = {"schema", "assets", "evidence", "receipts", "historical_snapshots"}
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
    if schema in ("cogcontinuum/passport/2", "cogcontinuum/passport/3", "cogcontinuum/passport/4",
                  "cogcontinuum/passport/5"):
        _validate_evidence(p["evidence"], p["assets"], locations=schema in (
            "cogcontinuum/passport/4", "cogcontinuum/passport/5"))
        if schema == "cogcontinuum/passport/4" and not p["evidence"]:
            raise ValueError("Passport v4 requires explicit evidence")
        summary["evidence"] = len(p["evidence"])
    if schema in ("cogcontinuum/passport/3", "cogcontinuum/passport/4", "cogcontinuum/passport/5"):
        _validate_archived_receipts(p["receipts"], p["assets"],
                                    allow_empty=schema != "cogcontinuum/passport/3")
        summary["receipts"] = len(p["receipts"])
        if schema in ("cogcontinuum/passport/4", "cogcontinuum/passport/5"):
            _validate_receipt_evidence_consistency(p["receipts"], p["evidence"])
    if schema == "cogcontinuum/passport/5":
        _validate_historical_snapshots(p["historical_snapshots"])
        summary["historical_snapshots"] = len(p["historical_snapshots"])
    return summary


def _local_connection(store, *, initialize=True):
    conn = store.db.conn
    if conn.in_transaction:
        raise ValueError("Passport operation requires its own transaction")
    if initialize:
        store._init()
    return conn


def _require_project(conn, project_id):
    if not isinstance(project_id, str) or not conn.execute(
        "SELECT 1 FROM projects WHERE id=?", (project_id,)
    ).fetchone():
        raise ValueError("Unknown destination or source project")


def passport(store, project_id, *, asset_ids, evidence_ids=None, receipt_successors=None,
             imported_receipt_digests=None, include_locations=False, historical_snapshots=None):
    """Local host-only export of explicitly selected complete histories.

    The calling host must establish user authorization for these IDs and all
    their revisions. Selection is not authentication. Do not expose this
    helper as an MCP tool without a trusted consent mechanism.
    """
    if not isinstance(asset_ids, (list, tuple)) or (not asset_ids and historical_snapshots is None) or not all(
        _asset_id(key) for key in asset_ids
    ) or len(set(asset_ids)) != len(asset_ids):
        raise ValueError("Explicit unique asset selection required")
    if type(include_locations) is not bool or (include_locations and not evidence_ids):
        raise ValueError("Explicit evidence selection required for structured locations")
    if historical_snapshots is not None:
        # Only explicitly supplied detached bundles, never implicit archive traversal.
        historical_snapshots = json.loads(canonical(historical_snapshots))
        _validate_historical_snapshots(historical_snapshots)
        if evidence_ids is not None and not include_locations:
            raise ValueError("Passport v5 evidence requires explicit location disclosure")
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
            payload["evidence"] = _export_evidence(
                conn, project_id, assets, evidence_ids, locations=include_locations)
        if receipt_successors is not None or imported_receipt_digests is not None:
            payload["schema"] = "cogcontinuum/passport/3"
            payload.setdefault("evidence", [])
            receipts = {}
            if receipt_successors is not None:
                for item in _export_receipts(conn, project_id, assets, receipt_successors):
                    receipts[item["digest"]] = item
            if imported_receipt_digests is not None:
                for item in _export_archived_receipts(conn, project_id, assets, imported_receipt_digests):
                    if receipts.setdefault(item["digest"], item) != item:
                        raise ValueError("Conflicting receipt selection")
            payload["receipts"] = [receipts[key] for key in sorted(receipts)]
        if include_locations:
            payload["schema"] = "cogcontinuum/passport/4"
            payload.setdefault("receipts", [])
        if historical_snapshots is not None:
            payload["schema"] = "cogcontinuum/passport/5"
            payload.setdefault("evidence", [])
            payload.setdefault("receipts", [])
            payload["historical_snapshots"] = sorted(historical_snapshots, key=lambda item: item["digest"])
        bundle = {"payload": payload, "digest": digest(payload)}
        validate_passport(bundle)
    return bundle


def import_passport(store, project_id, bundle, *, expected_digest):
    """Local host-only, atomic, append-only import; never overwrites history.

    The host must separately authorize the destination and confirm the exact
    bundle digest through a trusted channel. A digest is not a signature
    or proof of consent. This function intentionally is not an MCP tool.
    """
    return _import_passport(store, project_id, bundle, expected_digest=expected_digest,
                            preview=False)


class PassportRevisionConflict(ValueError):
    """A verified incoming revision collides with a verified local revision.

    References are for the authorized destination host's local review only.
    They do not establish which revision is true or authorize disclosure,
    overwrite, or automatic conflict resolution. Keep the exception message
    free of project-specific identifiers and content.
    """
    def __init__(self, asset_id, revision, local_digest, incoming_digest):
        super().__init__("Passport revision conflict")
        self.local_ref = f"cognitive:{asset_id}@{revision}:{local_digest}"
        self.incoming_ref = f"cognitive:{asset_id}@{revision}:{incoming_digest}"


def preview_passport_import(store, project_id, bundle, *, expected_digest):
    """Trusted host-only, noncommitting rehearsal of the exact import transaction.

    The host must authorize access to the destination and exact bundle. Runs
    the same validation and SQL as import, then rolls back even on success.
    This acquires a write lock and may create temporary SQLite journal data;
    it is not a read-only database connection or a semantic/consent verdict.
    A later import must independently validate current destination state.
    """
    result = _import_passport(store, project_id, bundle, expected_digest=expected_digest,
                              preview=True)
    return {"status": "preview_only", "would_import": result}


def _import_passport(store, project_id, bundle, *, expected_digest, preview):
    # Detach from mutable caller data before validation and database writes.
    try:
        snapshot = json.loads(canonical(bundle))
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Passport is not canonical JSON") from exc
    summary = validate_passport(snapshot)
    if not _matches_digest(snapshot["digest"], expected_digest):
        raise ValueError("Passport does not match confirmed digest")
    conn = _local_connection(store, initialize=False)
    inserted = unchanged = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_project(conn, project_id)
        # First-use DDL must roll back along with the imported records.
        store._init_schema(conn)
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
                    raise PassportRevisionConflict(key, rev, row["digest"], a["digest"])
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
        # V4 explicitly discloses complete location identity. Compare it
        # with previously imported receipts before inserting any spans. Do not
        # infer undisclosed locations from V2/V3 evidence or grant local trust.
        if items and snapshot["payload"]["schema"] in ("cogcontinuum/passport/4", "cogcontinuum/passport/5"):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='cognitive_imported_receipts'").fetchone():
                for row in conn.execute(
                    "SELECT digest FROM cognitive_imported_receipts "
                    "WHERE project_id=? ORDER BY digest", (project_id,)
                ):
                    archived = _load_archived_receipt(
                        conn, project_id, row["digest"], revisions)
                    _validate_receipt_evidence_consistency([archived], items)
        if "evidence" in snapshot["payload"]:
            summary["evidence_inserted"] = _import_evidence(
                conn, project_id, items)
        if items and snapshot["payload"]["schema"] in ("cogcontinuum/passport/4", "cogcontinuum/passport/5"):
            _record_v4_evidence_commitments(conn, project_id, items)
        if "receipts" in snapshot["payload"]:
            _validate_destination_receipt_evidence(
                conn, project_id, snapshot["payload"]["receipts"])
            _init_receipt_archive(conn)
            count = 0
            for item in snapshot["payload"]["receipts"]:
                raw = canonical(item)
                old = conn.execute(
                    "SELECT payload FROM cognitive_imported_receipts WHERE project_id=? AND digest=?",
                    (project_id, item["digest"])).fetchone()
                if old is None:
                    conn.execute(
                        "INSERT INTO cognitive_imported_receipts (project_id,digest,payload) VALUES (?,?,?)",
                        (project_id, item["digest"], raw))
                    count += 1
                elif old["payload"] != raw:
                    raise ValueError("Passport archived receipt conflict")
            summary["receipts_inserted"] = count
        if "historical_snapshots" in snapshot["payload"]:
            summary["historical_snapshots_inserted"] = _archive_historical_snapshots(
                conn, project_id, snapshot["payload"]["historical_snapshots"])
        if preview:
            # Explicit rollback includes any first-use DDL and all archive,
            # evidence and revision writes. The context manager sees no
            # transaction to commit; exceptions retain normal rollback.
            conn.rollback()
    return {**summary, "inserted": inserted, "unchanged": unchanged}
