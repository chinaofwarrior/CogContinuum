"""Point-in-time action preflight for an independently authorized local host.

No dispatch, durable permission, network access or execution evidence. A
reviewed proposal is not a lease: the host must coordinate state changes
and actual effects separately.
"""
import hashlib
import json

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


def compile_action_context(store, project_id):
    """Fixed local profile: all constraints and exact responsibility bindings.

    Optional keyword recall cannot alter the action review scope. The host
    may not treat this as proof that all relevant knowledge was discovered.
    """
    _text(project_id, 128)
    return compile_context(
        store, project_id, "", candidate_limit=0, max_bytes=1048576,
        include_responsibility=True, include_dependencies=True,
        network_depth=16, include_review=True, verify_local_reviews=True)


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
                     authorized_scope, current_source_revision):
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
    context = compile_action_context(store, authorized_project_id)
    fresh = prepare_action(authorized_project_id, context, **action)
    if fresh["digest"] != digest:
        raise ValueError("Action cognitive context or responsibility changed")
    _require_structural_review(_payload(context))
    return {"status": "preflight_verified", "proposal_digest": digest,
            "action": fresh["proposal"]["action"],
            "semantic_validity": "not_assessed", "execution": "not_performed"}
