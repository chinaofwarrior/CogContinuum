"""Local structural cognition replay against an explicit, independent oracle.

This evaluates the actual context compiler, not model reasoning or behavior.
It makes no model calls, grants no permissions and performs no transfers.
The trusted caller must already be authorized to read the selected project.
"""
from dataclasses import dataclass
import hashlib
import json

from .cognitive_continuity import charter, digest
from .cognitive_store import CognitiveIntegrityError
from .context_compiler import ContextBudgetError, compile_context


# (asset_id, revision, digest); a conflict also binds its full revision identities.
@dataclass(frozen=True)
class ReplayCase:
    case_id: str
    task: str
    constraints: tuple
    relevant: tuple
    conflicts: tuple
    max_bytes: int = 16384
    candidate_limit: int = 100
    output_format: str = "json"
    expected_refusal: str | None = None
    # Optional independent oracle: ordered (asset identity, reference, status,
    # span ID, span digest, source digest) tuples, including unresolved refs.
    evidence: tuple | None = None


def _identity(asset):
    return asset["asset_id"], asset["revision"], asset["digest"]


def _conflict_key(notice):
    return (notice["status"], notice["reference"], _identity(notice["challenger"]),
            _identity(notice["target"]) if "target" in notice else None,
            _identity(notice["current_target"]) if "current_target" in notice else None)


def _asset_digest_matches(asset):
    payload = {key: asset[key] for key in ("kind", "statement", "rationale", "evidence")}
    return digest([asset["asset_id"], asset["revision"], payload]) == asset["digest"]


_EVIDENCE_KEYS = {"reference", "status", "span_id", "span_digest", "source_digest"}


def _evidence_key(asset, detail):
    return (_identity(asset), detail["reference"], detail["status"],
            detail.get("span_id"), detail.get("span_digest"), detail.get("source_digest"))


def _evidence_checks(assets, expected):
    # Validate the actual serialized context, not a second retrieval. No
    # quotation, URI, locator, or extra source metadata may cross this boundary.
    observed = []
    shape = True
    for asset in assets:
        details = asset.get("evidence_details")
        if not isinstance(details, list) or len(details) != len(asset["evidence"]):
            shape = False
            continue
        for ref, detail in zip(asset["evidence"], details):
            if not isinstance(detail, dict) or detail.get("reference") != ref:
                shape = False
                continue
            status = detail.get("status")
            if status == "registered_local_span":
                valid = (set(detail) == _EVIDENCE_KEYS
                         and detail["span_id"] == ref.removeprefix("steelprint:")
                         and all(isinstance(detail[k], str) and len(detail[k]) == 64
                                 and all(ch in "0123456789abcdef" for ch in detail[k])
                                 for k in ("span_digest", "source_digest")))
            else:
                valid = (status in ("unresolved", "integrity_mismatch")
                         and set(detail) == {"reference", "status"})
            if not valid:
                shape = False
                continue
            observed.append(_evidence_key(asset, detail))
    checks = {"evidence_projection": shape}
    if expected is not None:
        checks["evidence_exact"] = tuple(observed) == expected
    return checks


def _scores(expected, observed):
    hits = len(expected & observed)
    return {
        "precision": hits / len(observed) if observed else float(not expected),
        "recall": hits / len(expected) if expected else 1.0,
        "expected": len(expected),
        "observed": len(observed),
        "matched": hits,
    }


def _evaluate_case(store, project_id, case):
    kwargs = dict(max_bytes=case.max_bytes, candidate_limit=case.candidate_limit,
                  output_format=case.output_format)
    try:
        result = compile_context(store, project_id, case.task, **kwargs)
    except (ContextBudgetError, CognitiveIntegrityError) as exc:
        refusal = "budget" if isinstance(exc, ContextBudgetError) else "integrity"
        return {"case_id": case.case_id, "passed": refusal == case.expected_refusal,
                "refusal": refusal}
    if case.expected_refusal is not None:
        return {"case_id": case.case_id, "passed": False, "refusal": None}

    raw = result["serialized_context"].encode("utf-8")
    data = json.loads(raw)
    format_valid = result["format"] == case.output_format
    if case.output_format == "chat_messages":
        if (not isinstance(data, list) or len(data) != 1
                or set(data[0]) != {"role", "content"} or data[0]["role"] != "user"):
            return {"case_id": case.case_id, "passed": False,
                    "checks": {"unprivileged_format": False}}
        data = json.loads(data[0]["content"])
    required = data["constraints"]
    optional = data["context"]
    notices = data["conflicts"]
    observed_required = {_identity(a) for a in required}
    observed_optional = {_identity(a) for a in optional}
    observed_conflicts = {_conflict_key(n) for n in notices}
    expected_required = set(case.constraints)
    expected_optional = set(case.relevant)
    expected_conflicts = set(case.conflicts)
    all_assets = required + optional
    checks = {
        "constraints_exact": observed_required == expected_required,
        "context_exact": observed_optional == expected_optional,
        "conflicts_exact": observed_conflicts == expected_conflicts
                           and len(notices) == len(observed_conflicts),
        "unique_asset_ids": len({a["asset_id"] for a in all_assets}) == len(all_assets),
        "constraint_partition": all(a["kind"] == "constraint" for a in required)
                                and all(a["kind"] != "constraint" for a in optional),
        "asset_digests": all(_asset_digest_matches(a) for a in all_assets),
        "charter_exact": data["charter"] == charter(),
        "format_and_schema": format_valid and data["schema"] == "cogcontinuum/context/1",
        "byte_budget_and_digest": len(raw) == result["bytes"] <= case.max_bytes
                                  and hashlib.sha256(raw).hexdigest() == result["digest"],
        "deterministic": result == compile_context(store, project_id, case.task, **kwargs),
        **_evidence_checks(all_assets, case.evidence),
    }
    return {"case_id": case.case_id, "passed": all(checks.values()), "refusal": None,
            "checks": checks, "constraints": _scores(expected_required, observed_required),
            "context": _scores(expected_optional, observed_optional),
            "conflicts": _scores(expected_conflicts, observed_conflicts),
            "bytes": len(raw), "omitted_due_to_budget": result["omitted_due_to_budget"]}


def evaluate_replay(store, project_id, cases):
    """Return counts and checks only; never emit retrieved text or source IDs.

    Expected identities and conflicts must be specified independently of the
    compiler result. Unexpected operational exceptions propagate instead of
    being counted as successful refusals. Use a quiescent, authorized fixture.
    """
    cases = tuple(cases)
    if not cases or not all(isinstance(c, ReplayCase) for c in cases):
        raise ValueError("Nonempty ReplayCase sequence required")
    if any(not isinstance(c.case_id, str) or not c.case_id.strip()
           or c.expected_refusal not in (None, "budget", "integrity")
           or (c.evidence is not None and not isinstance(c.evidence, tuple)) for c in cases):
        raise ValueError("Invalid replay case")
    if len({c.case_id for c in cases}) != len(cases):
        raise ValueError("Duplicate replay case identity")
    results = [_evaluate_case(store, project_id, c) for c in cases]
    passed = sum(r["passed"] for r in results)
    return {"scope": "local_structural_compiler_only", "cases": len(results),
            "passed": passed, "failed": len(results) - passed, "results": results}
