"""Versioned, project-scoped cognitive assets. No network or model dependency."""
import hashlib
import hmac
import json
import re
import unicodedata

from .steelprint import _valid_local_span

KINDS = {"principle", "method", "mental_model", "decision", "failure", "counterexample", "constraint"}

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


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


class CognitiveIntegrityError(ValueError):
    """Stored cognitive history failed integrity checks."""


def _verified_history(conn, project_id, asset_id=None, *, revision_index=None):
    """Verify a project's selected histories before returning any cognition.

    A corrupt constraint must not silently disappear or fall back to an
    older revision. Hashes detect inconsistency, not malicious re-signing.
    """
    sql = ("SELECT asset_id,revision,payload,digest FROM cognitive_revisions "
           "WHERE project_id=?")
    params = (project_id,)
    if asset_id is not None:
        sql += " AND asset_id=?"
        params += (asset_id,)
    rows = conn.execute(sql + " ORDER BY asset_id,revision", params)
    latest = {}
    for row in rows:
        try:
            key, rev = row["asset_id"], row["revision"]
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", key):
                raise ValueError("Invalid identity")
            prior = latest.get(key)
            if type(rev) is not int or rev != (prior["revision"] if prior else 0) + 1:
                raise ValueError("Invalid revision sequence")
            payload = json.loads(row["payload"])
            _validate_asset_payload(payload)
            if canonical(payload) != row["payload"]:
                raise ValueError("Noncanonical payload")
            expected = hashlib.sha256(canonical([key, rev, payload]).encode("utf-8")).hexdigest()
            if not isinstance(row["digest"], str) or not hmac.compare_digest(expected, row["digest"]):
                raise ValueError("Invalid digest")
            latest[key] = dict(asset_id=key, revision=rev, digest=row["digest"], **payload)
            if revision_index is not None:
                revision_index[(key, rev)] = latest[key]
        except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
            raise CognitiveIntegrityError("Cognitive history integrity check failed") from None
    return latest


# Lexical matching is deliberately deterministic and local. It is not an
# embedding model or a claim of semantic equivalence.
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_STOP = frozenset("a an the and or of to for in on is are be with by this that".split())


def _normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _terms(text):
    normalized = _normalize(text)
    terms = set()
    for run in _CJK.findall(normalized):
        if len(run) == 1:
            terms.add(run)
        else:
            terms.update(run[i:i + 2] for i in range(len(run) - 1))
    remaining = _CJK.sub(" ", normalized)
    terms.update(t for t in re.findall(r"[^\W_]+", remaining) if t not in _STOP)
    return terms


def _rank(asset, task, query_terms):
    exact_id = asset["asset_id"] == task.strip()
    if not query_terms and not exact_id:
        return None
    identity = _terms(asset["asset_id"])
    statement = _terms(asset["statement"])
    rationale = _terms(asset["rationale"])
    matched = query_terms & (identity | statement | rationale)
    if not matched and not exact_id:
        return None
    # Query coverage precedes field weighting. Neither JSON keys, digest,
    # kind, nor unrelated evidence identifiers participate in ranking.
    weight = sum(4 if t in identity else 3 if t in statement else 1 for t in matched)
    return (int(exact_id), len(matched), weight)


# Pin both digests inside the existing revision-hashed evidence string.
# Older plain IDs and steelprint:ID references retain their original meaning.
_PINNED_SPAN = re.compile(r"steelprint:([A-Za-z0-9_.-]{1,128})@([0-9a-f]{64}):([0-9a-f]{64})")
_PLAIN_SPAN = re.compile(r"(?:steelprint:)?([A-Za-z0-9_.-]{1,128})")


def _span_reference(ref):
    pinned = _PINNED_SPAN.fullmatch(ref)
    if pinned:
        return pinned.groups()
    plain = _PLAIN_SPAN.fullmatch(ref)
    return (plain.group(1), None, None) if plain else (None, None, None)


def _review_evidence_identity(row):
    """Private commitment to the exact reviewed provenance, not source authenticity."""
    fields = ("id", "content_hash", "source_id", "uri", "version",
              "source_content_hash", "locator", "page_number", "paragraph_number",
              "section_title", "line_start", "line_end", "char_start", "char_end")
    return hashlib.sha256(canonical([
        "cogcontinuum/review-evidence/1", [row[key] for key in fields]
    ]).encode("utf-8")).hexdigest()


def _resolve_evidence(conn, project_id, refs, *, include_identity=False):
    """Resolve exact span IDs locally, never across project boundaries.

    A matching span with an intact stored quote is registered evidence, not
    independent source authentication or proof that it entails a statement.
    Missing, foreign and non-ID references intentionally look identical.
    """
    results = []
    for ref in refs:
        span_id, expected_span, expected_source = _span_reference(ref)
        row = conn.execute(
            """SELECT e.id, e.quoted_text, e.content_hash, e.locator,
                      e.page_number, e.paragraph_number, e.section_title,
                      e.line_start, e.line_end, e.char_start, e.char_end,
                      s.id AS source_id, s.uri, s.version,
                      s.content_hash AS source_content_hash
               FROM evidence_spans e
               JOIN provenance_sources s ON s.id=e.source_id
               WHERE e.id=? AND s.project_id=?""", (span_id, project_id)
        ).fetchone()
        if row is None:
            results.append({"reference": ref, "status": "unresolved"})
            continue
        # Reuse the Steelprint consumer's structural checks; coordinates are
        # validated locally, not added to the recall/context disclosure.
        if (not _valid_local_span(row, row["content_hash"])
                or (expected_span is not None
                    and (row["content_hash"] != expected_span
                         or row["source_content_hash"] != expected_source))):
            results.append({"reference": ref, "status": "integrity_mismatch"})
            continue
        results.append({"reference": ref, "status": "registered_local_span",
                        "span_id": row["id"], "source_id": row["source_id"],
                        "uri": row["uri"], "version": row["version"],
                        "locator": row["locator"], "quoted_text": row["quoted_text"],
                        "span_digest": row["content_hash"],
                        "source_digest": row["source_content_hash"]})
        if include_identity:
            results[-1]["identity_digest"] = _review_evidence_identity(row)
    return results


def _receipt_current_evidence(conn, project_id, receipt, *, scope):
    """Compare approved commitments with local evidence; do not grant review authority."""
    counts = dict(verified_full_provenance=0, verified_legacy_digests=0,
                  unresolved=0, integrity_mismatch=0)
    for review in receipt["reviews"]:
        for challenge in review["challenges"]:
            for approved in challenge["reviewed_evidence"]:
                actual = _resolve_evidence(
                    conn, project_id, [approved["reference"]],
                    include_identity=True)[0]
                status = actual["status"]
                if status == "registered_local_span":
                    if any(not hmac.compare_digest(actual[k], approved[k])
                           for k in ("span_digest", "source_digest")):
                        status = "integrity_mismatch"
                    elif "identity_digest" not in approved:
                        status = "verified_legacy_digests"
                    elif hmac.compare_digest(actual["identity_digest"],
                                             approved["identity_digest"]):
                        status = "verified_full_provenance"
                    else:
                        status = "integrity_mismatch"
                counts[status] += 1
    return {
        "scope": scope,
        "counts": counts,
        "status": ("integrity_mismatch" if counts["integrity_mismatch"]
                   else "unresolved" if counts["unresolved"]
                   else "legacy_digests_only" if counts["verified_legacy_digests"]
                   else "verified_full_provenance"),
        "semantic_validity": "not_assessed",
    }


def _historical_pin_conflicts(revisions, reviewed_pairs):
    """Return touched IDs whose immutable historical digest pairs disagree."""
    conflicts = set()
    for asset in revisions.values():
        for ref in asset["evidence"]:
            span_id, span_digest, source_digest = _span_reference(ref)
            if (span_digest is not None and span_id in reviewed_pairs
                    and reviewed_pairs[span_id] != (span_digest, source_digest)):
                conflicts.add(span_id)
    return conflicts


# A counterexample may explicitly challenge an exact cognitive revision.
# These links are declarations, not verified semantic contradictions.
_COGNITIVE_REF = re.compile(r"cognitive:([A-Za-z0-9_.-]{1,128})@([1-9][0-9]{0,18}):([0-9a-f]{64})")


def _revision_identity(asset):
    return {key: asset[key] for key in ("asset_id", "revision", "digest")}


def _resolve_cognitive_reference(ref, revision_index):
    if not isinstance(ref, str):
        return None
    match = _COGNITIVE_REF.fullmatch(ref)
    if not match:
        return None
    key, revision, expected = match.groups()
    candidate = revision_index.get((key, int(revision)))
    if candidate is not None and hmac.compare_digest(candidate["digest"], expected):
        return candidate
    return None


def _direct_dependencies(asset, revision_index, latest):
    """Project exact declared links from an already verified snapshot."""
    dependencies = []
    for ref in asset["evidence"]:
        if not ref.startswith("cognitive:"):
            continue
        target = _resolve_cognitive_reference(ref, revision_index)
        detail = {"reference": ref, "status": "unresolved"}
        if target is not None and _revision_identity(target) != _revision_identity(asset):
            current = latest[target["asset_id"]]
            detail.update(
                status=("current" if target["revision"] == current["revision"]
                        else "superseded"),
                target=_revision_identity(target),
                current_target=_revision_identity(current),
            )
        dependencies.append(detail)
    return dependencies


def _declared_conflicts(assets, revision_index, selected_ids, selected_revisions=()):
    """Expose relevant explicit challenges without overriding any cognition.

    Check exact historical revision and digest in the same project. A challenge
    to a superseded revision remains visible for review, never automatically
    applies to its successor. Unselected challengers disclose only identity.
    """
    latest = {asset["asset_id"]: asset for asset in assets}
    notices = []
    for challenger in sorted(assets, key=lambda a: a["asset_id"]):
        if challenger["kind"] != "counterexample":
            continue
        for ref in sorted(set(challenger["evidence"])):
            if not ref.startswith("cognitive:"):
                continue
            target = _resolve_cognitive_reference(ref, revision_index)
            if target is not None and target["asset_id"] == challenger["asset_id"]:
                target = None
            if target is None:
                if challenger["asset_id"] in selected_ids:
                    notices.append({"challenger": _revision_identity(challenger),
                                    "reference": ref, "status": "unresolved"})
                continue
            if (not ({target["asset_id"], challenger["asset_id"]} & selected_ids)
                    and (target["asset_id"], target["revision"], target["digest"]) not in selected_revisions):
                continue
            current = latest[target["asset_id"]]
            notices.append({"challenger": _revision_identity(challenger),
                            "target": _revision_identity(target),
                            "current_target": _revision_identity(current),
                            "status": ("declared_challenge" if target["revision"] == current["revision"]
                                       else "target_revised"),
                            "reference": ref})
    return notices


def _lineage(asset, revision_index):
    prior = revision_index.get((asset["asset_id"], asset["revision"] - 1))
    fields = ("kind", "statement", "rationale", "evidence")
    return {"parent": _revision_identity(prior) if prior else None,
            "changed_fields": [field for field in fields if prior is None or prior[field] != asset[field]]}


def _dependency_network(root, index, latest, direction, max_depth, max_nodes, max_edges):
    """Traverse one already verified project snapshot."""
    def key(asset):
        return (asset["asset_id"], asset["revision"])

    def links(asset):
        resolved = set()
        missing = 0
        for ref in set(asset["evidence"]):
            if not ref.startswith("cognitive:"):
                continue
            target = _resolve_cognitive_reference(ref, index)
            if target is None or key(target) == key(asset):
                missing += 1
            else:
                resolved.add(key(target))
        return sorted(resolved), missing

    # Reverse traversal includes historical declaring revisions, so
    # dependencies through an older intermediate node remain visible.
    reverse = {}
    if direction == "dependents":
        for source_key, asset in index.items():
            targets, _ = links(asset)
            for target_key in targets:
                reverse.setdefault(target_key, []).append(source_key)

    root_key = key(root)
    queue = [(root_key, 0)]
    seen = {root_key}
    edges = []
    edge_keys = set()
    unresolved = []
    truncated = False
    for node_key, depth in queue:
        if direction == "dependencies":
            neighbors, missing = links(index[node_key])
            if missing:
                unresolved.append({"source": _revision_identity(index[node_key]),
                                   "count": missing})
        else:
            neighbors = sorted(reverse.get(node_key, ()))
        for neighbor in neighbors:
            pair = ((node_key, neighbor) if direction == "dependencies"
                    else (neighbor, node_key))
            if pair in edge_keys:
                continue
            if depth >= max_depth or len(edges) >= max_edges:
                truncated = True
                continue
            if neighbor not in seen:
                if len(seen) >= max_nodes:
                    truncated = True
                    continue
                seen.add(neighbor)
                queue.append((neighbor, depth + 1))
            edge_keys.add(pair)
            source, target = (index[k] for k in pair)
            edges.append({"source": _revision_identity(source),
                          "target": _revision_identity(target)})

    return {"root": _revision_identity(root), "direction": direction,
            "nodes": [
                {"identity": _revision_identity(index[k]),
                 "current": _revision_identity(latest[k[0]]),
                 "depth": depth}
                for k, depth in queue
            ],
            "edges": edges, "unresolved": unresolved,
            "truncated": truncated}


