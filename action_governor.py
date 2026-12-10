"""Local action preflight and durable single-use claim for a trusted host.

Claims serialize local admission, not external effects or permission. No
network access, actual dispatch or independent execution evidence is provided.
"""
import hashlib
import json
import re

from .cognitive_store import canonical
from .context_compiler import compile_context

_SCHEMA = "cogcontinuum/action-proposal/1"


def _text(value, limit):
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise ValueError("Invalid action identity or scope")
    return value


def _json_value(value, depth=0):
    if depth > 16:
        raise ValueError("Action arguments exceed nesting limit")
    if type(value) in (str, int, float, bool) or value is None:
        return
    if type(value) is list:
        for item in value:
            _json_value(item, depth + 1)
    elif type(value) is dict and all(type(k) is str for k in value):
        for item in value.values():
            _json_value(item, depth + 1)
    else:
        raise ValueError("Action proposal requires JSON values")


def _freeze(value):
    _json_value(value)
    try:
        raw = canonical(value).encode("utf-8")
    except (ValueError, UnicodeError, OverflowError):
        raise ValueError("Invalid action JSON") from None
    if len(raw) > 65536:
        raise ValueError("Action proposal exceeds byte limit")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def compile_action_context(store, project_id, *, _conn=None):
    """Fixed local profile: all constraints and exact responsibility bindings.

    Optional keyword recall cannot alter the action review scope. The host
    may not treat this as proof that all relevant knowledge was discovered.
    """
    _text(project_id, 128)
    kwargs = {} if _conn is None else {"_conn": _conn}
    return compile_context(
        store, project_id, "", candidate_limit=0, max_bytes=1048576,
        include_responsibility=True, include_dependencies=True,
        network_depth=16, include_review=True, verify_local_reviews=True, **kwargs)


def _payload(context):
    try:
        raw = context["serialized_context"].encode("utf-8")
        if (context["format"] != "json" or len(raw) > 1048576
                or context["bytes"] != len(raw)
                or context["digest"] != hashlib.sha256(raw).hexdigest()):
            raise ValueError("Invalid action context digest")
        data = json.loads(raw)
        if (canonical(data).encode("utf-8") != raw
                or data["schema"] != "cogcontinuum/context/7"
                or data["responsibility_base_schema"] != "cogcontinuum/context/4"
                or data["candidate_limit"] != 0 or data["omitted_due_to_budget"] != 0):
            raise ValueError("Invalid action context profile")
        return data
    except (KeyError, TypeError, AttributeError, UnicodeError, RecursionError):
        raise ValueError("Invalid action context") from None


def prepare_action(project_id, context, *, operation, resource, arguments):
    """Bind an untrusted proposal to the exact previously displayed context.

    The host must inspect the actual action and independently retain its
    digest before preflight. A caller-supplied digest alone grants nothing.
    """
    data = _payload(context)
    record = data["responsibility"]
    if type(arguments) is not dict:
        raise ValueError("Action arguments must be a JSON object")
    proposal, digest = _freeze({
        "schema": _SCHEMA, "project_id": _text(project_id, 128),
        "context_digest": context["digest"], "task_id": record["task_id"],
        "responsibility_digest": record["digest"],
        "source_revision": record["source_revision"],
        "action": {"operation": _text(operation, 128),
                   "resource": _text(resource, 2048), "arguments": arguments},
    })
    return {"proposal": proposal, "digest": digest}


def _require_structural_review(data):
    if any(n["status"] != "target_revised" for n in data["conflicts"]):
        raise ValueError("Current cognitive conflict requires resolution")
    for asset in data["constraints"] + data["context"]:
        review = asset["dependency_network"]["review"]
        # Ordinary external evidence and historical challenges are not
        # independently authenticated here. The explicit host review is
        # necessary even in the absence of structural alerts.
        if review["graph_truncated"] or any(
                set(node["reasons"]) - {"unresolved_other_evidence"}
                for node in review["nodes"]):
            raise ValueError("Cognitive dependency or evidence requires resolution")


def preflight_action(store, proposal, *, reviewed_digest, authorized_project_id,
                     authorized_scope, current_source_revision, _conn=None):
    """Revalidate an exact, independently host-reviewed action at one snapshot.

    authorized_scope is the exact (operation, resource) pair, not a wildcard.
    All keyword-only authority inputs must come from the trusted host, never
    the model. The source revision is host-attested, not verified against Git.
    No effect is executed, no authority is persisted, and no later freshness
    or single-use property is promised.
    """
    frozen, digest = _freeze(proposal)
    if type(reviewed_digest) is not str or reviewed_digest != digest:
        raise ValueError("Action differs from host-reviewed proposal")
    if type(frozen) is not dict or set(frozen) != {
            "schema", "project_id", "context_digest", "task_id",
            "responsibility_digest", "source_revision", "action"}:
        raise ValueError("Invalid action proposal fields")
    if (frozen["schema"] != _SCHEMA
            or frozen["project_id"] != _text(authorized_project_id, 128)):
        raise ValueError("Action project is not authorized")
    action = frozen["action"]
    if type(action) is not dict or set(action) != {"operation", "resource", "arguments"}:
        raise ValueError("Invalid action fields")
    if (type(authorized_scope) not in (tuple, list) or len(authorized_scope) != 2
            or tuple(authorized_scope) != (_text(action["operation"], 128),
                                           _text(action["resource"], 2048))):
        raise ValueError("Action scope is not authorized")
    if frozen["source_revision"] != current_source_revision:
        raise ValueError("Action source revision changed")
    context = compile_action_context(store, authorized_project_id, **(
        {} if _conn is None else {"_conn": _conn}))
    fresh = prepare_action(authorized_project_id, context, **action)
    if fresh["digest"] != digest:
        raise ValueError("Action cognitive context or responsibility changed")
    _require_structural_review(_payload(context))
    return {"status": "preflight_verified", "proposal_digest": digest,
            "action": fresh["proposal"]["action"],
            "semantic_validity": "not_assessed", "execution": "not_performed"}


