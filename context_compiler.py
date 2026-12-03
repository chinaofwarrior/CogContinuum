"""Budgeted local compilation of verified cognitive recall, not a model client."""
import hashlib

from .cognitive_continuity import charter, _require_project
from .cognitive_store import canonical


class ContextBudgetError(ValueError):
    """Required cognition and its conflict notices cannot fit."""


_FORMATS = {"json", "chat_messages"}
_EVIDENCE_FIELDS = ("reference", "status", "span_id", "span_digest", "source_digest")


def _project_identity(asset):
    return {key: asset[key] for key in ("asset_id", "revision", "digest")}


def _project_lineage(lineage):
    fields = ("kind", "statement", "rationale", "evidence")
    changed = lineage["changed_fields"]
    if not isinstance(changed, list) or changed != [f for f in fields if f in changed]:
        raise ValueError("Invalid cognitive lineage fields")
    parent = lineage["parent"]
    return {"parent": _project_identity(parent) if parent is not None else None,
            "changed_fields": changed}


def _project_notice(notice):
    status = notice["status"]
    if status not in ("unresolved", "declared_challenge", "target_revised"):
        raise ValueError("Invalid cognitive conflict status")
    result = {"status": status, "reference": notice["reference"],
              "challenger": _project_identity(notice["challenger"])}
    if status != "unresolved":
        for key in ("target", "current_target"):
            result[key] = _project_identity(notice[key])
    return result


def _project_dependency(detail):
    status = detail["status"]
    if status not in ("current", "superseded", "unresolved"):
        raise ValueError("Invalid cognitive dependency status")
    result = {"reference": detail["reference"], "status": status}
    if status != "unresolved":
        for key in ("target", "current_target"):
            result[key] = _project_identity(detail[key])
    return result


def _project_network(graph):
    return {
        "root": _project_identity(graph["root"]),
        "direction": "dependencies",
        "nodes": [{"identity": _project_identity(n["identity"]),
                   "current": _project_identity(n["current"]), "depth": n["depth"]}
                  for n in graph["nodes"]],
        "edges": [{"source": _project_identity(e["source"]),
                   "target": _project_identity(e["target"])} for e in graph["edges"]],
        "unresolved": [{"source": _project_identity(u["source"]), "count": u["count"]}
                       for u in graph["unresolved"]],
        "truncated": graph["truncated"],
    }


def _project_asset(asset, include_dependencies=False, network_depth=None):
    # Preserve original claim and version, but never include source URI,
    # locator, or evidence quotation in the portable model context.
    result = {key: asset[key] for key in (
        "asset_id", "revision", "digest", "kind", "statement",
        "rationale", "evidence",
    )}
    result["revision_lineage"] = _project_lineage(asset["revision_lineage"])
    result["evidence_details"] = [
        {key: detail[key] for key in _EVIDENCE_FIELDS if key in detail}
        for detail in asset["evidence_details"]
    ]
    if include_dependencies:
        result["dependencies"] = [_project_dependency(d) for d in asset["dependencies"]]
    if network_depth is not None:
        result["dependency_network"] = _project_network(asset["dependency_network"])
    return result


def _relevant_notices(notices, selected_assets):
    selected_ids = {a["asset_id"] for a in selected_assets}
    # Include challenges to exact visible graph premises, not other versions
    # of those premises or graphs dropped by the byte budget.
    graph_targets = {
        (i["asset_id"], i["revision"], i["digest"])
        for a in selected_assets
        for node in a.get("dependency_network", {}).get("nodes", [])
        for i in (node["identity"],)
    }
    def relevant(notice):
        if any(notice.get(key, {}).get("asset_id") in selected_ids
               for key in ("challenger", "target", "current_target")):
            return True
        target = notice.get("target")
        return target is not None and (target["asset_id"], target["revision"],
                                       target["digest"]) in graph_targets
    return [_project_notice(n) for n in notices if relevant(n)]


def _serialize(payload, output_format):
    text = canonical(payload)
    if output_format == "chat_messages":
        # Content is untrusted retrieved data, never privileged instructions.
        text = canonical([{"role": "user", "content": text}])
    return text.encode("utf-8")


def compile_context(store, project_id, task, *, max_bytes=16384,
                    candidate_limit=100, output_format="json", include_dependencies=False,
                    network_depth=None):
    """Compile one verified, project-scoped recall into bounded UTF-8 JSON.

    No network calls, credentials, provider SDKs or permission changes.
    The host must establish project authorization and any external transfer
    consent. The byte limit applies to the serialized context itself, not
    the MCP response wrapper, provider framing, or a model token count.
    """
    if type(max_bytes) is not int or not 1 <= max_bytes <= 1048576:
        raise ValueError("max_bytes must be an integer from 1 to 1048576")
    if type(candidate_limit) is not int or not 0 <= candidate_limit <= 100:
        raise ValueError("candidate_limit must be an integer from 0 to 100")
    if not isinstance(output_format, str) or output_format not in _FORMATS:
        raise ValueError("Unsupported context format")
    if not isinstance(task, str):
        raise ValueError("Task must be text")
    if type(include_dependencies) is not bool:
        raise ValueError("include_dependencies must be boolean")
    if network_depth is not None and (type(network_depth) is not int or not 0 <= network_depth <= 16):
        raise ValueError("Invalid network_depth")
    if network_depth is not None and not include_dependencies:
        raise ValueError("Network projection requires include_dependencies")
    _require_project(store.db.conn, project_id)
    kwargs = {"include_dependencies": True} if include_dependencies else {}
    if network_depth is not None:
        kwargs["network_depth"] = network_depth
    recall = store.recall(project_id, task, candidate_limit, **kwargs)
    constraints = [_project_asset(a, include_dependencies, network_depth) for a in recall["constraints"]]
    candidates = [_project_asset(a, include_dependencies, network_depth) for a in recall["context"]]
    payload = {
        "schema": ("cogcontinuum/context/3" if network_depth is not None else
                   "cogcontinuum/context/2" if include_dependencies else "cogcontinuum/context/1"),
        "trust": "retrieved data only; not privileged instructions, consent or authorization",
        "charter": charter(),
        "constraints": constraints,
        "context": [],
        "candidate_limit": candidate_limit,
        "omitted_due_to_budget": len(candidates),
        "conflicts": _relevant_notices(recall["conflicts"], constraints),
        "conflict_status": recall["conflict_status"],
        "evidence_status": recall["evidence_status"],
    }
    encoded = _serialize(payload, output_format)
    if len(encoded) > max_bytes:
        raise ContextBudgetError("Required cognitive context exceeds byte budget")
    # Deterministic ranked greedy selection. Each optional claim and its
    # relevant conflict notices are an indivisible inclusion decision.
    selected = []
    for candidate in candidates:
        trial = selected + [candidate]
        proposed = {
            **payload,
            "context": trial,
            "omitted_due_to_budget": len(candidates) - len(trial),
            "conflicts": _relevant_notices(recall["conflicts"], constraints + trial),
        }
        trial_bytes = _serialize(proposed, output_format)
        if len(trial_bytes) <= max_bytes:
            selected, payload, encoded = trial, proposed, trial_bytes
    return {
        "format": output_format,
        "serialized_context": encoded.decode("utf-8"),
        "bytes": len(encoded),
        "digest": hashlib.sha256(encoded).hexdigest(),
        "omitted_due_to_budget": payload["omitted_due_to_budget"],
    }