def _dependency_review(conn, project_id, graph, index, latest):
    """Structural review of visible exact revisions, not a truth judgment."""
    def key(identity):
        return (identity["asset_id"], identity["revision"], identity["digest"])

    targets = {key(node["identity"]) for node in graph["nodes"]}
    counts = {}
    for notice in _declared_conflicts(list(latest.values()), index, set(), targets):
        target = key(notice["target"])
        counts[target] = counts.get(target, 0) + 1
    missing = {key(item["source"]): item["count"] for item in graph["unresolved"]}
    # Index immutable pins from the whole verified project history. A legacy
    # disagreement remains a structural alert even if its quote is absent.
    history_pins = {}
    for revision in index.values():
        for ref in revision["evidence"]:
            span_id, span_digest, source_digest = _span_reference(ref)
            if span_digest is not None:
                history_pins.setdefault(span_id, set()).add((span_digest, source_digest))
    reviews = []
    for node in graph["nodes"]:
        identity = node["identity"]
        asset = index[(identity["asset_id"], identity["revision"])]
        pinned = {"registered_local_span": 0, "unresolved": 0, "integrity_mismatch": 0}
        other = dict(pinned)
        refs = sorted({ref for ref in asset["evidence"] if not ref.startswith("cognitive:")})
        conflicts = set()
        for detail in _resolve_evidence(conn, project_id, refs):
            span_id, span_digest, _ = _span_reference(detail["reference"])
            bucket = pinned if span_digest is not None else other
            bucket[detail["status"]] += 1
            known = history_pins.get(span_id, set())
            if (len(known) > 1 or (known and detail["status"] == "registered_local_span"
                                  and (detail["span_digest"], detail["source_digest"]) not in known)):
                conflicts.add(span_id)
        challenges = counts.get(key(identity), 0)
        unresolved = missing.get(key(identity), 0)
        reasons = []
        if identity != node["current"]:
            reasons.append("superseded")
        if unresolved:
            reasons.append("unresolved_dependency")
        if challenges:
            reasons.append("declared_challenge")
        if pinned["integrity_mismatch"] or other["integrity_mismatch"]:
            reasons.append("evidence_integrity_mismatch")
        if conflicts:
            reasons.append("historical_evidence_pin_conflict")
        if pinned["unresolved"]:
            reasons.append("unresolved_pinned_evidence")
        if other["unresolved"]:
            reasons.append("unresolved_other_evidence")
        reviews.append({"identity": identity, "challenge_count": challenges,
                        "unresolved_dependencies": unresolved, "pinned_evidence": pinned,
                        "other_evidence": other, "historical_pin_conflicts": len(conflicts),
                        "reasons": reasons})
    return {"status": ("review_required" if graph["truncated"] or any(r["reasons"] for r in reviews)
                       else "no_structural_alert"),
            "graph_truncated": graph["truncated"], "nodes": reviews,
            "semantic_validity": "not_assessed"}


def _review_dependents(conn, project_id, graph, index, latest):
    """Review outgoing unresolved links on the visible reverse traversal."""
    for node in graph["nodes"]:
        identity = node["identity"]
        asset = index[(identity["asset_id"], identity["revision"])]
        missing = {d["reference"] for d in _direct_dependencies(asset, index, latest)
                   if d["status"] == "unresolved"}
        if missing:
            graph["unresolved"].append({"source": identity, "count": len(missing)})
    graph["review"] = _dependency_review(conn, project_id, graph, index, latest)


def _eligible_review_spans(conn, project_id, asset, revisions, *, bind_evidence_identity=False):
    """Resolve only digest-valid, historically consistent declared spans."""
    refs = sorted({ref for ref in asset["evidence"]
                   if _span_reference(ref)[0] is not None})
    details = _resolve_evidence(conn, project_id, refs, include_identity=bind_evidence_identity)
    # Only SHA-256 identities accepted by the existing writer qualify.
    candidates = {}
    for detail in details:
        if (detail["status"] == "registered_local_span"
                and all(isinstance(detail[k], str)
                        and re.fullmatch(r"[0-9a-f]{64}", detail[k])
                        for k in ("span_digest", "source_digest"))):
            candidates.setdefault(detail["span_id"], detail)
    pairs = {key: (d["span_digest"], d["source_digest"])
             for key, d in candidates.items()}
    conflicts = _historical_pin_conflicts(revisions, pairs)
    fields = ("reference", "span_digest", "source_digest")
    if bind_evidence_identity:
        fields += ("identity_digest",)
    return [
        {k: d[k] for k in fields}
        for key, d in sorted(candidates.items()) if key not in conflicts
    ]


def _joint_evidence_groups(target, target_evidence, reviews):
    """Group identical source content, not statistical or semantic support."""
    groups = {}
    def group(evidence):
        return groups.setdefault(evidence["source_digest"], {
            "source_digest": evidence["source_digest"],
            "target_span_ids": set(), "challenge_uses": {}})

    for evidence in target_evidence:
        group(evidence)["target_span_ids"].add(_span_reference(evidence["reference"])[0])
    for review in reviews:
        identity = review["challenger"]
        key = (identity["asset_id"], identity["revision"], identity["digest"])
        for evidence in review["eligible_evidence"]:
            uses = group(evidence)["challenge_uses"]
            uses.setdefault(key, set()).add(_span_reference(evidence["reference"])[0])
    output = []
    for source_digest, entry in sorted(groups.items()):
        uses = [{"challenger": dict(zip(("asset_id", "revision", "digest"), key)),
                 "span_ids": sorted(spans)}
                for key, spans in sorted(entry["challenge_uses"].items())]
        output.append({"source_digest": source_digest,
                       "target_span_ids": sorted(entry["target_span_ids"]),
                       "challenge_uses": uses})
    return {"target": _revision_identity(target), "sources": output}


def _prepare_counterexample_review(conn, project_id, target_ref, challenger_ref, revisions, current,
                                   *, bind_evidence_identity=False):
    """Shared structural preflight in the caller's verified snapshot."""
    target = _resolve_cognitive_reference(target_ref, revisions)
    challenger = _resolve_cognitive_reference(challenger_ref, revisions)
    if (target is None or challenger is None
            or target["asset_id"] == challenger["asset_id"]
            or target != current[target["asset_id"]]
            or challenger != current[challenger["asset_id"]]
            or challenger["kind"] != "counterexample"
            or target_ref not in challenger["evidence"]):
        return None
    result = {"target": _revision_identity(target),
              "challenger": _revision_identity(challenger),
              "eligible_evidence": [], "semantic_validity": "not_assessed"}
    if target["kind"] == "constraint":
        return {**result, "status": "constraint_requires_separate_revision"}
    result["eligible_evidence"] = _eligible_review_spans(
        conn, project_id, challenger, revisions, bind_evidence_identity=bind_evidence_identity)
    result["status"] = ("review_available" if result["eligible_evidence"]
                        else "no_eligible_evidence")
    return result


# Explicit opt-in formal fragment; never infer a proposition from free text.
# Ground predicates have one to three ordered constant arguments.
# Legacy rules are ground-only; variable targets require witnessed counterexamples.
_LOGIC_LITERAL = re.compile(r"!?[A-Za-z][A-Za-z0-9_.-]{0,63}(?:\([A-Za-z0-9_][A-Za-z0-9_.-]{0,63}(?:,[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}){0,2}\))?")


_VARIABLE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")
_VARIABLE_TERM = r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}|\?[A-Za-z][A-Za-z0-9_]{0,31})"
_VARIABLE_LITERAL = re.compile(
    r"!?[A-Za-z][A-Za-z0-9_.-]{0,63}(?:\(" + _VARIABLE_TERM
    + r"(?:," + _VARIABLE_TERM + r"){0,2}\))?")
_VARIABLE_MATCH_LIMIT = 100_000
_VARIABLE_FACT_LIMIT = 4096


def _variables(literal):
    return set(re.findall(r"\?([A-Za-z][A-Za-z0-9_]{0,31})", literal))


def _formal_rule(statement, *, allow_variables=False):
    if not statement.startswith("logic:") or len(statement) > 4096:
        return None
    try:
        rule = json.loads(statement[6:])
        # Canonical encoding rejects duplicate keys and ambiguous encodings.
        if statement != "logic:" + canonical(rule):
            return None
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(rule, dict):
        return None
    variable = allow_variables and set(rule) == {"if", "then", "vars"}
    if not variable and set(rule) != {"if", "then"}:
        return None
    literal_pattern = _VARIABLE_LITERAL if variable else _LOGIC_LITERAL
    if (not isinstance(rule["if"], list) or len(rule["if"]) > 16
            or not all(isinstance(x, str) and literal_pattern.fullmatch(x)
                       for x in rule["if"] + [rule["then"]])
            or len(set(rule["if"])) != len(rule["if"])):
        return None
    if variable:
        names = rule["vars"]
        if (not isinstance(names, list) or not 1 <= len(names) <= 3
                or not all(isinstance(n, str) and _VARIABLE_NAME.fullmatch(n) for n in names)
                or names != sorted(set(names))):
            return None
        bound = set().union(*(_variables(p) for p in rule["if"]))
        # Every declared variable must be bound in an explicit premise;
        # no fresh entity generation or implicit universal facts.
        if bound != set(names) or not _variables(rule["then"]) <= bound:
            return None
    return tuple(sorted(rule["if"])), rule["then"]



def propose_formal_statement(text):
    """Translate a bounded controlled-English assertion into a reviewable rule.

    This is a pure syntax conversion, not an entailment or consent check.
    No storage, evidence discovery, network request or write authorization.
    Predicates, constants and variables retain their exact spelling.
    """
    if (not isinstance(text, str) or not 1 <= len(text) <= 4096
            or not text.isascii() or not text.endswith(".")
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)):
        raise ValueError("Unsupported controlled statement")
    body = text[:-1]
    if body.startswith("Assert "):
        premises, conclusion = [], body[7:]
    elif body.startswith("If ") and body.count(", then ") == 1:
        conditions, conclusion = body[3:].split(", then ")
        premises = conditions.split(" and ")
    else:
        raise ValueError("Unsupported controlled statement")

    def literal(value):
        if value.startswith("not "):
            value = "!" + value[4:]
        elif value.startswith("!"):
            raise ValueError("Unsupported controlled literal")
        if _VARIABLE_LITERAL.fullmatch(value) is None:
            raise ValueError("Unsupported controlled literal")
        return value

    premises = [literal(p) for p in premises]
    conclusion = literal(conclusion)
    names = set().union(*(_variables(p) for p in premises), _variables(conclusion))
    rule = {"if": sorted(premises), "then": conclusion}
    if names:
        rule["vars"] = sorted(names)
    statement = "logic:" + canonical(rule)
    if _formal_rule(statement, allow_variables=True) is None:
        raise ValueError("Unsupported controlled rule")
    return {"statement": statement, "scope": "syntax_proposal_only",
            "semantic_validity": "not_assessed"}


def _literal_parts(literal):
    head, separator, arguments = literal.partition("(")
    return head, tuple(arguments[:-1].split(",")) if separator else ()


def _variable_instances(premises, conclusion, derived, fact_index, charge):
    """Join signed ground premises using shared, ordered variable bindings."""
    matches = [({}, set())]
    # The index is updated only after this rule's instances have been built.
    # Cache sorted buckets per rule to preserve deterministic proof selection.
    buckets = {}
    for premise in premises:
        if not _variables(premise):
            if premise not in derived:
                return []
            matches = [(env, proof | derived[premise]) for env, proof in matches]
            continue
        head, args = _literal_parts(premise)
        key = (head, len(args))
        if key not in buckets:
            buckets[key] = sorted(fact_index.get(key, ()))
        joined = []
        for env, proof in matches:
            for fact, values in buckets[key]:
                charge()
                binding = dict(env)
                for term, value in zip(args, values):
                    if term.startswith("?"):
                        if binding.setdefault(term[1:], value) != value:
                            break
                    elif term != value:
                        break
                else:
                    joined.append((binding, proof | derived[fact]))
        matches = joined
        if not matches:
            return []
    return [(re.sub(r"\?([A-Za-z][A-Za-z0-9_]{0,31})",
                    lambda match: env[match[1]], conclusion), proof)
            for env, proof in matches]


