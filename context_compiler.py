"""Budgeted local compilation of verified cognitive recall, not a model client."""
import hashlib

from .cognitive_continuity import charter, _require_project, recall_imported_historical_snapshot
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


_REVIEW_REASONS = ("superseded", "unresolved_dependency", "declared_challenge",
                   "evidence_integrity_mismatch", "historical_evidence_pin_conflict",
                   "unresolved_pinned_evidence",
                   "unresolved_other_evidence")
_REVIEW_COUNTS = ("registered_local_span", "unresolved", "integrity_mismatch")


def _project_review(review, graph):
    """Only disclose bounded structural signals; never arbitrary metadata."""
    def count(value):
        if type(value) is not int or value < 0:
            raise ValueError("Invalid dependency review count")
        return value

    if (review["semantic_validity"] != "not_assessed"
            or type(review["graph_truncated"]) is not bool
            or review["graph_truncated"] != graph["truncated"]
            or len(review["nodes"]) != len(graph["nodes"])):
        raise ValueError("Invalid dependency review")
    missing = {tuple(_project_identity(u["source"]).values()): u["count"]
               for u in graph["unresolved"]}
    nodes = []
    for item, node in zip(review["nodes"], graph["nodes"]):
        identity = _project_identity(item["identity"])
        if identity != node["identity"]:
            raise ValueError("Invalid review identity")
        unresolved = count(item["unresolved_dependencies"])
        challenges = count(item["challenge_count"])
        historical = count(item["historical_pin_conflicts"])
        pinned = {k: count(item["pinned_evidence"][k]) for k in _REVIEW_COUNTS}
        other = {k: count(item["other_evidence"][k]) for k in _REVIEW_COUNTS}
        reasons = [reason for reason, condition in zip(_REVIEW_REASONS, (
            identity != node["current"], unresolved, challenges,
            pinned["integrity_mismatch"] or other["integrity_mismatch"],
            historical, pinned["unresolved"], other["unresolved"])) if condition]
        if (item["reasons"] != reasons
                or unresolved != missing.get(tuple(identity.values()), 0)):
            raise ValueError("Invalid dependency review reasons")
        nodes.append({"identity": identity, "challenge_count": challenges,
                      "unresolved_dependencies": unresolved, "pinned_evidence": pinned,
                      "other_evidence": other, "historical_pin_conflicts": historical,
                      "reasons": reasons})
    status = ("review_required" if graph["truncated"] or any(n["reasons"] for n in nodes)
              else "no_structural_alert")
    if review["status"] != status:
        raise ValueError("Invalid dependency review status")
    return {"status": status, "graph_truncated": graph["truncated"],
            "nodes": nodes, "semantic_validity": "not_assessed"}


def _project_asset(asset, include_dependencies=False, network_depth=None, include_review=False):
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
        graph = _project_network(asset["dependency_network"])
        if include_review:
            graph["review"] = _project_review(asset["dependency_network"]["review"], graph)
        result["dependency_network"] = graph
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


def _project_historical_snapshots(store, project_id, digests, disclose):
    """Explicit, minimal projection of detached history, never active evidence."""
    if disclose is not True or not isinstance(digests, (list, tuple)) or not 1 <= len(digests) <= 16:
        raise ValueError("Explicit historical context disclosure and 1 to 16 digests required")
    if any(not isinstance(d, str) for d in digests) or len(set(digests)) != len(digests):
        raise ValueError("Invalid or duplicate historical context digest")
    projected = []
    for key in digests:
        item = recall_imported_historical_snapshot(store, project_id, key, disclose=True)
        p = item["payload"]
        projected.append({
            "snapshot_digest": key, "revision": p["revision"], "content": p["content"],
            "claim": p["claim"], "scope": "detached_history_not_active",
            "integrity": "verified_full_provenance", "semantic_validity": "not_assessed",
        })
    return projected