def _claim_schema(conn):
    # No proposal body, arguments, retrieved cognition, credentials or report
    # contents are persisted by the claim ledger.
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_action_claims (
        epoch INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        proposal_digest TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        disposition TEXT CHECK(disposition IN ('host_reported_effect',
                                               'host_reported_no_effect')),
        report_digest TEXT,
        CHECK((disposition IS NULL AND report_digest IS NULL) OR
              (disposition IS NOT NULL AND report_digest IS NOT NULL)),
        UNIQUE(project_id, proposal_digest))""")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS cognitive_action_claim_active
        ON cognitive_action_claims(project_id) WHERE disposition IS NULL""")


def _claim_conn(store):
    conn = store.db.conn
    if conn.in_transaction:
        raise ValueError("Action claim requires its own transaction")
    return conn


def _digest_text(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Exact action or report digest required")
    return value


def _claim_row(conn, project_id, digest):
    row = conn.execute(
        "SELECT epoch,proposal_digest,owner_id,disposition,report_digest "
        "FROM cognitive_action_claims WHERE project_id=? AND proposal_digest=?",
        (project_id, digest)).fetchone()
    return None if row is None else dict(row)


def claim_action(store, proposal, *, reviewed_digest, authorized_project_id,
                 authorized_scope, current_source_revision, owner_id):
    """Atomically revalidate and consume a reviewed proposal once locally.

    Every authority input and owner identity must originate in the trusted
    host. The epoch is a local sequence, not an authentication credential.
    One unresolved claim per project survives restart; there is no TTL or
    automatic takeover. A fresh claim does not establish external freshness:
    the host must coordinate actual dispatch and downstream fencing itself.
    """
    owner_id = _text(owner_id, 128)
    project_id = _text(authorized_project_id, 128)
    digest = _digest_text(reviewed_digest)
    conn = _claim_conn(store)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        checked = preflight_action(
            store, proposal, reviewed_digest=digest,
            authorized_project_id=project_id, authorized_scope=authorized_scope,
            current_source_revision=current_source_revision, _conn=conn)
        _claim_schema(conn)
        if _claim_row(conn, project_id, digest) is not None:
            raise ValueError("Action proposal already consumed")
        if conn.execute("SELECT 1 FROM cognitive_action_claims "
                        "WHERE project_id=? AND disposition IS NULL",
                        (project_id,)).fetchone() is not None:
            raise ValueError("Unresolved action claim requires reconciliation")
        conn.execute("INSERT INTO cognitive_action_claims "
                     "(project_id,proposal_digest,owner_id) VALUES (?,?,?)",
                     (project_id, digest, owner_id))
        row = _claim_row(conn, project_id, digest)
        return dict(row, status="claimed_unresolved", action=checked["action"],
                    execution="not_performed", semantic_validity="not_assessed")


def read_action_claim(store, *, authorized_project_id, reviewed_digest=None):
    """Recover local metadata; omit digest to discover the unresolved claim.

    The caller establishes project authority. No action arguments or retry
    authorization are returned.
    """
    project_id = _text(authorized_project_id, 128)
    digest = None if reviewed_digest is None else _digest_text(reviewed_digest)
    conn = _claim_conn(store)
    with conn:
        conn.execute("BEGIN")
        _claim_schema(conn)
        if digest is None:
            row = conn.execute(
                "SELECT epoch,proposal_digest,owner_id,disposition,report_digest "
                "FROM cognitive_action_claims WHERE project_id=? AND disposition IS NULL",
                (project_id,)).fetchone()
            return None if row is None else dict(row)
        return _claim_row(conn, project_id, digest)


def reconcile_action_claim(store, *, authorized_project_id, reviewed_digest,
                           owner_id, epoch, disposition, report_digest):
    """Record an independently reviewed host report, not verified effect proof.

    The trusted host must establish owner authority and verify that no old
    executor can still dispatch before resolving. Unknown outcomes MUST stay
    unresolved; do not infer non-execution from a timeout or process crash.
    A terminal claim remains consumed even when the host reports no effect.
    """
    project_id = _text(authorized_project_id, 128)
    digest = _digest_text(reviewed_digest)
    owner_id = _text(owner_id, 128)
    report_digest = _digest_text(report_digest)
    if type(epoch) is not int or not 1 <= epoch <= 2**63 - 1:
        raise ValueError("Invalid action claim epoch")
    if disposition not in ("host_reported_effect", "host_reported_no_effect"):
        raise ValueError("Unknown outcome must remain unresolved")
    conn = _claim_conn(store)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _claim_schema(conn)
        changed = conn.execute(
            "UPDATE cognitive_action_claims SET disposition=?,report_digest=? "
            "WHERE project_id=? AND proposal_digest=? AND owner_id=? "
            "AND epoch=? AND disposition IS NULL",
            (disposition, report_digest, project_id, digest, owner_id, epoch))
        if changed.rowcount != 1:
            raise ValueError("No matching unresolved owned action claim")
        return _claim_row(conn, project_id, digest)