def _formal_closure(rules, *, include_literals=False, include_witnesses=False,
                    direct_origins=None, direct_probe=None, excluded_literals=()):
    """Forward chaining over explicitly signed literals; no explosion.

    A direct probe returns one finite witness for (rule identity, literal),
    withholding that literal from the closure to exclude self-support.
    Optional excluded literals cannot enter or be returned by that closure.
    This supports conservative evaluation without changing normal inference.
    """
    excluded_literals = frozenset(excluded_literals)
    derived = {}
    variable_rules = any(any("?" in p for p in premises) for _, premises, _ in rules)
    # Index by signed predicate and arity; unrelated facts cannot consume
    # variable-match budget. Ground-only closures need no index.
    fact_index = {}
    work = 0

    def charge():
        nonlocal work
        work += 1
        if work > _VARIABLE_MATCH_LIMIT:
            raise ValueError("Formal variable inference budget exceeded")

    while True:
        changed = False
        for identity, premises, conclusion in rules:
            if any("?" in p for p in premises):
                instances = _variable_instances(
                    premises, conclusion, derived, fact_index, charge)
            else:
                if conclusion in derived or not all(p in derived for p in premises):
                    continue
                witness = set()
                for premise in premises:
                    witness.update(derived[premise])
                instances = [(conclusion, witness)]
            for literal, proof in instances:
                if literal in excluded_literals:
                    continue
                if direct_probe is not None and literal == direct_probe[1]:
                    if identity == direct_probe[0]:
                        return [dict(zip(("asset_id", "revision", "digest"), key))
                                for key in sorted(proof | {identity})]
                    # Neither the literal nor any derivation depending on
                    # it can supply premises for the selected direct proof.
                    continue
                if literal in derived:
                    continue
                if variable_rules and len(derived) >= _VARIABLE_FACT_LIMIT:
                    raise ValueError("Formal variable inference budget exceeded")
                derived[literal] = proof | {identity}
                if direct_origins is not None:
                    # The origin is the rule that actually produced the first
                    # deterministic proof, not an arbitrary member of its witness.
                    direct_origins[literal] = identity
                if variable_rules:
                    head, values = _literal_parts(literal)
                    fact_index.setdefault((head, len(values)), []).append((literal, values))
                changed = True
        if not changed:
            break
    if direct_probe is not None:
        return None

    def identities(witness):
        return [dict(zip(("asset_id", "revision", "digest"), key))
                for key in sorted(witness)]

    conflicts = []
    for literal in sorted(derived):
        if not literal.startswith("!") and "!" + literal in derived:
            conflicts.append({"symbol": literal,
                              "positive_witness": identities(derived[literal]),
                              "negative_witness": identities(derived["!" + literal])})
    if include_witnesses:
        return conflicts, sorted(derived), [
            {"literal": literal, "witness": identities(derived[literal])}
            for literal in sorted(derived)
        ]
    if include_literals:
        return conflicts, sorted(derived)
    return conflicts


def _joint_review_pairs(pairs, *, allow_empty=False):
    if not isinstance(pairs, (list, tuple)):
        raise ValueError("Explicit review pairs required")
    pairs = tuple(tuple(pair) if isinstance(pair, (list, tuple)) else ()
                  for pair in pairs)
    if (not (0 if allow_empty else 1) <= len(pairs) <= 16
            or any(len(pair) != 2 or not all(isinstance(ref, str)
                   and _COGNITIVE_REF.fullmatch(ref) for ref in pair)
                   for pair in pairs)
            or len(set(pairs)) != len(pairs)):
        raise ValueError("Invalid or duplicate review pairs")
    return pairs


def _formal_context_refs(context_refs, pairs):
    """Freeze explicitly selected additional premises, not an implicit search."""
    if not isinstance(context_refs, (list, tuple)) or len(context_refs) > 16:
        raise ValueError("Invalid formal context references (0–16)")
    refs = tuple(context_refs)
    if (not all(isinstance(ref, str) and _COGNITIVE_REF.fullmatch(ref)
                for ref in refs)
            or len(set(refs)) != len(refs)
            or set(refs) & {ref for pair in pairs for ref in pair}):
        raise ValueError("Invalid or duplicate formal context references")
    return tuple(sorted(refs))


def _formal_proposals(pairs, proposed_statements):
    if not isinstance(proposed_statements, dict):
        raise ValueError("Explicit proposed statements required")
    proposals = dict(proposed_statements)
    targets = {target for target, _ in pairs}
    challengers = {challenger for _, challenger in pairs}
    if (not proposals or not set(proposals).issubset(targets - challengers)
            or not all(isinstance(v, str) and 0 < len(v) <= 4096
                       for v in proposals.values())):
        raise ValueError("Invalid proposed target or statement")
    return proposals


def _holdout_examples(preserve):
    if (not isinstance(preserve, (list, tuple)) or not 1 <= len(preserve) <= 16
            or not all(isinstance(x, str) and _LOGIC_LITERAL.fullmatch(x)
                       for x in preserve)
            or len(set(preserve)) != len(preserve)):
        raise ValueError("Explicit distinct preserved ground literals required (1–16)")
    return tuple(sorted(preserve))


def formal_narrowing_holdout_commitment(
        project_id, training_pairs, proposed_statements, *,
        training_preview_digest, training_context_refs, training_preserve_literals,
        validation_pairs, validation_context_refs, validation_preserve_literals,
        verify_disjoint_dependencies=False):
    """Bind a host-selected holdout plan without reading or writing storage.

    The host must retain the digest independently before evaluation. This
    is not a timestamp, signature, proof of withholding or authorization.
    """
    if type(verify_disjoint_dependencies) is not bool:
        raise ValueError("verify_disjoint_dependencies must be boolean")
    if not isinstance(training_preview_digest, str) or not re.fullmatch(
            r"[0-9a-f]{64}", training_preview_digest):
        raise ValueError("Exact training preview digest required")
    train = _joint_review_pairs(training_pairs)
    valid = _joint_review_pairs(validation_pairs)
    proposals = _formal_proposals(train, proposed_statements)
    _formal_proposals(valid, proposals)
    targets = {t for t, _ in (*train, *valid)}
    if len(targets) != 1 or set(proposals) != targets:
        raise ValueError("Holdout requires one shared exact target")

    def partition(pairs, refs, preserve):
        return {"pairs": sorted(pairs), "context": _formal_context_refs(refs, pairs),
                "preserve": _holdout_examples(preserve)}

    plan = {
        "contract": "cogcontinuum/formal-narrowing-holdout-plan/1",
        "project": project_id,
        "training_preview_digest": training_preview_digest,
        "proposed_statements": proposals,
        "training": partition(train, training_context_refs, training_preserve_literals),
        "validation": partition(valid, validation_context_refs, validation_preserve_literals),
        "verify_disjoint_dependencies": verify_disjoint_dependencies,
    }
    return hashlib.sha256(canonical(plan).encode("utf-8")).hexdigest()