def compile_context(store, project_id, task, *, max_bytes=16384,
                    candidate_limit=100, output_format="json", include_dependencies=False,
                    network_depth=None, include_review=False, formal_refs=None,
                    verify_local_reviews=False, historical_digests=None,
                    disclose_history=False, include_responsibility=False, _conn=None):
    """Compile one verified, project-scoped recall into bounded UTF-8 JSON.

    No network calls, credentials, provider SDKs or permission changes.
    The host must establish project authorization and any external transfer
    consent. The byte limit applies to the serialized context itself, not
    the MCP response wrapper, provider framing, or a model token count.
    Opt-in verification rejects unverifiable existing local review receipts
    or unresolved cognitive links in all recalled roots' exact dependency
    closures before budgeting; no receipt content is exported.
    """
    # Responsibility contains private local host data. It is opt-in and not
    # exposed by the existing MCP or HTTP interfaces.
    if type(include_responsibility) is not bool:
        raise ValueError("include_responsibility must be boolean")
    if _conn is not None and (not include_responsibility or _conn is not store.db.conn
                              or not _conn.in_transaction):
        raise ValueError("Invalid local responsibility transaction")
    if include_responsibility and historical_digests is not None:
        raise ValueError("Responsibility context cannot mix detached historical snapshots")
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
    if type(include_review) is not bool:
        raise ValueError("include_review must be boolean")
    if include_review and network_depth is None:
        raise ValueError("Review requires network_depth")
    if type(verify_local_reviews) is not bool:
        raise ValueError("verify_local_reviews must be boolean")
    if type(disclose_history) is not bool or (historical_digests is None and disclose_history):
        raise ValueError("Explicit historical context selection required")
    _require_project(store.db.conn, project_id)
    historical = (None if historical_digests is None else
                  _project_historical_snapshots(store, project_id, historical_digests, disclose_history))
    kwargs = {"include_dependencies": True} if include_dependencies else {}
    if network_depth is not None:
        kwargs["network_depth"] = network_depth
    if include_review:
        kwargs["include_review"] = True
    if formal_refs is not None:
        kwargs["formal_refs"] = formal_refs
    if verify_local_reviews:
        kwargs["verify_local_reviews"] = True
    if include_responsibility:
        kwargs["include_responsibility"] = True
    if _conn is not None:
        kwargs["_conn"] = _conn
    recall = store.recall(project_id, task, candidate_limit, **kwargs)
    constraints = [_project_asset(a, include_dependencies, network_depth, include_review) for a in recall["constraints"]]
    candidates = [_project_asset(a, include_dependencies, network_depth, include_review) for a in recall["context"]]
    payload = {
        "schema": ("cogcontinuum/context/4" if include_review else
                   "cogcontinuum/context/3" if network_depth is not None else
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
    selected = []
    mandatory_ids = set()
    if include_responsibility:
        record = recall["responsibility"]
        refs = set(record["cognitive_refs"])
        def reference(a):
            return "cognitive:{asset_id}@{revision}:{digest}".format(**a)
        if not refs.issubset({reference(a) for a in constraints + candidates}):
            raise ValueError("Responsibility scope projection mismatch")
        mandatory_ids = {tuple(_project_identity(a).values())
                         for a in candidates if reference(a) in refs}
        selected = [a for a in candidates if tuple(_project_identity(a).values()) in mandatory_ids]
        payload.update(context=selected, omitted_due_to_budget=len(candidates) - len(selected),
                       conflicts=_relevant_notices(recall["conflicts"], constraints + selected))
    if formal_refs is not None:
        # The formal result and ALL its explicit premises are indivisible.
        # Never emit a proof whose premises were dropped by the byte budget.
        report = recall["formal_assessment"]
        formal_ids = {tuple(_project_identity(a).values()) for a in report["selected"]}
        if not formal_ids.issubset({tuple(_project_identity(a).values()) for a in candidates}):
            raise ValueError("Formal scope projection mismatch")
        selected = [a for a in candidates
                    if tuple(_project_identity(a).values()) in formal_ids | mandatory_ids]
        payload.update(base_schema=payload["schema"], schema="cogcontinuum/context/5",
                       formal_assessment=report, context=selected,
                       omitted_due_to_budget=len(candidates) - len(selected),
                       conflicts=_relevant_notices(recall["conflicts"], constraints + selected))
    if historical is not None:
        # Explicitly selected history is mandatory; never silently omit it.
        # It remains separate from current cognition and formal premises.
        payload.update(history_base_schema=payload["schema"], schema="cogcontinuum/context/6",
                       historical_snapshots=historical)
    if include_responsibility:
        # Only validated ledger fields, with no implicit action authorization.
        fields = ("sequence", "digest", "task_id", "goal", "next_action", "blockers",
                  "source_revision", "cognitive_refs", "constraint_refs", "supersession_reason",
                  "stale_cognitive_refs", "constraints_changed", "semantic_validity")
        payload.update(responsibility_base_schema=payload["schema"], schema="cogcontinuum/context/7",
                       responsibility={key: record[key] for key in fields})
    encoded = _serialize(payload, output_format)
    if len(encoded) > max_bytes:
        raise ContextBudgetError("Required cognitive context exceeds byte budget")
    # Deterministic ranked greedy selection. Each optional claim and its
    # relevant conflict notices are an indivisible inclusion decision.
    for candidate in candidates:
        if candidate in selected:
            continue
        # Preserve original ranking even when formal premises are mandatory.
        trial = [a for a in candidates if a in selected or a is candidate]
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