class CognitiveStore:
    def __init__(self, db):
        self.db = db

    def _init(self):
        conn = self.db.conn
        if conn.in_transaction:
            raise ValueError("Cognitive operation requires its own transaction")
        self._init_schema(conn)
        conn.commit()

    @staticmethod
    def _init_schema(conn):
        """Create cognitive tables within the caller's transaction."""
        conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_revisions (
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            asset_id TEXT NOT NULL, revision INTEGER NOT NULL,
            payload TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(project_id, asset_id, revision))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_revision_receipts (
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            asset_id TEXT NOT NULL, revision INTEGER NOT NULL,
            payload TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(project_id, asset_id, revision))""")

    def put(self, project_id, asset_id, kind, statement, rationale, evidence, expected_revision=0):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", asset_id) or kind not in KINDS:
            raise ValueError("Invalid asset identity or kind")
        fields = dict(kind=kind, statement=statement, rationale=rationale, evidence=evidence)
        _validate_asset_payload(fields)
        payload = canonical(fields)
        # Validate and persist the same detached snapshot, not a caller-owned list.
        fields = json.loads(payload)
        _validate_asset_payload(fields)
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            # Plain references remain declarations. An exact pin, however,
            # cannot introduce incompatible immutable digest pairs.
            pairs = {}
            for ref in fields["evidence"]:
                key, span, source = _span_reference(ref)
                if span is not None:
                    pair = (span, source)
                    if pairs.setdefault(key, pair) != pair:
                        raise ValueError("Conflicting historical reviewed evidence pins")
            if pairs:
                revisions = {}
                latest = _verified_history(conn, project_id, revision_index=revisions)
                prior = latest.get(asset_id)
                if _historical_pin_conflicts(revisions, pairs):
                    raise ValueError("Conflicting historical reviewed evidence pins")
                # Match the Passport import invariant for already registered spans.
                pinned_refs = sorted({ref for ref in fields["evidence"]
                                      if _span_reference(ref)[1] is not None})
                if any(d["status"] == "integrity_mismatch"
                       for d in _resolve_evidence(conn, project_id, pinned_refs)):
                    raise ValueError("Declared pin conflicts with local evidence")
            else:
                prior = _verified_history(conn, project_id, asset_id).get(asset_id)
            current = prior["revision"] if prior else 0
            if current != expected_revision:
                raise ValueError("Revision conflict")
            revision = current + 1
            digest = hashlib.sha256(canonical([asset_id,revision,fields]).encode()).hexdigest()
            conn.execute("INSERT INTO cognitive_revisions VALUES (?,?,?,?,?)",(project_id,asset_id,revision,payload,digest))
        return dict(asset_id=asset_id,revision=revision,digest=digest)

    def prepare_counterexample_review(self, project_id, target_ref, challenger_ref, *,
                                      bind_evidence_identity=False):
        """Local read-only preflight for an explicitly selected pair of revisions.

        Return only exact identities and eligible evidence references/digests.
        This is not approval, semantic assessment, or a write capability.
        The host must independently review the actual content and replacement.
        The existing writer rechecks everything in its own write transaction.
        Missing, foreign, stale and unlinked pairs all return None.
        Opt in to private full-provenance commitments with bind_evidence_identity.
        """
        if type(bind_evidence_identity) is not bool:
            raise ValueError("Invalid review identity selection")
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            return _prepare_counterexample_review(
                conn, project_id, target_ref, challenger_ref, revisions, current,
                bind_evidence_identity=bind_evidence_identity)

    def prepare_joint_review(self, project_id, pairs, *, max_depth=4,
                             max_nodes=100, max_edges=300, bind_evidence_identity=False):
        """Compare explicitly selected challenge pairs in one local snapshot.

        Return structural preflights, shared span identities and bounded
        forward/reverse impact graphs. No semantic adjudication, automatic
        revision, remote exposure or additional permission is implied.
        """
        if type(bind_evidence_identity) is not bool:
            raise ValueError("Invalid review identity selection")
        pairs = _joint_review_pairs(pairs)
        for value, lower, upper in ((max_depth, 0, 16), (max_nodes, 1, 256),
                                    (max_edges, 1, 1024)):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError("Invalid dependency network bound")
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            reviews = []
            impacts = {}
            span_uses = {}
            for target_ref, challenger_ref in sorted(pairs):
                report = _prepare_counterexample_review(
                    conn, project_id, target_ref, challenger_ref, revisions, current,
                    bind_evidence_identity=bind_evidence_identity)
                # Do not return a partial plan if any selected pair is invalid.
                if report is None:
                    return None
                reviews.append(report)
                for evidence in report["eligible_evidence"]:
                    span_id = _span_reference(evidence["reference"])[0]
                    span_uses.setdefault(span_id, []).append({
                        "target": report["target"], "challenger": report["challenger"]})
                if target_ref not in impacts:
                    root = _resolve_cognitive_reference(target_ref, revisions)
                    forward = _dependency_network(root, revisions, current,
                                                  "dependencies", max_depth,
                                                  max_nodes, max_edges)
                    forward["review"] = _dependency_review(
                        conn, project_id, forward, revisions, current)
                    reverse = _dependency_network(root, revisions, current,
                                                  "dependents", max_depth,
                                                  max_nodes, max_edges)
                    _review_dependents(conn, project_id, reverse, revisions, current)
                    impacts[target_ref] = {"target": report["target"],
                                           "dependencies": forward,
                                           "dependents": reverse}
            # Group by source content digest even when different spans or
            # source registrations were used. A shared source is not independent
            # corroboration, and a declared target span is not proof of support.
            evidence_groups = []
            for target_ref in impacts:
                target = _resolve_cognitive_reference(target_ref, revisions)
                target_reviews = [r for r in reviews if r["target"] == _revision_identity(target)]
                declared = (_eligible_review_spans(conn, project_id, target, revisions)
                            if target["kind"] != "constraint" else [])
                evidence_groups.append(_joint_evidence_groups(target, declared, target_reviews))
            return {
                "reviews": reviews,
                "impacts": list(impacts.values()),
                "evidence_groups": evidence_groups,
                "shared_spans": [{"span_id": key, "uses": uses}
                                 for key, uses in sorted(span_uses.items())
                                 if len(uses) > 1],
                "graph_truncated": any(
                    item[direction]["truncated"] for item in impacts.values()
                    for direction in ("dependencies", "dependents")),
                "semantic_validity": "not_assessed",
            }

    def assess_joint_logic(self, project_id, pairs=(), *, proposed_statements=None,
                           context_refs=(), verify_local_reviews=False):
        """Read-only formal conflict assessment of selected current claims.

        Only explicitly encoded signed rules are assessed. This does not
        establish natural-language entailment, evidence truth or authority
        to revise; the existing approved writer remains the sole write path.
        Optional proposed statements are assessed hypothetically in the same
        snapshot; neither an improved result nor a witness grants approval.
        Ordinary explicitly selected premises may be assessed without a
        counterexample pair. Such a scope is read-only, not a revision preview.
        Opt-in strict review checks the exact selected dependency closure in
        the same snapshot, including evidence for local revision receipts.
        It does not grant authorization or establish semantic validity.
        """
        if type(verify_local_reviews) is not bool:
            raise ValueError("verify_local_reviews must be boolean")
        pairs = _joint_review_pairs(pairs, allow_empty=True)
        context_refs = _formal_context_refs(context_refs, pairs)
        if not pairs and not context_refs:
            raise ValueError("Explicit formal assessment scope required")
        if not pairs and proposed_statements is not None:
            raise ValueError("Formal revision preview requires review pairs")
        proposals = (None if proposed_statements is None else
                     _formal_proposals(pairs, proposed_statements))
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            report = self._assess_joint_logic_snapshot(
                conn, project_id, pairs, proposals, revisions, current, context_refs)
            if verify_local_reviews and report is not None:
                self._require_formal_scope_reviews(conn, project_id, report, revisions)
            return report

    def _require_formal_scope_reviews(self, conn, project_id, report, revisions, *,
                                      visit=None, stop_at=None):
        """Verify the selected formal scope in the caller's read snapshot."""
        roots = [_resolve_cognitive_reference(
            "cognitive:{asset_id}@{revision}:{digest}".format(**identity), revisions)
            for identity in report["selected"]]
        if any(root is None for root in roots):
            raise CognitiveIntegrityError("Formal scope could not be verified")
        self._require_review_dependency_closure(
            conn, project_id, roots, revisions, visit=visit, stop_at=stop_at)

    def compare_formal_revision_candidates(self, project_id, pairs, candidates, *,
                                           context_refs=(), verify_local_reviews=False):
        """Compare explicitly supplied alternatives in one verified snapshot.

        No automatic generation, ranking, selection, semantic adjudication or
        authorization. Each candidate retains the existing single-preview
        contract, including its exact write-time revalidation digest if
        available. A candidate never changes another candidate's baseline.
        Strict review validates the baseline's exact dependency closure
        before evaluating alternatives; it does not authorize a write.
        """
        if type(verify_local_reviews) is not bool:
            raise ValueError("verify_local_reviews must be boolean")
        pairs = _joint_review_pairs(pairs)
        context_refs = _formal_context_refs(context_refs, pairs)
        if not isinstance(candidates, (list, tuple)) or not 1 <= len(candidates) <= 8:
            raise ValueError("Explicit revision candidates required (1–8)")
        proposals = tuple(_formal_proposals(pairs, candidate) for candidate in candidates)
        if len({tuple(sorted(p.items())) for p in proposals}) != len(proposals):
            raise ValueError("Duplicate revision candidate")

        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            baseline = self._assess_joint_logic_snapshot(
                conn, project_id, pairs, None, revisions, current, context_refs)
            if baseline is None:
                return None
            if verify_local_reviews:
                self._require_formal_scope_reviews(conn, project_id, baseline, revisions)
            alternatives = self._compare_formal_candidates_snapshot(
                conn, project_id, pairs, proposals, revisions, current, context_refs, baseline)
            return {"scope": "local_formal_revision_candidates_only",
                    "baseline": baseline, "alternatives": alternatives}

    def _compare_formal_candidates_snapshot(self, conn, project_id, pairs, proposals,
                                            revisions, current, context_refs, baseline):
        alternatives = []
        for proposal in proposals:
            report = self._assess_joint_logic_snapshot(
                conn, project_id, pairs, proposal, revisions, current, context_refs)
            if report is None or {k: v for k, v in report.items()
                                  if k != "proposal"} != baseline:
                raise CognitiveIntegrityError("Inconsistent revision candidate baseline")
            alternatives.append(report["proposal"])
        return alternatives

    def generate_formal_revision_candidates(self, project_id, pairs, *, context_refs=(),
                                             include_joint=False, verify_local_reviews=False):
        """Generate bounded counterexample-adoption hypotheses, not truth claims.

        Only explicit, current, evidence-eligible review pairs are considered.
        Copy the challenger's entire formal rule, including every condition;
        never invent facts or infer a rule from prose. Each alternative changes
        one target by default. Explicit opt-in also enumerates compatible
        multi-target combinations within the same total candidate bound.
        No selection, mutation or authorization is performed. Opt-in strict
        review verifies the exact baseline dependency closure first.
        """
        if type(verify_local_reviews) is not bool:
            raise ValueError("verify_local_reviews must be boolean")
        if type(include_joint) is not bool:
            raise ValueError("include_joint must be a boolean")
        pairs = _joint_review_pairs(pairs)
        context_refs = _formal_context_refs(context_refs, pairs)
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            baseline = self._assess_joint_logic_snapshot(
                conn, project_id, pairs, None, revisions, current, context_refs)
            if baseline is None:
                return None
            if verify_local_reviews:
                self._require_formal_scope_reviews(conn, project_id, baseline, revisions)
            result = {"scope": "local_formal_candidate_generation_only",
                      "baseline": baseline, "candidates": []}
            if include_joint:
                result["joint_candidates"] = []
            if baseline["status"] != "formal_conflict":
                return result
            conflicts = {item["symbol"] for item in baseline["conflicts"]}
            derived = set(baseline["derived_literals"])
            challengers = {challenger for _, challenger in pairs}
            hypotheses = {}
            for target_ref, challenger_ref in sorted(pairs):
                if target_ref in challengers:
                    continue
                target = _resolve_cognitive_reference(target_ref, revisions)
                challenger = _resolve_cognitive_reference(challenger_ref, revisions)
                target_rule = _formal_rule(target["statement"])
                # Never turn a general rule into one ground counterexample
                # automatically. General-rule replacements are host supplied.
                if target_rule is None:
                    continue
                target_premises, target_literal = target_rule
                challenge_premises, challenge_literal = _formal_rule(challenger["statement"])
                opposite = (target_literal[1:] if target_literal.startswith("!")
                            else "!" + target_literal)
                if (challenge_literal != opposite
                        or target_literal.lstrip("!") not in conflicts
                        or not set(target_premises).issubset(derived)
                        or not set(challenge_premises).issubset(derived)):
                    continue
                key = (target_ref, challenger["statement"])
                hypotheses.setdefault(key, []).append(challenger_ref)
            if len(hypotheses) > 8:
                raise ValueError("More than eight generated candidates; narrow explicit review scope")
            keys = sorted(hypotheses)
            joint_keys = []
            if include_joint:
                # Extend only previously valid combinations, so a target can
                # never receive two different replacements. Reject overflow
                # before evaluating any hypothetical closure.
                combinations = []
                for key in keys:
                    additions = [(key,)]
                    additions.extend(group + (key,) for group in combinations
                                     if all(prior[0] != key[0] for prior in group))
                    combinations.extend(additions)
                    if len(combinations) > 8:
                        raise ValueError("More than eight generated candidates; narrow explicit review scope")
                joint_keys = sorted(group for group in combinations if len(group) > 1)
            proposals = [{target: statement} for target, statement in keys]
            proposals.extend(dict(group) for group in joint_keys)
            alternatives = self._compare_formal_candidates_snapshot(
                conn, project_id, pairs, proposals, revisions, current, context_refs, baseline)
            result["candidates"] = [
                {"proposed_statements": proposal, "challenger_refs": hypotheses[key],
                 "proposal": report}
                for key, proposal, report in zip(keys, proposals, alternatives)
            ]
            if include_joint:
                result["joint_candidates"] = [
                    {"proposed_statements": proposal,
                     "challenger_refs_by_target": {
                         target: hypotheses[(target, statement)] for target, statement in group},
                     "proposal": report}
                    for group, proposal, report in zip(
                        joint_keys, proposals[len(keys):], alternatives[len(keys):])]
            return result

    def generate_formal_narrowing_candidates(self, project_id, pairs, *, context_refs=(),
                                             preserve_literals, verify_local_reviews=False,
                                             max_guards=1, max_guard_arity=1):
        """Hypothesize minimal guard conjunctions from selected ground context.

        One target (one variable by default, two with max_guard_arity=2)
        and its witnessed counterexamples are
        compared against caller-selected nonconflicting observed conclusions.
        Absence of a guard is not negation. No semantic truth, selection,
        approval, persistence or new evidence disclosure is implied.
        The default retains single guards; explicit max_guards=2 also tests
        irreducible pairs that jointly exclude all witnessed counterexamples.
        Opt-in relational search admits ordered binary guards over two
        distinct head variables; it cannot introduce new variables.
        """
        if type(max_guard_arity) is not int or max_guard_arity not in (1, 2):
            raise ValueError("max_guard_arity must be 1 or 2")
        if type(max_guards) is not int or max_guards not in (1, 2):
            raise ValueError("max_guards must be 1 or 2")
        if type(verify_local_reviews) is not bool:
            raise ValueError("verify_local_reviews must be boolean")
        pairs = _joint_review_pairs(pairs)
        context_refs = _formal_context_refs(context_refs, pairs)
        targets = {target for target, _ in pairs}
        if len(targets) != 1 or targets & {challenger for _, challenger in pairs}:
            raise ValueError("Narrowing requires one distinct target")
        if (not isinstance(preserve_literals, (list, tuple))
                or not 1 <= len(preserve_literals) <= 16
                or not all(isinstance(lit, str) and _LOGIC_LITERAL.fullmatch(lit)
                           for lit in preserve_literals)
                or len(set(preserve_literals)) != len(preserve_literals)):
            raise ValueError("Explicit distinct preserved ground literals required (1–16)")
        preserve = sorted(preserve_literals)
        target_ref = next(iter(targets))
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            baseline = self._assess_joint_logic_snapshot(
                conn, project_id, pairs, None, revisions, current, context_refs)
            if baseline is None:
                return None
            if verify_local_reviews:
                self._require_formal_scope_reviews(conn, project_id, baseline, revisions)
            result = {"scope": "local_formal_narrowing_hypotheses_only",
                      "baseline": baseline, "preserve_literals": preserve,
                      "candidates": []}
            if baseline["status"] != "formal_conflict":
                return result
            target = _resolve_cognitive_reference(target_ref, revisions)
            rule = _formal_rule(target["statement"], allow_variables=True)
            if rule is None or target["kind"] == "constraint":
                return result
            premises, conclusion = rule
            names = set().union(*(_variables(p) for p in premises))
            if not 1 <= len(names) <= max_guard_arity or _variables(conclusion) != names or len(premises) >= 16:
                return result
            variables = tuple("?" + name for name in sorted(names))
            head, terms = _literal_parts(conclusion)

            def binding(literal):
                predicate, args = _literal_parts(literal)
                if predicate != head or len(args) != len(terms):
                    return None
                env = {}
                for term, value in zip(terms, args):
                    if term in variables:
                        if term in env and env[term] != value:
                            return None
                        env[term] = value
                    elif term != value:
                        return None
                return tuple(env[term] for term in variables)

            witnessed = baseline.get("variable_counterexamples", [])
            if len(witnessed) != len(pairs):
                return result
            bad = {binding(item["target_literal"]) for item in witnessed}
            good = {binding(lit) for lit in preserve}
            conflicts = {item["symbol"] for item in baseline["conflicts"]}
            derived = set(baseline["derived_literals"])
            if (None in bad or None in good or bad & good
                    or any(lit not in derived or lit.lstrip("!") in conflicts
                           for lit in preserve)):
                raise ValueError("Preserved literals must be nonconflicting observed target instances")
            # A matching ground conclusion may have been produced by
            # another rule. Require a finite direct witness for the target.
            rules = []
            for identity in baseline["selected"]:
                key = (identity["asset_id"], identity["revision"], identity["digest"])
                asset = revisions[key[:2]]
                rules.append((key, *_formal_rule(asset["statement"], allow_variables=True)))
            target_identity = _revision_identity(target)
            target_key = tuple(target_identity[k] for k in ("asset_id", "revision", "digest"))
            if any(_formal_closure(rules, direct_probe=(target_key, lit)) is None
                   for lit in preserve):
                raise ValueError("Preserved literals require a direct target witness")
            # Only signed predicates asserted as ground facts in selected
            # context can supply templates. Preserve ordered argument roles.
            observations = {}
            for ref in context_refs:
                asset = _resolve_cognitive_reference(ref, revisions)
                fact = _formal_rule(asset["statement"])
                if fact is None or fact[0]:
                    continue
                predicate, args = _literal_parts(fact[1])
                if 1 <= len(args) <= len(variables) and predicate.lstrip("!") != head.lstrip("!"):
                    observations.setdefault((predicate, len(args)), set()).add(args)
            eligible = []
            for (predicate, arity), values in sorted(observations.items()):
                positions = [(i,) for i in range(len(variables))] if arity == 1 else [(0, 1), (1, 0)]
                opposite = predicate[1:] if predicate.startswith("!") else "!" + predicate
                for indices in positions:
                    guard = f"{predicate}({','.join(variables[i] for i in indices)})"
                    def args_for(binding):
                        return tuple(binding[i] for i in indices)
                    if guard in premises or not all(args_for(b) in values for b in good):
                        continue
                    if any(f"{opposite}({','.join(args_for(b))})" in derived for b in good):
                        continue
                    # Indirect support also covers a counterexample.
                    covered_bad = {b for b in bad
                                   if f"{predicate}({','.join(args_for(b))})" in derived}
                    eligible.append((guard, covered_bad))
            eligible.sort(key=lambda item: item[0])

            hypotheses = []

            def add_hypothesis(guards):
                statement = "logic:" + canonical({
                    "if": sorted((*premises, *guards)), "then": conclusion, "vars": sorted(names)})
                if _formal_rule(statement, allow_variables=True) is not None:
                    hypotheses.append((" and ".join(guards), {target_ref: statement}))

            for guard, covered_bad in eligible:
                if not covered_bad:
                    add_hypothesis((guard,))
            if max_guards == 2 and len(premises) <= 14:
                # Each member must be insufficient alone. Their intersection
                # must be empty, so neither condition is redundant for the
                # observed counterexamples. All preserve bindings support both.
                for i, (left, left_bad) in enumerate(eligible):
                    if not left_bad:
                        continue
                    for right, right_bad in eligible[i + 1:]:
                        if right_bad and not left_bad & right_bad:
                            add_hypothesis((left, right))
            hypotheses.sort(key=lambda item: item[0])
            if len(hypotheses) > 8:
                raise ValueError("More than eight narrowing candidates; narrow explicit context")
            alternatives = self._compare_formal_candidates_snapshot(
                conn, project_id, pairs, [p for _, p in hypotheses],
                revisions, current, context_refs, baseline)
            result["candidates"] = [
                {"guard": guard, "proposed_statements": proposal, "proposal": report}
                for (guard, proposal), report in zip(hypotheses, alternatives)]
            return result

    def evaluate_formal_narrowing_holdout(
            self, project_id, training_pairs, proposed_statements, *,
            training_preview_digest, training_context_refs, training_preserve_literals,
            validation_pairs, validation_context_refs, validation_preserve_literals,
            verify_disjoint_dependencies=False, expected_plan_digest=None):
        """Evaluate one frozen narrowing hypothesis on disjoint selected examples.

        Recheck the exact training preview in the same read snapshot. Never
        search, rank or revise using validation data. This verifies selected
        asset/statement/example separation, not the chronology, provenance
        independence or completeness of the host's dataset.
        """
        if type(verify_disjoint_dependencies) is not bool:
            raise ValueError("verify_disjoint_dependencies must be boolean")
        training_pairs = _joint_review_pairs(training_pairs)
        validation_pairs = _joint_review_pairs(validation_pairs)
        training_context_refs = _formal_context_refs(training_context_refs, training_pairs)
        validation_context_refs = _formal_context_refs(validation_context_refs, validation_pairs)
        proposals = _formal_proposals(training_pairs, proposed_statements)
        targets = {t for t, _ in (*training_pairs, *validation_pairs)}
        if len(targets) != 1 or set(proposals) != targets:
            raise ValueError("Holdout requires one shared exact target")
        target_ref = next(iter(targets))
        _formal_proposals(validation_pairs, proposals)
        if not isinstance(training_preview_digest, str) or not re.fullmatch(
                r"[0-9a-f]{64}", training_preview_digest):
            raise ValueError("Exact training preview digest required")

        training_preserve = _holdout_examples(training_preserve_literals)
        validation_preserve = _holdout_examples(validation_preserve_literals)
        if expected_plan_digest is not None:
            if not isinstance(expected_plan_digest, str) or not re.fullmatch(
                    r"[0-9a-f]{64}", expected_plan_digest):
                raise ValueError("Exact holdout plan digest required")
            actual_plan_digest = formal_narrowing_holdout_commitment(
                project_id, training_pairs, proposals,
                training_preview_digest=training_preview_digest,
                training_context_refs=training_context_refs,
                training_preserve_literals=training_preserve,
                validation_pairs=validation_pairs,
                validation_context_refs=validation_context_refs,
                validation_preserve_literals=validation_preserve,
                verify_disjoint_dependencies=verify_disjoint_dependencies)
            if not hmac.compare_digest(actual_plan_digest, expected_plan_digest):
                raise ValueError("Holdout plan digest mismatch")

        def scope(pairs, refs):
            return {r for pair in pairs for r in pair} | set(refs)

        train_refs = scope(training_pairs, training_context_refs) - targets
        valid_refs = scope(validation_pairs, validation_context_refs) - targets
        if ({_COGNITIVE_REF.fullmatch(r)[1] for r in train_refs}
                & {_COGNITIVE_REF.fullmatch(r)[1] for r in valid_refs}):
            raise ValueError("Training and validation assets must be disjoint")
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            target = _resolve_cognitive_reference(target_ref, revisions)
            if target is None or target != current.get(target["asset_id"]):
                return None
            original = _formal_rule(target["statement"], allow_variables=True)
            candidate = _formal_rule(proposals[target_ref], allow_variables=True)
            if original is None or candidate is None:
                raise ValueError("Formal narrowing statements required")
            premises, head = original
            names = set().union(*(_variables(p) for p in premises))
            added = set(candidate[0]) - set(premises)
            allowed_terms = {"?" + name for name in names}
            def valid_guard(guard):
                predicate, terms = _literal_parts(guard)
                return (1 <= len(terms) <= len(names)
                        and len(set(terms)) == len(terms)
                        and set(terms) <= allowed_terms
                        and predicate.lstrip("!") != _literal_parts(head)[0].lstrip("!"))
            if (not 1 <= len(names) <= 2 or _variables(head) != names or candidate[1] != head
                    or not set(premises) <= set(candidate[0]) or not 1 <= len(added) <= 2
                    or not all(valid_guard(g) for g in added)):
                raise ValueError("Candidate must preserve the rule and add one or two unary guards or ordered binary guards")
            target_key = tuple(target[k] for k in ("asset_id", "revision", "digest"))

            def read_partition(pairs, refs, preserve, *, training):
                report = self._assess_joint_logic_snapshot(
                    conn, project_id, pairs, proposals, revisions, current, refs)
                if report is None:
                    return None
                dependency_keys = set()

                def collect(asset, receipt_report):
                    dependency_keys.add(("asset", asset["asset_id"]))
                    refs = {r for r in asset["evidence"] if not r.startswith("cognitive:")}
                    if receipt_report is not None:
                        for review in receipt_report["receipt"]["reviews"]:
                            for challenge in review["challenges"]:
                                refs.update(e["reference"] for e in challenge["reviewed_evidence"])
                    for evidence in _resolve_evidence(conn, project_id, sorted(refs)):
                        if (evidence["status"] != "registered_local_span"
                                or not all(isinstance(evidence[k], str)
                                           and re.fullmatch(r"[0-9a-f]{64}", evidence[k])
                                           for k in ("span_digest", "source_digest"))):
                            raise CognitiveIntegrityError("Holdout dependency evidence cannot be verified")
                        for field in ("span_id", "source_id", "span_digest", "source_digest", "uri"):
                            if evidence[field]:
                                dependency_keys.add((field, evidence[field]))

                # Treat the exact shared target (and dependencies reached only
                # through it) as training background, not validation evidence.
                # Both traversals use the same verified transaction snapshot.
                self._require_formal_scope_reviews(
                    conn, project_id, report, revisions,
                    visit=collect if verify_disjoint_dependencies else None,
                    stop_at=target_key[:2] if verify_disjoint_dependencies and not training else None)
                proposed = report["proposal"]
                if training and not hmac.compare_digest(
                        proposed.get("preview_digest", ""), training_preview_digest):
                    raise ValueError("Training preview digest mismatch")
                witnessed = report.get("variable_counterexamples", [])
                if (len(witnessed) != len(pairs)
                        or proposed["status"] == "not_assessed"):
                    return None
                bad = {w["target_literal"] for w in witnessed}
                conflicts = {c["symbol"] for c in report["conflicts"]}
                rules = []
                statements = set()
                for identity in report["selected"]:
                    key = tuple(identity[k] for k in ("asset_id", "revision", "digest"))
                    rule = _formal_rule(revisions[key[:2]]["statement"], allow_variables=True)
                    rules.append((key, *rule))
                    if key != target_key:
                        statements.add(rule)
                if any(lit.lstrip("!") in conflicts or _formal_closure(
                        rules, direct_probe=(target_key, lit)) is None for lit in preserve):
                    raise ValueError("Preserved literals require nonconflicting direct target witnesses")
                replacement = [(key, *candidate) if key == target_key else (key, ps, h)
                               for key, ps, h in rules]
                after = set(proposed["derived_literals"])

                # Freeze both signs of every contradiction in the full
                # post-revision closure. Search for an alternative finite
                # target witness that never consumes a contradicted literal,
                # including original and recursively derived premises.
                excluded = {lit for lit in after
                            if (lit[1:] if lit.startswith("!") else "!" + lit) in after}
                retained = sum(_formal_closure(
                    replacement, direct_probe=(target_key, lit),
                    excluded_literals=excluded) is not None for lit in preserve)
                corrected = sum(lit not in after and
                                (lit[1:] if lit.startswith("!") else "!" + lit) in after
                                for lit in bad)
                metrics = {"preserved": retained, "preserve_total": len(preserve),
                           "corrected": corrected, "counterexample_total": len(bad),
                           "introduced_conflicts": len(proposed["introduced_conflicts"])}
                metrics["passed"] = (retained == len(preserve) and corrected == len(bad)
                                     and not metrics["introduced_conflicts"])
                return metrics, {x.lstrip("!") for x in bad | set(preserve)}, statements, dependency_keys

            train = read_partition(training_pairs, training_context_refs, training_preserve,
                                   training=True)
            if train is None:
                return None
            if not train[0]["passed"]:
                raise ValueError("Training hypothesis did not satisfy its observed instances")
            valid = read_partition(validation_pairs, validation_context_refs, validation_preserve,
                                   training=False)
            if valid is None:
                return None
            if train[1] & valid[1] or train[2] & valid[2]:
                raise ValueError("Training and validation examples and statements must be disjoint")
            if verify_disjoint_dependencies and train[3] & valid[3]:
                raise ValueError("Training and validation dependencies must be disjoint")
            result = {"scope": "local_selected_holdout_only", "training": train[0],
                      "validation": valid[0], "training_preview_digest": training_preview_digest,
                      "semantic_validity": "not_assessed",
                      "temporal_independence": "not_assessed"}
            if verify_disjoint_dependencies:
                result["dependency_separation"] = "verified_declared_dependencies_only"
            if expected_plan_digest is not None:
                result["plan_commitment"] = "matched_host_supplied_digest"
            return result

    @staticmethod
    def _assess_joint_logic_snapshot(conn, project_id, pairs, proposals, revisions, current,
                                     context_refs=()):
        """Evaluate in the caller's already verified read or write snapshot."""
        selected = {}
        pair_reports = []
        unavailable = False
        for target_ref, challenger_ref in sorted(pairs):
            report = _prepare_counterexample_review(
                conn, project_id, target_ref, challenger_ref, revisions, current)
            if report is None:
                return None
            pair_reports.append(report)
            if report["status"] != "review_available":
                unavailable = True
            for ref in (target_ref, challenger_ref):
                asset = _resolve_cognitive_reference(ref, revisions)
                identity = _revision_identity(asset)
                key = (identity["asset_id"], identity["revision"], identity["digest"])
                selected[key] = asset
        context_reports = []
        context_keys = set()
        for ref in context_refs:
            asset = _resolve_cognitive_reference(ref, revisions)
            if asset is None or asset != current.get(asset["asset_id"]):
                return None
            identity = _revision_identity(asset)
            key = (identity["asset_id"], identity["revision"], identity["digest"])
            selected[key] = asset
            evidence = _eligible_review_spans(conn, project_id, asset, revisions)
            context_keys.add(key)
            context_reports.append({"identity": identity, "eligible_evidence": evidence})
        result = {"status": "not_assessed", "reason": None, "conflicts": [],
                  "semantic_validity": "not_assessed",
                  "selected": [_revision_identity(a) for _, a in sorted(selected.items())]}
        if proposals is not None:
            result["proposal"] = {"status": "not_assessed",
                                  "reason": "baseline_not_assessed"}
        if unavailable:
            result["reason"] = "review_unavailable"
            return result
        if context_refs and any(not item["eligible_evidence"] for item in context_reports):
            result["reason"] = "context_evidence_unavailable"
            return result
        rules = []
        def key_for(ref):
            identity = _revision_identity(_resolve_cognitive_reference(ref, revisions))
            return (identity["asset_id"], identity["revision"], identity["digest"])

        target_keys = {key_for(target) for target, _ in pairs}
        challenger_keys = {key_for(challenger) for _, challenger in pairs}
        variable_targets = set()
        for key, asset in sorted(selected.items()):
            # General rules can be explicit targets, never challengers.
            rule = _formal_rule(asset["statement"], allow_variables=(
                key in context_keys or key in target_keys - challenger_keys))
            if rule is None or asset["kind"] == "constraint":
                result["reason"] = "unsupported_statement"
                return result
            if key in target_keys and any(_variables(p) for p in rule[0]):
                variable_targets.add(key)
            rules.append((key, *rule))
        if not pairs:
            # Standalone inference exposes a proof for each conclusion, not
            # just conflicting conclusions. Keep existing pair/preview
            # result shapes and their versioned digest bindings unchanged.
            (result["conflicts"], result["derived_literals"],
             result["derivation_witnesses"]) = _formal_closure(
                rules, include_witnesses=True)
            result["premise_evidence"] = context_reports
        else:
            origins = {} if variable_targets else None
            result["conflicts"], result["derived_literals"] = _formal_closure(
                rules, include_literals=True, direct_origins=origins)
            if variable_targets:
                conclusions = {key: conclusion for key, _, conclusion in rules}
                witnessed = []
                for pair, report in zip(sorted(pairs), pair_reports):
                    target_key, challenger_key = map(key_for, pair)
                    if target_key not in variable_targets:
                        continue
                    evidence = _eligible_review_spans(
                        conn, project_id, selected[target_key], revisions,
                        bind_evidence_identity=True)
                    if not evidence:
                        result["reason"] = "variable_target_evidence_unavailable"
                        return result
                    # Bind the rule's own evidence to the preview, not just
                    # the counterexample. No extra evidence body is exposed.
                    report["target_eligible_evidence"] = evidence
                    challenged = conclusions[challenger_key]
                    opposite = challenged[1:] if challenged.startswith("!") else "!" + challenged
                    instance = {"target": report["target"],
                                "challenger": report["challenger"],
                                "target_literal": opposite,
                                "challenger_literal": challenged}
                    # Keep the first-proof report stable. If a redundant
                    # proof won first, independently probe the selected
                    # direct rule without using its own conclusion.
                    for name, key, literal in (
                            ("challenger", challenger_key, challenged),
                            ("target", target_key, opposite)):
                        if literal not in origins:
                            result["reason"] = "variable_counterexample_not_witnessed"
                            return result
                        if origins[literal] != key:
                            proof = _formal_closure(rules, direct_probe=(key, literal))
                            if proof is None:
                                result["reason"] = "variable_counterexample_not_witnessed"
                                return result
                            instance["alternate_" + name + "_witness"] = proof
                    witnessed.append(instance)
                result["variable_counterexamples"] = witnessed
        result["status"] = ("formal_conflict" if result["conflicts"]
                            else "no_derived_conflict")
        if proposals is not None:
            replacements = {}
            for ref, statement in sorted(proposals.items()):
                identity = _revision_identity(_resolve_cognitive_reference(ref, revisions))
                key = (identity["asset_id"], identity["revision"], identity["digest"])
                rule = _formal_rule(statement, allow_variables=key in variable_targets)
                if rule is None:
                    result["proposal"]["reason"] = "unsupported_statement"
                    return result
                replacements[key] = (rule, hashlib.sha256(statement.encode("utf-8")).hexdigest())
            candidate_rules = [
                (key, *replacements[key][0]) if key in replacements else (key, premises, conclusion)
                for key, premises, conclusion in rules
            ]
            conflicts, literals = _formal_closure(candidate_rules, include_literals=True)
            before_literals = set(result["derived_literals"])
            after_literals = set(literals)
            # An identity in a hypothetical witness anchors the original
            # target, not a persisted revision of the proposed statement.
            for conflict in conflicts:
                for side in ("positive_witness", "negative_witness"):
                    for identity in conflict[side]:
                        key = (identity["asset_id"], identity["revision"], identity["digest"])
                        identity["hypothetical"] = key in replacements
            before = {c["symbol"] for c in result["conflicts"]}
            after = {c["symbol"] for c in conflicts}
            result["proposal"] = {
                "status": "formal_conflict" if after else "no_derived_conflict",
                "reason": None,
                "semantic_validity": "not_assessed",
                "replacement_targets": [
                    {"target": dict(zip(("asset_id", "revision", "digest"), key)),
                     "statement_digest": digest}
                    for key, (_, digest) in sorted(replacements.items())
                ],
                "conflicts": conflicts,
                "derived_literals": literals,
                "removed_literals": sorted(before_literals - after_literals),
                "introduced_literals": sorted(after_literals - before_literals),
                "remaining_literals": sorted(before_literals & after_literals),
                "removed_conflicts": sorted(before - after),
                "introduced_conflicts": sorted(after - before),
                "remaining_conflicts": sorted(before & after),
            }
        if proposals is not None:
            # Bind exact pair relations, eligible evidence and both closures
            # to this project. A digest is a consistency check, not approval.
            # Preserve V2 for callers that do not select additional premises.
            binding = (["cognitive-formal-preview/3", project_id, pair_reports,
                        context_reports, result] if context_refs else
                       ["cognitive-formal-preview/2", project_id, pair_reports, result])
            result["proposal"]["preview_digest"] = hashlib.sha256(
                canonical(binding).encode("utf-8")).hexdigest()
        return result

    def revise_from_counterexample(self, project_id, target, challenger, *,
                                   statement, rationale, reviewed_evidence,
                                   verify_local_reviews=False):
        """Trusted local write of one explicitly reviewed counterexample."""
        return self.revise_joint_counterexamples(project_id, [{
            "target": target, "challenger": challenger,
            "statement": statement, "rationale": rationale,
            "reviewed_evidence": reviewed_evidence,
        }], verify_local_reviews=verify_local_reviews)[0]

    @staticmethod
    def _freeze_reviewed_revision(target, challenger, *, statement, rationale, reviewed_evidence):
        # Freeze caller-owned authorization inputs before validating them.
        # The same reviewed identities and digest pairs must reach the write
        # transaction even if the host mutates its original containers.
        if not isinstance(target, dict) or not isinstance(challenger, dict):
            raise ValueError("Exact reviewed revision identity required")
        if not isinstance(reviewed_evidence, list):
            raise ValueError("Explicit reviewed evidence required")
        target = dict(target)
        challenger = dict(challenger)
        reviewed_evidence = [
            dict(item) if isinstance(item, dict) else item
            for item in reviewed_evidence
        ]
        for identity in (target, challenger):
            if (not isinstance(identity, dict)
                    or set(identity) != {"asset_id", "revision", "digest"}
                    or not isinstance(identity["asset_id"], str)
                    or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", identity["asset_id"])
                    or type(identity["revision"]) is not int
                    or identity["revision"] < 1
                    or not isinstance(identity["digest"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", identity["digest"])):
                raise ValueError("Exact reviewed revision identity required")
        if target["asset_id"] == challenger["asset_id"]:
            raise ValueError("Counterexample must be a different asset")
        if not isinstance(reviewed_evidence, list) or not reviewed_evidence:
            raise ValueError("Explicit reviewed evidence required")
        refs = []
        required = {"reference", "span_digest", "source_digest"}
        for item in reviewed_evidence:
            if (not isinstance(item, dict)
                    or set(item) not in (required, required | {"identity_digest"})
                    or not all(isinstance(v, str) for v in item.values())
                    or _span_reference(item["reference"])[0] is None
                    or not all(re.fullmatch(r"[0-9a-f]{64}", item[k])
                               for k in set(item) - {"reference"})):
                raise ValueError("Exact reviewed evidence identity required")
            refs.append(item["reference"])
        if len({_span_reference(r)[0] for r in refs}) != len(refs):
            raise ValueError("Duplicate reviewed evidence")
        target_ref = "cognitive:{asset_id}@{revision}:{digest}".format(**target)
        challenge_ref = "cognitive:{asset_id}@{revision}:{digest}".format(**challenger)
        if not isinstance(statement, str) or not statement.strip() or not isinstance(rationale, str) or not rationale.strip():
            raise ValueError("Statement and rationale required")
        return target, challenger, statement, rationale, reviewed_evidence, refs, target_ref, challenge_ref

    @staticmethod
    def _stage_reviewed_revision(conn, project_id, revisions, current, frozen):
        target, challenger, statement, rationale, reviewed_evidence, refs, target_ref, challenge_ref = frozen
        prior = current.get(target["asset_id"])
        counter = current.get(challenger["asset_id"])
        if (prior is None or counter is None
                or _revision_identity(prior) != target
                or _revision_identity(counter) != challenger):
            raise ValueError("Reviewed revision conflict")
        if (counter["kind"] != "counterexample" or target_ref not in counter["evidence"]
                or not set(refs).issubset(counter["evidence"])):
            raise ValueError("No matching current counterexample and evidence")
        # Constraints remain subject to the existing explicit record path.
        if prior["kind"] == "constraint":
            raise ValueError("Constraint requires separate explicit revision")
        if statement == prior["statement"] and rationale == prior["rationale"]:
            raise ValueError("Review must change statement or rationale")
        resolved = _resolve_evidence(conn, project_id, refs, include_identity=True)
        for expected, actual in zip(reviewed_evidence, resolved):
            if (actual["status"] != "registered_local_span"
                    or any(actual[k] != expected[k]
                           for k in ("span_digest", "source_digest"))
                    or ("identity_digest" in expected
                        and not hmac.compare_digest(actual["identity_digest"], expected["identity_digest"]))):
                raise ValueError("Reviewed evidence changed or unavailable")
        # A reviewed write must not create an unrestorable history.
        # Include superseded revisions, even if their evidence was absent
        # when those revisions were imported or recorded.
        reviewed_pairs = {
            actual["span_id"]: (actual["span_digest"], actual["source_digest"])
            for actual in resolved
        }
        if _historical_pin_conflicts(revisions, reviewed_pairs):
            raise ValueError("Conflicting historical reviewed evidence pins")
        pinned = [
            "steelprint:{0}@{1}:{2}".format(actual["span_id"],
                                             actual["span_digest"],
                                             actual["source_digest"])
            for actual in resolved
        ]
        fields = dict(kind=prior["kind"], statement=statement, rationale=rationale,
                      evidence=[challenge_ref, *pinned])
        _validate_asset_payload(fields)
        revision = prior["revision"] + 1
        key = prior["asset_id"]
        digest = hashlib.sha256(canonical([key, revision, fields]).encode("utf-8")).hexdigest()
        return dict(asset_id=key, revision=revision, digest=digest), canonical(fields)

    def revise_joint_counterexamples(self, project_id, reviews, *, logic_preview=None,
                                      verify_local_reviews=False):
        """Atomically apply explicitly approved revisions to distinct targets.

        A review may use the original single challenger/evidence fields or
        a list of independently reviewed challenges. All pairs are checked
        against one pre-write snapshot (at most 16 pairs per batch). This
        local host operation neither adjudicates truth nor grants authority.
        An optional logic_preview binds the selected formal assessment to the
        same write transaction; it never substitutes for explicit approval.
        Strict review rechecks the exact dependency closure in that transaction
        and requires full identity bindings for every newly approved span.
        """
        if type(verify_local_reviews) is not bool:
            raise ValueError("verify_local_reviews must be boolean")
        if not isinstance(reviews, (list, tuple)) or not 1 <= len(reviews) <= 16:
            raise ValueError("Explicit joint reviews required (1–16)")
        snapshots = tuple(dict(item) if isinstance(item, dict) else None
                          for item in reviews)
        common = {"target", "statement", "rationale"}
        groups = []
        pair_count = 0
        for item in snapshots:
            if item is None:
                raise ValueError("Invalid joint reviewed revision")
            if set(item) == common | {"challenger", "reviewed_evidence"}:
                challenges = [dict(challenger=item["challenger"],
                                   reviewed_evidence=item["reviewed_evidence"])]
            elif set(item) == common | {"challenges"}:
                raw = item["challenges"]
                if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= 16:
                    raise ValueError("Explicit reviewed challenges required (1–16)")
                challenges = tuple(dict(c) if isinstance(c, dict) else None for c in raw)
                if any(c is None or set(c) != {"challenger", "reviewed_evidence"}
                       for c in challenges):
                    raise ValueError("Invalid reviewed challenge")
            else:
                raise ValueError("Invalid joint reviewed revision")
            pair_count += len(challenges)
            if pair_count > 16:
                raise ValueError("Too many reviewed challenge pairs")
            args = {key: item[key] for key in common}
            group = [self._freeze_reviewed_revision(**args, **c) for c in challenges]
            # A single approved replacement must bind one exact target,
            # even if the caller mutates the original identity container.
            if any(f[0] != group[0][0] for f in group):
                raise ValueError("Inconsistent reviewed target identity")
            if len({f[1]["asset_id"] for f in group}) != len(group):
                raise ValueError("Duplicate reviewed challenger")
            groups.append(group)
        identity_modes = {"identity_digest" in evidence for group in groups
                          for f in group for evidence in f[4]}
        if len(identity_modes) != 1:
            raise ValueError("Mixed reviewed evidence identity contracts")
        bound_identity = True in identity_modes
        if verify_local_reviews and not bound_identity:
            raise ValueError("Strict review requires full evidence identity bindings")
        targets = {group[0][0]["asset_id"] for group in groups}
        challengers = {f[1]["asset_id"] for group in groups for f in group}
        if len(targets) != len(groups):
            raise ValueError("Duplicate joint revision target")
        if targets & challengers:
            raise ValueError("Joint revision target cannot also be a challenger")
        preview_pairs = None
        context_refs = ()
        if logic_preview is not None:
            if not isinstance(logic_preview, dict):
                raise ValueError("Invalid formal logic preview")
            preview = dict(logic_preview)
            if (set(preview) not in ({"pairs", "digest"}, {"pairs", "digest", "context_refs"})
                    or not isinstance(preview["digest"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", preview["digest"])):
                raise ValueError("Invalid formal logic preview")
            preview_pairs = _joint_review_pairs(preview["pairs"])
            context_refs = _formal_context_refs(preview.get("context_refs", ()), preview_pairs)
            expected_digest = preview["digest"]
            approved_pairs = {(f[6], f[7]) for group in groups for f in group}
            proposals = {group[0][6]: group[0][2] for group in groups}
            if (not approved_pairs.issubset(set(preview_pairs))
                    or set(proposals) & {challenger for _, challenger in preview_pairs}):
                raise ValueError("Formal logic preview omits approved pairs or replaces a challenger")
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            revisions = {}
            current = _verified_history(conn, project_id, revision_index=revisions)
            assessment = None
            if preview_pairs is not None:
                assessment = self._assess_joint_logic_snapshot(
                    conn, project_id, preview_pairs, proposals, revisions, current, context_refs)
                if (assessment is None or
                        assessment.get("proposal", {}).get("preview_digest") != expected_digest):
                    raise ValueError("Formal logic preview changed or unavailable")
            if verify_local_reviews:
                if assessment is not None:
                    self._require_formal_scope_reviews(conn, project_id, assessment, revisions)
                else:
                    roots = [_resolve_cognitive_reference(ref, revisions)
                             for group in groups for f in group for ref in f[6:8]]
                    if any(root is None for root in roots):
                        raise ValueError("Reviewed revision conflict")
                    self._require_review_dependency_closure(conn, project_id, roots, revisions)
            staged = []
            for group in groups:
                checked = [self._stage_reviewed_revision(
                    conn, project_id, revisions, current, f) for f in group]
                if len(checked) == 1:
                    staged.append(checked[0])
                    continue
                # Each challenge was independently revalidated, including
                # membership and digest checks. Bind all exact challengers
                # and deduplicate identical pinned spans in one successor.
                identity, payload = checked[0]
                fields = json.loads(payload)
                refs = {ref for _, data in checked for ref in json.loads(data)["evidence"]}
                fields["evidence"] = sorted(refs)
                _validate_asset_payload(fields)
                digest = hashlib.sha256(canonical(
                    [identity["asset_id"], identity["revision"], fields]
                ).encode("utf-8")).hexdigest()
                staged.append(({**identity, "digest": digest}, canonical(fields)))
            for identity, payload in staged:
                conn.execute("INSERT INTO cognitive_revisions VALUES (?,?,?,?,?)",
                             (project_id, identity["asset_id"], identity["revision"],
                              payload, identity["digest"]))
            # Persist the exact reviewed inputs and write-time formal result
            # in the same transaction as every successor. The host's review
            # is recorded as supplied; this is not authentication of consent.
            receipt = {
                "schema": ("cogcontinuum/revision-receipt/2" if bound_identity
                           else "cogcontinuum/revision-receipt/1"),
                "scope": "local_reviewed_write_only",
                "reviews": [
                    {"target": group[0][0], "successor": identity,
                     "challenges": [
                         {"challenger": f[1], "reviewed_evidence": f[4]}
                         for f in group]}
                    for group, (identity, _) in zip(groups, staged)],
                "formal_preview": (
                    {"pairs": preview_pairs, "context_refs": context_refs,
                     "assessment": assessment} if preview_pairs is not None else None),
            }
            receipt_payload = canonical(receipt)
            receipt_digest = hashlib.sha256(
                canonical([project_id, receipt]).encode("utf-8")).hexdigest()
            for identity, _ in staged:
                conn.execute("INSERT INTO cognitive_revision_receipts VALUES (?,?,?,?,?)",
                             (project_id, identity["asset_id"], identity["revision"],
                              receipt_payload, receipt_digest))
        return [identity for identity, _ in staged]

    @staticmethod
    def _validate_revision_receipt_history(receipt, index):
        """Verify an entire receipt using only the supplied exact histories."""
        if (receipt["schema"] not in ("cogcontinuum/revision-receipt/1",
                                     "cogcontinuum/revision-receipt/2")
                or receipt["scope"] != "local_reviewed_write_only"):
            raise ValueError("Invalid receipt")
        if (set(receipt) != {"schema", "scope", "reviews", "formal_preview"}
                or not isinstance(receipt["reviews"], list)
                or not 1 <= len(receipt["reviews"]) <= 16):
            raise ValueError("Invalid receipt scope")
        seen = set()
        targets = set()
        challengers = set()
        approved_pairs = set()
        pair_count = 0
        for review in receipt["reviews"]:
            if (set(review) != {"target", "successor", "challenges"}
                    or not isinstance(review["challenges"], list)
                    or not review["challenges"]):
                raise ValueError("Invalid receipt review")
            identity = review["successor"]
            key = (identity["asset_id"], identity["revision"])
            target = review["target"]
            if (key in seen or key[0] in targets or key[0] != target["asset_id"]
                    or key[1] != target["revision"] + 1):
                raise ValueError("Invalid successor")
            seen.add(key)
            targets.add(key[0])
            for item in (identity, target,
                         *(c["challenger"] for c in review["challenges"])):
                historical = index.get((item["asset_id"], item["revision"]))
                if (historical is None or type(item["revision"]) is not int
                        or _revision_identity(historical) != item):
                    raise ValueError("Missing exact history")
            prior = index[(target["asset_id"], target["revision"])]
            after = index[key]
            if (prior["kind"] == "constraint" or after["kind"] != prior["kind"]
                    or (after["statement"], after["rationale"])
                    == (prior["statement"], prior["rationale"])):
                raise ValueError("Invalid reviewed transition")
            # Verify the receipt against immutable historical pins,
            # not the present-day availability of external evidence.
            expected_refs = set()
            local_challengers = set()
            for challenge in review["challenges"]:
                if set(challenge) != {"challenger", "reviewed_evidence"}:
                    raise ValueError("Invalid receipt challenge")
                challenger = challenge["challenger"]
                pair_count += 1
                if pair_count > 16 or challenger["asset_id"] in local_challengers:
                    raise ValueError("Invalid receipt challenge count")
                local_challengers.add(challenger["asset_id"])
                challengers.add(challenger["asset_id"])
                frozen = CognitiveStore._freeze_reviewed_revision(
                    target, challenger, statement=after["statement"],
                    rationale=after["rationale"],
                    reviewed_evidence=challenge["reviewed_evidence"])
                counter = index[(challenger["asset_id"], challenger["revision"])]
                if (counter["kind"] != "counterexample"
                        or frozen[6] not in counter["evidence"]
                        or not set(frozen[5]).issubset(counter["evidence"])):
                    raise ValueError("Receipt challenge does not bind history")
                approved_pairs.add((frozen[6], frozen[7]))
                expected_refs.add(frozen[7])
                for evidence in frozen[4]:
                    if ("identity_digest" in evidence) != (receipt["schema"] == "cogcontinuum/revision-receipt/2"):
                        raise ValueError("Receipt evidence identity contract mismatch")
                    span_id, span_pin, source_pin = _span_reference(evidence["reference"])
                    if span_pin is not None and (
                            span_pin != evidence["span_digest"]
                            or source_pin != evidence["source_digest"]):
                        raise ValueError("Receipt evidence pin mismatch")
                    expected_refs.add("steelprint:{0}@{1}:{2}".format(
                        span_id, evidence["span_digest"], evidence["source_digest"]))
            if set(after["evidence"]) != expected_refs or len(after["evidence"]) != len(expected_refs):
                raise ValueError("Receipt evidence does not bind successor")
        if targets & challengers:
            raise ValueError("Receipt does not bind valid joint successors")
        preview = receipt["formal_preview"]
        if preview is not None:
            if set(preview) != {"pairs", "context_refs", "assessment"}:
                raise ValueError("Invalid receipt preview")
            pairs = _joint_review_pairs(preview["pairs"])
            refs = _formal_context_refs(preview["context_refs"], pairs)
            if not approved_pairs.issubset(set(pairs)):
                raise ValueError("Receipt preview omits approved pairs")
            selected = []
            for ref in sorted(set(refs) | {r for pair in pairs for r in pair}):
                asset = _resolve_cognitive_reference(ref, index)
                if asset is None:
                    raise ValueError("Missing receipt preview history")
                selected.append(_revision_identity(asset))
            assessment = preview["assessment"]
            if sorted(selected, key=canonical) != sorted(assessment["selected"], key=canonical):
                raise ValueError("Receipt preview scope mismatch")
            replacements = []
            for review in receipt["reviews"]:
                identity = review["successor"]
                after = index[(identity["asset_id"], identity["revision"])]
                replacements.append({"target": review["target"],
                                     "statement_digest": hashlib.sha256(
                                         after["statement"].encode("utf-8")).hexdigest()})
            if sorted(replacements, key=canonical) != sorted(
                    assessment["proposal"]["replacement_targets"], key=canonical):
                raise ValueError("Receipt preview replacement mismatch")
        return seen

    def recall_revision_receipt(self, project_id, successor_ref, *, verify_current_evidence=False):
        """Return a local reviewed-write receipt for an exact historical successor.

        Legacy, ordinary and history-only imported revisions have no receipt.
        The trusted host must authorize disclosure of the entire joint review.
        No remote access or claim of semantic validity is implied.
        Opt-in current evidence verification covers the entire joint receipt
        in the same read snapshot without returning additional evidence data.
        A historical receipt remains intact even when current evidence changes.
        """
        if type(verify_current_evidence) is not bool:
            raise ValueError("verify_current_evidence must be boolean")
        if not isinstance(successor_ref, str) or not _COGNITIVE_REF.fullmatch(successor_ref):
            return None
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            index = {}
            _verified_history(conn, project_id, revision_index=index)
            successor = _resolve_cognitive_reference(successor_ref, index)
            if successor is None:
                return None
            return self._revision_receipt_snapshot(
                conn, project_id, successor, index,
                verify_current_evidence=verify_current_evidence)

    def _revision_receipt_snapshot(self, conn, project_id, successor, index, *,
                                   verify_current_evidence=False):
        """Internal receipt verifier; caller owns the verified read snapshot."""
        row = conn.execute(
            "SELECT payload,digest FROM cognitive_revision_receipts "
            "WHERE project_id=? AND asset_id=? AND revision=?",
            (project_id, successor["asset_id"], successor["revision"])).fetchone()
        if row is None:
            return None
        try:
            receipt = json.loads(row["payload"])
            expected = hashlib.sha256(
                canonical([project_id, receipt]).encode("utf-8")).hexdigest()
            if (canonical(receipt) != row["payload"]
                    or not hmac.compare_digest(expected, row["digest"])
                    or receipt["schema"] not in ("cogcontinuum/revision-receipt/1",
                                                "cogcontinuum/revision-receipt/2")
                    or receipt["scope"] != "local_reviewed_write_only"):
                raise ValueError("Invalid receipt")
            seen = self._validate_revision_receipt_history(receipt, index)
            if (successor["asset_id"], successor["revision"]) not in seen:
                raise ValueError("Receipt does not bind successor")
            for key in seen:
                sibling = conn.execute(
                    "SELECT payload,digest FROM cognitive_revision_receipts "
                    "WHERE project_id=? AND asset_id=? AND revision=?",
                    (project_id, *key)).fetchone()
                if (sibling is None or sibling["payload"] != row["payload"]
                        or sibling["digest"] != row["digest"]):
                    raise ValueError("Incomplete joint receipt")
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError,
                RecursionError) as exc:
            raise CognitiveIntegrityError("Cognitive revision receipt integrity check failed") from None
        result = {"receipt": receipt, "digest": expected}
        if verify_current_evidence:
            result["current_evidence"] = _receipt_current_evidence(
                conn, project_id, receipt, scope="entire_local_joint_receipt")
        return result

    def _require_current_local_review(self, conn, project_id, asset, index):
        report = self._revision_receipt_snapshot(
            conn, project_id, asset, index, verify_current_evidence=True)
        if report is not None and (
                report["current_evidence"]["status"] != "verified_full_provenance"
                or not report["current_evidence"]["counts"]["verified_full_provenance"]):
            raise CognitiveIntegrityError("Current local review evidence cannot be fully verified")
        return report

    def _require_review_dependency_closure(self, conn, project_id, roots, index, *,
                                           visit=None, stop_at=None):
        """Check exact declared premises in the existing project read snapshot.

        No projection depth or compiler budget may hide a linked receipt.
        Visit each resolved revision once; never substitute its latest version
        or follow unreferenced historical ancestors.
        """
        pending = []
        seen = set()

        def enqueue(asset):
            key = (asset["asset_id"], asset["revision"])
            if key != stop_at and key not in seen:
                seen.add(key)
                pending.append(asset)

        for root in roots:
            enqueue(root)
        for asset in pending:
            report = self._require_current_local_review(conn, project_id, asset, index)
            if visit is not None:
                visit(asset, report)
                # A joint receipt also binds every reviewed predecessor and
                # challenger, even for a write without a formal preview.
                if report is not None:
                    for review in report["receipt"]["reviews"]:
                        for identity in (review["target"],
                                         *(c["challenger"] for c in review["challenges"])):
                            enqueue(index[(identity["asset_id"], identity["revision"])])
            # A bound formal preview is an explicit historical premise scope,
            # even when its references were not copied into successor evidence.
            # The receipt verifier has already checked these exact identities.
            if report is not None:
                preview = report["receipt"]["formal_preview"]
                if preview is not None:
                    for identity in preview["assessment"]["selected"]:
                        enqueue(index[(identity["asset_id"], identity["revision"])])
            for ref in asset["evidence"]:
                if not ref.startswith("cognitive:"):
                    continue
                target = _resolve_cognitive_reference(ref, index)
                if target is None or _revision_identity(target) == _revision_identity(asset):
                    raise CognitiveIntegrityError("Local review dependency cannot be resolved")
                enqueue(target)

    def review_revision_impact(self, project_id, successor_refs, *, max_depth=4,
                               max_nodes=100, max_edges=300, baseline_refs=None):
        """Review current dependents of explicitly selected new revisions.

        By default traverse each immediate predecessor. Optional exact
        baseline references select an inclusive historical starting revision
        for each successor; trace all intervening revisions before it.
        The entire request is limited to sixteen historical roots.
        Never substitute a latest revision for an exact edge. Report
        structural alerts, not semantic invalidity. The host must authorize
        the project and any subsequent revisions.
        """
        if not isinstance(successor_refs, (list, tuple)):
            raise ValueError("Explicit successor references required")
        refs = tuple(successor_refs)
        if (not 1 <= len(refs) <= 16
                or any(not isinstance(ref, str) or not _COGNITIVE_REF.fullmatch(ref)
                       for ref in refs)
                or len(set(refs)) != len(refs)):
            raise ValueError("Invalid or duplicate successor references")
        baselines = None
        if baseline_refs is not None:
            if not isinstance(baseline_refs, (list, tuple)):
                raise ValueError("Explicit baseline references required")
            baselines = tuple(baseline_refs)
            if (len(baselines) != len(refs)
                    or any(not isinstance(ref, str) or not _COGNITIVE_REF.fullmatch(ref)
                           for ref in baselines)
                    or len(set(baselines)) != len(baselines)):
                raise ValueError("Invalid or duplicate baseline references")
        for value, lower, upper in ((max_depth, 0, 16), (max_nodes, 1, 256),
                                    (max_edges, 1, 1024)):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError("Invalid dependency network bound")
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            index = {}
            latest = _verified_history(conn, project_id, revision_index=index)
            baseline_by_asset = {}
            if baselines is not None:
                for ref in baselines:
                    baseline = _resolve_cognitive_reference(ref, index)
                    if baseline is None or baseline["asset_id"] in baseline_by_asset:
                        return None
                    baseline_by_asset[baseline["asset_id"]] = baseline
            roots = []
            for ref in sorted(refs):
                successor = _resolve_cognitive_reference(ref, index)
                if (successor is None or successor != latest[successor["asset_id"]]
                        or successor["revision"] < 2):
                    return None
                key = successor["asset_id"]
                stop = successor["revision"]
                start = stop - 1
                if baselines is not None:
                    baseline = baseline_by_asset.get(key)
                    if baseline is None or baseline["revision"] >= stop:
                        return None
                    start = baseline["revision"]
                if len(roots) + stop - start > 16:
                    raise ValueError("Too many historical impact roots (maximum 16)")
                roots.extend((index[(key, revision)], successor)
                             for revision in range(start, stop))
            impacts = []
            affected = {}
            for prior, successor in roots:
                graph = _dependency_network(prior, index, latest, "dependents",
                                            max_depth, max_nodes, max_edges)
                _review_dependents(conn, project_id, graph, index, latest)
                current_dependents = []
                for node in graph["nodes"]:
                    identity = node["identity"]
                    if (identity != node["current"]
                            or identity["asset_id"] == successor["asset_id"]):
                        continue
                    current_dependents.append(identity)
                    key = (identity["asset_id"], identity["revision"])
                    entry = affected.setdefault(key, {"identity": identity, "changed_premises": []})
                    entry["changed_premises"].append(_revision_identity(prior))
                impacts.append({"previous": _revision_identity(prior),
                                "successor": _revision_identity(successor),
                                "dependents": graph,
                                "current_dependents": current_dependents})
            truncated = any(item["dependents"]["truncated"] for item in impacts)
            return {"impacts": impacts,
                    "affected_current": [affected[key] for key in sorted(affected)],
                    "graph_truncated": truncated,
                    "status": ("review_required" if affected or truncated
                               else "no_current_dependents_found"),
                    "semantic_validity": "not_assessed"}

    def recall_revision(self, project_id, reference, *, verify_local_reviews=False):
        """Read an exact revision and its direct dependency identities locally.

        Trusted host must authorize project access. No automatic traversal,
        substitution of the latest revision, or remote permission is implied.
        Missing, malformed and digest-mismatched references return None.
        Integrity failures in stored histories propagate instead.
        Opt-in local review verification checks all exact declared dependencies
        and rejects unresolved links or stale, unresolved or legacy receipts.
        Absence of a local receipt is not an assurance of validity.
        """
        if type(verify_local_reviews) is not bool:
            raise ValueError("verify_local_reviews must be boolean")
        if not isinstance(reference, str) or not _COGNITIVE_REF.fullmatch(reference):
            return None
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            index = {}
            latest = _verified_history(conn, project_id, revision_index=index)
            asset = _resolve_cognitive_reference(reference, index)
            if asset is None:
                return None
            if verify_local_reviews:
                self._require_review_dependency_closure(conn, project_id, [asset], index)
            dependencies = _direct_dependencies(asset, index, latest)
            return {"asset": {**asset,
                              "revision_lineage": _lineage(asset, index),
                              "evidence_details": _resolve_evidence(conn, project_id, asset["evidence"])},
                    "current": _revision_identity(latest[asset["asset_id"]]),
                    "dependencies": dependencies}

    def dependency_network(self, project_id, reference, *, direction="dependencies",
                           max_depth=4, max_nodes=100, max_edges=300, include_review=False):
        """Inspect exact declared links in one authorized local project.

        Edges always point from the declaring revision to its referenced
        revision, even in reverse (dependents) traversal. Historical nodes
        are never substituted by current ones. Only identities are returned;
        this is structural impact discovery, not proof of semantic invalidity.
        Bounds apply to the output, not verification of the project history.
        Opt-in forward review reports structural alerts for returned nodes
        without disclosing their evidence text or granting mutation authority.
        """
        if type(include_review) is not bool:
            raise ValueError("include_review must be boolean")
        if include_review and direction != "dependencies":
            raise ValueError("Review requires forward dependency traversal")
        if direction not in ("dependencies", "dependents"):
            raise ValueError("Unknown dependency direction")
        for value, lower, upper in ((max_depth, 0, 16), (max_nodes, 1, 256),
                                    (max_edges, 1, 1024)):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError("Invalid dependency network bound")
        if not isinstance(reference, str) or not _COGNITIVE_REF.fullmatch(reference):
            return None
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN")
            index = {}
            latest = _verified_history(conn, project_id, revision_index=index)
            root = _resolve_cognitive_reference(reference, index)
            if root is None:
                return None

            graph = _dependency_network(root, index, latest, direction,
                                        max_depth, max_nodes, max_edges)
            if include_review:
                graph["review"] = _dependency_review(conn, project_id, graph, index, latest)
            return graph

    def recall(self, project_id, task, limit=10, *, include_dependencies=False, network_depth=None,
               include_review=False, formal_refs=None, verify_local_reviews=False,
               include_responsibility=False, _conn=None):
        """Optionally check candidates and their exact declared dependency closure.

        This is a local integrity guard, not semantic validation or a claim
        that every candidate has a local receipt. No receipt data is projected.
        Responsibility is an explicit trusted-host opt-in, never an authorization.
        Its current exact bindings are mandatory, outside the optional limit.
        """
        if type(include_responsibility) is not bool:
            raise ValueError("include_responsibility must be boolean")
        if type(verify_local_reviews) is not bool:
            raise ValueError("verify_local_reviews must be boolean")
        if formal_refs is not None:
            formal_refs = _formal_context_refs(formal_refs, ())
            if not formal_refs:
                raise ValueError("Explicit formal assessment scope required")
        if type(include_review) is not bool:
            raise ValueError("include_review must be boolean")
        if include_review and network_depth is None:
            raise ValueError("Review requires network_depth")
        if type(include_dependencies) is not bool:
            raise ValueError("include_dependencies must be boolean")
        if network_depth is not None and (type(network_depth) is not int or not 0 <= network_depth <= 16):
            raise ValueError("Invalid network_depth")
        if network_depth is not None and not include_dependencies:
            raise ValueError("Network projection requires include_dependencies")
        # Only the local governor supplies its own active write transaction.
        # Preserve the ordinary recall transaction contract by default.
        from contextlib import nullcontext
        conn = self.db.conn
        if _conn is None:
            self._init()
        elif _conn is not conn or not conn.in_transaction or not include_responsibility:
            raise ValueError("Invalid local responsibility transaction")
        else:
            self._init_schema(conn)
        with conn if _conn is None else nullcontext():
            if _conn is None:
                conn.execute("BEGIN")
            if include_responsibility:
                # Local import avoids a module cycle. Reuse the ledger verifier
                # with this recall's exact revision index, not restore()'s separate transaction.
                from .responsibility import _schema, _verify, _projection, _ref, _require_project
                _require_project(conn, project_id)
                _schema(conn)
            revision_index = {}
            latest = _verified_history(conn, project_id, revision_index=revision_index)
            assets = list(latest.values())
            required = sorted((a for a in assets if a["kind"]=="constraint"),key=lambda a:a["asset_id"])
            responsibility = None
            mandatory = []
            if include_responsibility:
                responsibility = _projection(_verify(conn, project_id, revision_index), latest)
                if responsibility is None:
                    raise ValueError("No active responsibility")
                if responsibility["stale_cognitive_refs"] or responsibility["constraints_changed"]:
                    raise ValueError("Responsibility bindings changed; explicit review required")
                bound = set(responsibility["cognitive_refs"])
                mandatory = sorted((a for a in assets if a["kind"] != "constraint" and _ref(a) in bound),
                                   key=lambda a: a["asset_id"])
            mandatory_ids = {a["asset_id"] for a in mandatory}
            query_terms = _terms(task)
            ranked = []
            for asset in assets:
                if asset["kind"] == "constraint" or asset["asset_id"] in mandatory_ids:
                    continue
                score = _rank(asset, task, query_terms)
                if score is not None:
                    ranked.append((score, asset))
            ranked.sort(key=lambda pair: (*(-n for n in pair[0]), pair[1]["asset_id"]))
            optional = mandatory + [asset for _, asset in ranked[:max(0, min(100, limit))]]
            selected = required + optional
            if verify_local_reviews:
                self._require_review_dependency_closure(conn, project_id, selected, revision_index)
            formal_report = None
            if formal_refs is not None:
                # No hidden premises or cross-project lookup: the caller's
                # explicit scope must be among the ranked optional candidates.
                available = {"cognitive:{asset_id}@{revision}:{digest}".format(**a)
                             for a in optional}
                if not set(formal_refs).issubset(available):
                    raise ValueError("Formal scope is not in current recalled candidates")
                # Compute before adding recall projections, in the same read
                # transaction and verified revision/evidence snapshot.
                formal_report = self._assess_joint_logic_snapshot(
                    conn, project_id, (), None, revision_index, latest, formal_refs)
                if formal_report is None:
                    raise CognitiveIntegrityError("Formal scope could not be verified")
            for asset in selected:
                asset["revision_lineage"] = _lineage(asset, revision_index)
                asset["evidence_details"] = _resolve_evidence(conn, project_id, asset["evidence"])
                if include_dependencies:
                    asset["dependencies"] = _direct_dependencies(asset, revision_index, latest)
                if network_depth is not None:
                    asset["dependency_network"] = _dependency_network(
                        asset, revision_index, latest, "dependencies", network_depth, 100, 300)
                    if include_review:
                        graph = asset["dependency_network"]
                        graph["review"] = _dependency_review(conn, project_id, graph, revision_index, latest)
            graph_targets = {
                (identity["asset_id"], identity["revision"], identity["digest"])
                for asset in selected
                for node in asset.get("dependency_network", {}).get("nodes", [])
                for identity in (node["identity"],)
            }
            conflicts = _declared_conflicts(
                assets, revision_index, {a["asset_id"] for a in selected}, graph_targets)
            result = {"constraints": required, "context": optional,
                      "conflicts": conflicts,
                      "conflict_status": "explicit counterexample links only; semantic contradiction and resolution are not verified",
                      "evidence_status": "local span integrity checked; source authenticity and claim entailment are not verified"}
            if formal_refs is not None:
                result["formal_assessment"] = formal_report
            if include_responsibility:
                result["responsibility"] = responsibility
            return result
