# -*- coding: utf-8 -*-
"""Memory Steelprint: provenance, conflict detection, grounding, and evaluation."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from typing import Any

from .db import MemoryDB, _now, _uid


_WORD_RE = re.compile(r"[A-Za-z0-9_]+", re.UNICODE)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_NUMBER_RE = re.compile(r"[+-]?\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?%?")
# A dot between digits belongs to a numeric/version literal, not a sentence.
# Keep terminal punctuation and real sentence boundaries for claim coverage.
_SENTENCE_RE = re.compile(r"(?:[^。！？.!?\n]|(?<=\d)\.(?=\d))+[。！？.!?]?")
_NEGATIONS = {
    "不", "不是", "不能", "没有", "并非", "禁止", "never", "not", "no",
    "cannot", "can't", "mustn't", "without", "disabled", "false",
}


def _hash(*parts: Any) -> str:
    payload = "\x1f".join(str(part or "") for part in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _valid_source_metadata(source_id, uri, version, digest) -> bool:
    return (
        all(isinstance(value, str) for value in (source_id, uri, version, digest))
        and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
    )


_LOCATION_FIELDS = ("page_number", "paragraph_number", "section_title",
                    "line_start", "line_end", "char_start", "char_end")


def _validate_location(location):
    if not isinstance(location, dict) or set(location) != set(_LOCATION_FIELDS):
        raise ValueError("Invalid evidence location fields")
    if not isinstance(location["section_title"], str):
        raise ValueError("Invalid evidence section title")
    for key in _LOCATION_FIELDS:
        if key == "section_title":
            continue
        value = location[key]
        if value is not None and (type(value) is not int or not 0 <= value <= 2**63 - 1):
            raise ValueError("Invalid evidence location coordinate")
    for start, end in (("line_start", "line_end"), ("char_start", "char_end")):
        if (location[start] is not None and location[end] is not None
                and location[start] > location[end]):
            raise ValueError("Invalid evidence location range")


def _valid_local_span(row, span_hash: str) -> bool:
    """Match the cognitive recall/Passport structural integrity boundary."""
    try:
        _validate_location({key: row[key] for key in _LOCATION_FIELDS})
    except ValueError:
        return False
    quote, source_digest = row["quoted_text"], row["source_content_hash"]
    return (
        isinstance(quote, str) and bool(quote.strip())
        and _valid_source_metadata(row["source_id"], row["uri"], row["version"], source_digest)
        and isinstance(row["locator"], str)
        and _hash(quote) == span_hash
    )


def _stamp_digest(memory_id: str, revision: int, content: str, evidence_id: str,
                  span_hash: str, subject: str, predicate: str, obj: str,
                  support_type: str) -> str:
    # Structured encoding avoids delimiter ambiguity and binds the revision.
    payload = json.dumps([memory_id, revision, content, evidence_id, span_hash,
                          subject, predicate, obj, support_type],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _bound_stamp_digest(memory_id: str, revision: int, content: str,
                        evidence_id: str, span_hash: str, evidence, *claim: str) -> str:
    """Bind new stamps to the cited provenance and precise location.

    Trust is deliberately excluded: it is mutable local evaluation policy.
    The digest detects inconsistent records, not an attacker who can rewrite
    both the records and their unkeyed hashes.
    """
    prior = _stamp_digest(memory_id, revision, content, evidence_id, span_hash, *claim)
    identity = [evidence[key] for key in (
        "source_id", "uri", "version", "source_content_hash", "locator", *_LOCATION_FIELDS,
    )]
    payload = json.dumps(["steelprint:bound-provenance:v1", prior, identity],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _stamp_integrity_status(memory_id, revision, content, evidence_id,
                            span_hash, evidence, stamp_hash, claim):
    """Classify existing hashes without upgrading legacy commitments."""
    if stamp_hash == _bound_stamp_digest(
            memory_id, revision, content, evidence_id, span_hash, evidence, *claim):
        return "verified_full_provenance"
    if stamp_hash == _stamp_digest(
            memory_id, revision, content, evidence_id, span_hash, *claim):
        return "legacy_digests_only"
    if revision == 0 and stamp_hash == _hash(
            memory_id, content, evidence_id, span_hash, *claim):
        return "legacy_digests_only"
    return "integrity_mismatch"


_HISTORICAL_SNAPSHOT_SCHEMA = "cogcontinuum/steelprint-history/1"
_SNAPSHOT_EVIDENCE_FIELDS = (
    "quoted_text", "source_id", "uri", "version", "source_content_hash",
    "locator", *_LOCATION_FIELDS,
)


def _historical_snapshot_digest(payload):
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")).hexdigest()


def validate_historical_snapshot(bundle, *, expected_digest):
    """Verify a detached, explicitly disclosed snapshot; never grant local authority."""
    if (not isinstance(bundle, dict) or set(bundle) != {"payload", "digest"}
            or not isinstance(expected_digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", expected_digest) is None):
        raise ValueError("Invalid historical snapshot envelope")
    payload = bundle["payload"]
    fields = {"schema", "project_id_at_export", "memory_id", "revision", "stamp_id", "content",
              "evidence_id", "span_digest", "evidence", "claim", "stamp_digest"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise ValueError("Invalid historical snapshot fields")
    if (payload["schema"] != _HISTORICAL_SNAPSHOT_SCHEMA
            or not all(isinstance(payload[k], str) and payload[k]
                       for k in ("project_id_at_export", "memory_id", "stamp_id", "evidence_id"))
            or type(payload["revision"]) is not int
            or not 0 <= payload["revision"] <= 2**63 - 1
            or not isinstance(payload["content"], str)
            or not all(isinstance(payload[k], str)
                       and re.fullmatch(r"[0-9a-f]{64}", payload[k])
                       for k in ("span_digest", "stamp_digest"))
            or not isinstance(payload["claim"], list)
            or len(payload["claim"]) != 4
            or not all(isinstance(v, str) for v in payload["claim"])):
        raise ValueError("Invalid historical snapshot identity")
    evidence = payload["evidence"]
    if (not isinstance(evidence, dict)
            or set(evidence) != set(_SNAPSHOT_EVIDENCE_FIELDS)
            or not _valid_local_span(evidence, payload["span_digest"])):
        raise ValueError("Invalid historical snapshot evidence")
    if not (bundle["digest"] == expected_digest == _historical_snapshot_digest(payload)):
        raise ValueError("Historical snapshot digest mismatch")
    if _stamp_integrity_status(
            payload["memory_id"], payload["revision"], payload["content"],
            payload["evidence_id"], payload["span_digest"], evidence,
            payload["stamp_digest"], tuple(payload["claim"])) != "verified_full_provenance":
        raise ValueError("Historical snapshot requires full provenance")
    return {"scope": "detached_history_not_active",
            "status": "verified_full_provenance", "semantic_validity": "not_assessed"}


def _tokens(text: str) -> set[str]:
    tokens = {
        token.casefold() for token in _WORD_RE.findall(text or "") if len(token) > 1
    }
    for run in _CJK_RE.findall(text or ""):
        tokens.update(run[index:index + 2] for index in range(max(0, len(run) - 1)))
        if len(run) == 1:
            tokens.add(run)
    return tokens


def _normal(text: str) -> str:
    return " ".join((text or "").casefold().split())


def _polarity(text: str) -> int:
    lowered = _normal(text)
    english = set(_WORD_RE.findall(lowered))
    chinese_negations = {"不", "不是", "不能", "没有", "并非", "禁止", "禁用"}
    english_negations = _NEGATIONS - chinese_negations
    return -1 if (
        any(term in lowered for term in chinese_negations)
        or bool(english & english_negations)
    ) else 1


def _overlap(left: str, right: str) -> float:
    a = _tokens(left)
    b = _tokens(right)
    if not a:
        return 0.0
    return len(a & b) / len(a)


def _ordered_quantities_match(required: list[str], quote: str) -> bool:
    """Require distinct literal occurrences in order; not semantic entailment."""
    index = 0
    for candidate in _NUMBER_RE.findall(quote):
        if index == len(required):
            break
        if candidate == required[index]:
            index += 1
    return index == len(required)


def _claim_evidence_ids(claim: dict) -> list[str]:
    raw = claim.get("evidence_ids", [])
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple, set)):
        return []
    return [str(item) for item in raw if str(item).strip()]


def _strict_sentence_key(text: str) -> str:
    return " ".join(text.split())


def _strict_sentence_claims(sentences: list[str], claims) -> list[dict]:
    """Project caller citations onto actual answer sentences, not extra claims."""
    # Keep case-sensitive text (e.g. unit symbols and identifiers); ignore
    # only incidental whitespace. Caller sentence indices confer no authority.
    by_text = {_strict_sentence_key(sentence): {} for sentence in sentences}
    for claim in claims or []:
        if not isinstance(claim, dict) or not isinstance(claim.get("text"), str):
            continue
        target = by_text.get(_strict_sentence_key(claim["text"]))
        if target is not None:
            for evidence_id in _claim_evidence_ids(claim):
                target[evidence_id] = None
    return [
        {"text": sentence, "sentence_index": index, "factual": True,
         "evidence_ids": list(by_text[_strict_sentence_key(sentence)])}
        for index, sentence in enumerate(sentences)
    ]


def _finite_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if number != number or number in {float("inf"), float("-inf")}:
        return default
    return number


def _safe_json(value: Any, default: Any) -> Any:
    if isinstance(value, type(default)):
        return value
    try:
        parsed = json.loads(value or "")
    except (json.JSONDecodeError, TypeError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


class MemorySteelprint:
    """Attach evidence to memory and enforce grounded answer policies."""

    def __init__(self, db: MemoryDB) -> None:
        self.db = db

    @contextmanager
    def _conflict_write_transaction(self):
        """Own a complete Steelprint write without touching a host transaction."""
        conn = self.db.conn
        if conn.in_transaction:
            raise ValueError("Steelprint operation requires its own transaction")
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def register_source(
        self,
        project_id: str,
        uri: str,
        title: str = "",
        source_type: str = "document",
        version: str = "",
        content: str = "",
        content_hash: str = "",
        trust_score: float = 0.8,
        metadata: dict | None = None,
    ) -> dict:
        with self._conflict_write_transaction():
            if not isinstance(content_hash, str) or not isinstance(content, str):
                raise ValueError("Source content and content_hash must be text.")
            digest = content_hash or _hash(content)
            if not _valid_source_metadata(project_id, uri, version, digest):
                raise ValueError("Invalid source metadata or SHA-256 digest.")
            existing = self.db.conn.execute(
                """SELECT * FROM provenance_sources
                   WHERE project_id=? AND uri=? AND version=? AND content_hash=?""",
                (project_id, uri, version, digest),
            ).fetchone()
            if existing:
                return dict(existing)
            source_id = _uid()
            self.db.conn.execute(
                """INSERT INTO provenance_sources
                   (id, project_id, source_type, uri, title, version, content_hash,
                    trust_score, metadata, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    source_id, project_id, source_type, uri, title, version, digest,
                    max(0.0, min(1.0, _finite_float(trust_score, 0.8))),
                    json.dumps(metadata or {}, ensure_ascii=False), _now(),
                ),
            )
            return self.get_source(source_id)

    def get_source(self, source_id: str) -> dict:
        row = self.db.conn.execute(
            "SELECT * FROM provenance_sources WHERE id=?", (source_id,)
        ).fetchone()
        return dict(row) if row else {}

    def add_evidence(
        self,
        source_id: str,
        quoted_text: str,
        page_number: int | None = None,
        paragraph_number: int | None = None,
        section_title: str = "",
        line_start: int | None = None,
        line_end: int | None = None,
        char_start: int | None = None,
        char_end: int | None = None,
        locator: str = "",
        metadata: dict | None = None,
    ) -> dict:
        with self._conflict_write_transaction():
            if not isinstance(source_id, str):
                raise ValueError("Source ID must be text.")
            source = self.get_source(source_id)
            if not source:
                raise ValueError(f"Unknown provenance source '{source_id}'.")
            if not _valid_source_metadata(source_id, source["uri"], source["version"],
                                          source["content_hash"]):
                raise ValueError("Invalid source metadata or SHA-256 digest.")
            if not isinstance(quoted_text, str) or not isinstance(locator, str):
                raise ValueError("Evidence quotation and locator must be text.")
            text = quoted_text.strip()
            if not text:
                raise ValueError("quoted_text cannot be empty.")
            _validate_location({
                "page_number": page_number, "paragraph_number": paragraph_number,
                "section_title": section_title, "line_start": line_start,
                "line_end": line_end, "char_start": char_start, "char_end": char_end,
            })
            evidence_id = _uid()
            digest = _hash(text)
            self.db.conn.execute(
                """INSERT INTO evidence_spans
                   (id, source_id, page_number, paragraph_number, section_title,
                    line_start, line_end, char_start, char_end, quoted_text,
                    content_hash, locator, metadata, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    evidence_id, source_id, page_number, paragraph_number, section_title,
                    line_start, line_end, char_start, char_end, text, digest, locator,
                    json.dumps(metadata or {}, ensure_ascii=False), _now(),
                ),
            )
            return self.get_evidence(evidence_id)

    def get_evidence(self, evidence_id: str) -> dict:
        row = self.db.conn.execute(
            """SELECT e.*, s.uri, s.title AS source_title, s.version,
                      s.trust_score, s.content_hash AS source_content_hash
               FROM evidence_spans e
               JOIN provenance_sources s ON s.id=e.source_id
               WHERE e.id=?""",
            (evidence_id,),
        ).fetchone()
        return dict(row) if row else {}

    def _project_evidence(self, project_id: str, evidence_id: str) -> dict:
        """Resolve an intact local span; foreign, missing and damaged spans are unusable."""
        row = self.db.conn.execute(
            """SELECT e.*, s.uri, s.title AS source_title, s.version,
                      s.trust_score, s.content_hash AS source_content_hash
               FROM evidence_spans e
               JOIN provenance_sources s ON s.id=e.source_id
               WHERE e.id=? AND s.project_id=?""",
            (evidence_id, project_id),
        ).fetchone()
        if row is None or not _valid_local_span(row, row["content_hash"]):
            return {}
        return dict(row)

    def stamp_memory(
        self,
        memory_id: str,
        evidence_ids: list[str],
        claim_subject: str = "",
        claim_predicate: str = "",
        claim_object: str = "",
        support_type: str = "supports",
        entailment_score: float = 1.0,
    ) -> dict:
        with self._conflict_write_transaction():
            return self._stamp_memory_in_transaction(
                memory_id, evidence_ids, claim_subject, claim_predicate,
                claim_object, support_type, entailment_score,
            )

    def _stamp_memory_in_transaction(
        self, memory_id: str, evidence_ids: list[str], claim_subject: str,
        claim_predicate: str, claim_object: str, support_type: str,
        entailment_score: float,
    ) -> dict:
        memory = self.db.get_memory(memory_id)
        if not memory:
            raise ValueError(f"Unknown memory '{memory_id}'.")
        if not evidence_ids:
            raise ValueError("At least one evidence_id is required.")
        # Validate the entire batch before writing any stamp.
        resolved = []
        for evidence_id in evidence_ids:
            evidence = self._project_evidence(memory["project_id"], evidence_id)
            if not evidence:
                raise ValueError("Evidence unavailable in the memory project.")
            resolved.append(evidence)
        for evidence in resolved:
            evidence_id = evidence["id"]
            stamp_hash = _bound_stamp_digest(
                memory_id, memory["steelprint_revision"], memory["content"],
                evidence_id, evidence["content_hash"], evidence,
                claim_subject, claim_predicate, claim_object, support_type,
            )
            stamp_id = _uid()
            self.db.conn.execute(
                """INSERT OR IGNORE INTO memory_steelprints
                   (id, memory_id, evidence_id, claim_subject, claim_predicate,
                    claim_object, support_type, entailment_score, steelprint_hash,
                    memory_revision, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    stamp_id, memory_id, evidence_id, claim_subject, claim_predicate,
                    claim_object, support_type,
                    max(0.0, min(1.0, _finite_float(entailment_score, 1.0))),
                    stamp_hash, memory["steelprint_revision"], _now(),
                ),
            )
        stamps = self.get_memory_steelprint(memory_id)["evidence"]
        # INSERT OR IGNORE may encounter a historical stamp whose evidence
        # has changed. Never report a successful stamp for an unusable row.
        requested = {(item["id"], claim_subject, claim_predicate, claim_object, support_type)
                     for item in resolved}
        active = {(item["evidence_id"], item["claim_subject"], item["claim_predicate"],
                   item["claim_object"], item["support_type"]) for item in stamps}
        if not requested.issubset(active):
            raise ValueError("Existing stamp does not match current evidence or claim.")
        conflicts = self._detect_conflicts_in_transaction(memory["project_id"], memory_id=memory_id)
        return {
            "memory_id": memory_id,
            "steelprinted": True,
            "evidence": stamps,
            "conflicts": conflicts,
        }

    def get_memory_steelprint(self, memory_id: str) -> dict:
        rows = self.db.conn.execute(
            """SELECT ms.*, e.quoted_text, e.page_number, e.paragraph_number,
                      e.section_title, e.line_start, e.line_end, e.char_start, e.char_end, e.locator,
                      s.uri, s.title AS source_title, s.version, s.trust_score,
                      e.content_hash AS span_content_hash,
                      e.source_id, s.content_hash AS source_content_hash,
                      m.content AS memory_content
               FROM memory_steelprints ms
               JOIN memories m ON m.id=ms.memory_id
               JOIN evidence_spans e ON e.id=ms.evidence_id
               JOIN provenance_sources s ON s.id=e.source_id
               WHERE ms.memory_id=? AND s.project_id=m.project_id
                  AND ms.memory_revision=m.steelprint_revision
               ORDER BY ms.created_at""",
            (memory_id,),
        ).fetchall()
        evidence = []
        for row in rows:
            item = dict(row)
            digest = item.pop("span_content_hash")
            content = item.pop("memory_content")
            if not _valid_local_span(item, digest):
                continue
            claim = (item["claim_subject"], item["claim_predicate"],
                     item["claim_object"], item["support_type"])
            status = _stamp_integrity_status(
                memory_id, item["memory_revision"], content, item["evidence_id"],
                digest, item, item["steelprint_hash"], claim)
            # Keep the existing public stamp disclosure unchanged.
            for key in ("source_id", "source_content_hash", "char_start", "char_end"):
                item.pop(key)
            if status != "integrity_mismatch":
                evidence.append(item)
        return {"memory_id": memory_id, "evidence": evidence}

    def audit_historical_stamp(self, project_id: str, memory_id: str,
                               revision: int, stamp_id: str, *, historical_content: str) -> dict:
        """Local-host-only comparison using an explicitly supplied historical body.

        Never retain or return that body, reactivate a stamp, or authorize transfer.
        Current project membership is checked; historical membership and semantic
        validity are not established by an unkeyed commitment.
        """
        if (not all(isinstance(v, str) and v for v in (project_id, memory_id, stamp_id))
                or type(revision) is not int or not 0 <= revision <= 2**63 - 1
                or not isinstance(historical_content, str)):
            raise ValueError("Invalid historical stamp audit arguments")
        row = self._historical_stamp_row(project_id, memory_id, revision, stamp_id)
        status = "unresolved"
        if row is not None:
            digest = row["span_content_hash"]
            if not _valid_local_span(row, digest):
                status = "integrity_mismatch"
            else:
                claim = (row["claim_subject"], row["claim_predicate"],
                         row["claim_object"], row["support_type"])
                status = _stamp_integrity_status(
                    memory_id, revision, historical_content, row["evidence_id"],
                    digest, row, row["steelprint_hash"], claim)
        return {"scope": "historical_stamp_not_active",
                "status": status, "semantic_validity": "not_assessed"}

    def _historical_stamp_row(self, project_id, memory_id, revision, stamp_id):
        # One SELECT establishes the current project and evidence snapshot.
        return self.db.conn.execute(
            """SELECT ms.*, e.quoted_text, e.content_hash AS span_content_hash,
                      e.locator, e.source_id, e.page_number, e.paragraph_number,
                      e.section_title, e.line_start, e.line_end, e.char_start, e.char_end,
                      s.uri, s.version, s.content_hash AS source_content_hash
               FROM memory_steelprints ms
               JOIN memories m ON m.id=ms.memory_id
               JOIN evidence_spans e ON e.id=ms.evidence_id
               JOIN provenance_sources s ON s.id=e.source_id
               WHERE m.project_id=? AND s.project_id=m.project_id
                 AND ms.memory_id=? AND ms.id=? AND ms.memory_revision=?
                 AND ms.memory_revision<m.steelprint_revision""",
            (project_id, memory_id, stamp_id, revision),
        ).fetchone()

    def _historical_snapshot(self, project_id, memory_id, revision, stamp_id, *,
                             historical_content, disclose_evidence):
        if disclose_evidence is not True:
            raise ValueError("Explicit historical evidence disclosure required")
        if (not all(isinstance(v, str) and v for v in (project_id, memory_id, stamp_id))
                or type(revision) is not int or not 0 <= revision <= 2**63 - 1
                or not isinstance(historical_content, str)):
            raise ValueError("Invalid historical stamp audit arguments")
        row = self._historical_stamp_row(project_id, memory_id, revision, stamp_id)
        if row is None:
            raise ValueError("Historical stamp unavailable")
        payload = {
            "schema": _HISTORICAL_SNAPSHOT_SCHEMA,
            "project_id_at_export": project_id,
            "memory_id": memory_id, "revision": revision, "stamp_id": stamp_id,
            "content": historical_content, "evidence_id": row["evidence_id"],
            "span_digest": row["span_content_hash"],
            "evidence": {key: row[key] for key in _SNAPSHOT_EVIDENCE_FIELDS},
            "claim": [row[key] for key in ("claim_subject", "claim_predicate",
                                          "claim_object", "support_type")],
            "stamp_digest": row["steelprint_hash"],
        }
        bundle = {"payload": payload, "digest": _historical_snapshot_digest(payload)}
        validate_historical_snapshot(bundle, expected_digest=bundle["digest"])
        return bundle

    def prepare_historical_snapshot(self, project_id, memory_id, revision, stamp_id, *,
                                     historical_content, disclose_evidence):
        """Trusted local host: prepare an exact disclosure without returning text."""
        bundle = self._historical_snapshot(
            project_id, memory_id, revision, stamp_id,
            historical_content=historical_content, disclose_evidence=disclose_evidence)
        return {"digest": bundle["digest"], "scope": "explicit_historical_disclosure"}

    def export_historical_snapshot(self, project_id, memory_id, revision, stamp_id, *,
                                    historical_content, disclose_evidence, expected_digest):
        """Recheck the selected inactive stamp before returning authorized content."""
        bundle = self._historical_snapshot(
            project_id, memory_id, revision, stamp_id,
            historical_content=historical_content, disclose_evidence=disclose_evidence)
        validate_historical_snapshot(bundle, expected_digest=expected_digest)
        return bundle

    @staticmethod
    def _objects_conflict(left: str, right: str) -> bool:
        a = _normal(left)
        b = _normal(right)
        if not a or not b or a == b:
            return False
        if _polarity(a) != _polarity(b):
            return True
        exclusive = {
            ("enabled", "disabled"), ("true", "false"), ("allow", "deny"),
            ("允许", "禁止"), ("启用", "禁用"), ("是", "不是"),
        }
        return any(x in a and y in b or y in a and x in b for x, y in exclusive)

    def _live_conflict_candidates(
        self, project_id: str, memory_id: str | None = None,
    ) -> list[dict]:
        """Only active, project-local pairs with intact cited spans can conflict."""
        params: list[Any] = [project_id]
        scope = ""
        if memory_id:
            scope = "AND (a.memory_id=? OR b.memory_id=?)"
            params.extend([memory_id, memory_id])
        rows = self.db.conn.execute(
            f"""SELECT a.memory_id AS memory_id_a, b.memory_id AS memory_id_b,
                       a.claim_subject, a.claim_predicate,
                       a.claim_object AS object_a, b.claim_object AS object_b,
                       a.evidence_id AS evidence_id_a, b.evidence_id AS evidence_id_b,
                       a.id AS stamp_id_a, b.id AS stamp_id_b,
                       a.memory_revision AS memory_revision_a,
                       b.memory_revision AS memory_revision_b
                FROM memory_steelprints a
                JOIN memories ma ON ma.id=a.memory_id
                JOIN memory_steelprints b
                  ON a.claim_subject=b.claim_subject
                 AND a.claim_predicate=b.claim_predicate
                 AND a.memory_id < b.memory_id
                JOIN memories mb ON mb.id=b.memory_id
                WHERE ma.project_id=? AND mb.project_id=ma.project_id
                  AND ma.status='active' AND mb.status='active'
                  AND a.memory_revision=ma.steelprint_revision
                  AND b.memory_revision=mb.steelprint_revision
                  AND a.claim_subject<>'' AND a.claim_predicate<>'' {scope}
                ORDER BY a.memory_id, b.memory_id, a.claim_subject, a.claim_predicate,
                         a.id, b.id""",
            params,
        ).fetchall()
        detected = []
        valid_stamps: dict[str, set[str]] = {}
        for row in rows:
            item = dict(row)
            if not self._objects_conflict(item["object_a"], item["object_b"]):
                continue
            valid = True
            for side in ("a", "b"):
                mid = item["memory_id_" + side]
                if mid not in valid_stamps:
                    valid_stamps[mid] = {
                        stamp["id"] for stamp in self.get_memory_steelprint(mid)["evidence"]
                    }
                if item["stamp_id_" + side] not in valid_stamps[mid]:
                    valid = False
            if not valid:
                continue
            explanation = (
                f"{item['claim_subject']} / {item['claim_predicate']} has incompatible "
                f"values: {item['object_a']} <> {item['object_b']}."
            )
            detected.append({**item, "severity": 0.9, "explanation": explanation})
        return detected

    @staticmethod
    def _conflict_key(item: dict) -> tuple:
        return (item["memory_id_a"], item["memory_id_b"],
                item["claim_subject"], item["claim_predicate"],
                item["memory_revision_a"], item["memory_revision_b"],
                item["stamp_id_a"], item["stamp_id_b"])

    def detect_conflicts(self, project_id: str, memory_id: str | None = None) -> list[dict]:
        with self._conflict_write_transaction():
            return self._detect_conflicts_in_transaction(project_id, memory_id)

    def _detect_conflicts_in_transaction(
        self, project_id: str, memory_id: str | None = None,
    ) -> list[dict]:
        detected = []
        for item in self._live_conflict_candidates(project_id, memory_id):
            self.db.conn.execute(
                """INSERT OR IGNORE INTO memory_conflicts
                   (id, project_id, memory_id_a, memory_id_b, claim_subject,
                    claim_predicate, severity, explanation, detected_at,
                    memory_revision_a, memory_revision_b, stamp_id_a, stamp_id_b)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    _uid(), project_id, item["memory_id_a"], item["memory_id_b"],
                    item["claim_subject"], item["claim_predicate"],
                    item["severity"], item["explanation"], _now(),
                    item["memory_revision_a"], item["memory_revision_b"],
                    item["stamp_id_a"], item["stamp_id_b"],
                ),
            )
            detected.append({k: v for k, v in item.items()
                             if k not in {"evidence_id_a", "evidence_id_b"}})
        return detected

    def _stored_conflicts(self, project_id: str, status: str) -> list[dict]:
        # Legacy rows retain their original status, but cannot authorize
        # or suppress a specific pair. They are available for historical review.
        condition = "c.stamp_id_a='' AND c.stamp_id_b=''" if status == "legacy" else "c.status=?"
        params = (project_id,) if status == "legacy" else (project_id, status)
        rows = self.db.conn.execute(
            f"""SELECT c.* FROM memory_conflicts c
               JOIN memories ma ON ma.id=c.memory_id_a
               JOIN memories mb ON mb.id=c.memory_id_b
               WHERE c.project_id=? AND {condition}
                 AND ma.project_id=c.project_id AND mb.project_id=c.project_id
               ORDER BY c.severity DESC, c.detected_at DESC""",
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def list_conflicts(self, project_id: str, status: str = "open") -> list[dict]:
        rows = self._stored_conflicts(project_id, status)
        if status != "open" or not rows:
            return rows
        # Keep historical records and explicit review decisions unchanged.
        # An open conflict is actionable only while a valid pair still exists.
        live = {}
        for candidate in self._live_conflict_candidates(project_id):
            live.setdefault(self._conflict_key(candidate), candidate)
        return [
            {**row, "explanation": live[self._conflict_key(row)]["explanation"]}
            for row in rows if self._conflict_key(row) in live
        ]

    def resolve_conflict(self, conflict_id: str, status: str = "resolved") -> dict:
        if status not in {"resolved", "dismissed", "open"}:
            raise ValueError("status must be open, resolved, or dismissed.")
        with self._conflict_write_transaction():
            resolved_at = None if status == "open" else _now()
            self.db.conn.execute(
                "UPDATE memory_conflicts SET status=?, resolved_at=? WHERE id=?",
                (status, resolved_at, conflict_id),
            )
            row = self.db.conn.execute(
                "SELECT * FROM memory_conflicts WHERE id=?", (conflict_id,)
            ).fetchone()
            return dict(row) if row else {}

    def _verify_claim(self, text: str, evidence: list[dict]) -> dict:
        if not evidence:
            return {
                "status": "unsupported", "support_score": 0.0,
                "contradiction_score": 0.0, "reason": "No valid evidence citation.",
            }
        # Lexical relevance is not directional support. Opposing spans
        # contribute only to contradiction, never to positive support.
        polarity = _polarity(text)
        numbers = _NUMBER_RE.findall(text)
        support = 0.0
        contradiction = 0.0
        for item in evidence:
            quote = item["quoted_text"]
            trust = max(0.0, min(1.0, _finite_float(item.get("trust_score"), 0.0)))
            # Evaluate each sentence independently. A distant negation or
            # quantity must not change the direction of another sentence or
            # supply lexical support for a claim across unrelated statements.
            for match in _SENTENCE_RE.finditer(quote):
                sentence = match.group(0).strip()
                if not sentence:
                    continue
                score = _overlap(text, sentence) * trust
                if polarity != _polarity(sentence):
                    if score >= 0.25:
                        contradiction = max(contradiction, score)
                    continue
                # All literal quantities must occur in the same sentence.
                # This is conservative lexical grounding, not entailment.
                if _ordered_quantities_match(numbers, sentence):
                    support = max(support, score)
        if contradiction >= 0.25:
            status = "contradicted"
            reason = "Cited evidence has opposing polarity."
        elif support >= 0.35:
            status = "supported"
            reason = "Claim is lexically grounded in cited evidence."
        else:
            status = "weak"
            reason = "Citation exists, but directional or quantitative lexical support is weak."
        return {
            "status": status,
            "support_score": round(support, 4),
            "contradiction_score": round(contradiction, 4),
            "reason": reason,
            "evidence": evidence,
        }

    def _evidence_conflict_score(self, project_id: str, evidence_ids: list[str]) -> float:
        if not evidence_ids:
            return 0.0
        opened = {self._conflict_key(row): row["severity"]
                  for row in self._stored_conflicts(project_id, "open")}
        if not opened:
            return 0.0
        cited = set(evidence_ids)
        return max(
            (float(opened[self._conflict_key(item)] or 0.0)
             for item in self._live_conflict_candidates(project_id)
             if self._conflict_key(item) in opened
             and cited.intersection((item["evidence_id_a"], item["evidence_id_b"]))),
            default=0.0,
        )

    def verify_answer(
        self,
        project_id: str,
        question: str,
        answer: str,
        claims: list[dict] | None = None,
        policy: str = "strict",
        min_coverage: float = 1.0,
        min_confidence: float = 0.65,
    ) -> dict:
        # Own the complete verification transaction: never commit a host's
        # pending changes or leave a partial answer/citation history.
        conn = self.db.conn
        if conn.in_transaction:
            raise ValueError("Steelprint verification requires its own transaction")
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = self._verify_answer_in_transaction(
                project_id, question, answer, claims, policy, min_coverage, min_confidence
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return result

    def _verify_answer_in_transaction(
        self, project_id: str, question: str, answer: str,
        claims: list[dict] | None, policy: str,
        min_coverage: float, min_confidence: float,
    ) -> dict:
        if policy not in {"strict", "balanced", "permissive"}:
            raise ValueError("policy must be strict, balanced, or permissive.")
        answer_sentences = [
            match.group(0).strip()
            for match in _SENTENCE_RE.finditer(answer or "")
            if match.group(0).strip()
        ]
        if policy == "strict":
            # The answer, not the caller's claim map, defines the denominator.
            # Repeated or off-answer metadata cannot boost confidence; retain
            # all citations for an exact sentence, including opposing ones.
            claims = _strict_sentence_claims(answer_sentences, claims)
        elif claims is None:
            claims = [
                {"text": sentence, "evidence_ids": [], "factual": True}
                for sentence in answer_sentences
            ]
        else:
            normalized_claims = []
            for claim in claims:
                if isinstance(claim, dict):
                    normalized_claims.append(dict(claim))
                elif isinstance(claim, str) and claim.strip():
                    normalized_claims.append({
                        "text": claim.strip(), "evidence_ids": [], "factual": True,
                    })
            claims = normalized_claims
            # A caller-supplied sentence index is a locator, not evidence that
            # the supplied claim actually covers the answer's sentence.
            covered_text = {_normal(str(claim.get("text", ""))) for claim in claims}
            for sentence_index, sentence in enumerate(answer_sentences):
                if _normal(sentence) not in covered_text:
                    claims.append({
                        "text": sentence,
                        "sentence_index": sentence_index,
                        "evidence_ids": [],
                        "factual": True,
                    })
        answer_id = _uid()
        self.db.conn.execute(
            """INSERT INTO grounded_answers
               (id, project_id, question, answer, policy, status, confidence,
                citation_coverage, verification, created_at)
               VALUES (?,?,?,?,?,'verifying',0.0,0.0,'{}',?)""",
            (answer_id, project_id, question, answer, policy, _now()),
        )
        verified_claims = []
        factual_count = 0
        cited_count = 0
        support_scores = []
        contradiction_scores = []
        strict_scores = {}
        for index, claim in enumerate(claims):
            text = str(claim.get("text", "")).strip()
            if not text:
                continue
            # Strict verification cannot trust an answer author's own exemption.
            # Non-strict policies retain explicit opt-out for editorial content.
            factual = policy == "strict" or claim.get("factual", True) is not False
            evidence_ids = _claim_evidence_ids(claim)
            evidence = [self._project_evidence(project_id, eid) for eid in evidence_ids]
            valid_evidence = [item for item in evidence if item]
            valid_ids = [item["id"] for item in valid_evidence]
            verification = (
                self._verify_claim(text, valid_evidence)
                if factual else {
                    "status": "not_factual", "support_score": 1.0,
                    "contradiction_score": 0.0, "reason": "Marked non-factual.",
                    "evidence": [],
                }
            )
            if factual and len(valid_evidence) != len(evidence_ids):
                verification.update(status="unsupported", support_score=0.0,
                                    reason="One or more citations are unavailable in the project.")
            evidence_conflict = self._evidence_conflict_score(project_id, valid_ids)
            if factual and evidence_conflict > 0:
                verification["status"] = "conflicted"
                verification["contradiction_score"] = max(
                    verification["contradiction_score"], evidence_conflict
                )
                verification["reason"] = "Cited evidence is attached to an open memory conflict."
            if factual:
                factual_count += 1
                cited_count += int(bool(valid_ids))
                support_scores.append(verification["support_score"])
                contradiction_scores.append(verification["contradiction_score"])
                if policy == "strict":
                    key = _strict_sentence_key(text)
                    cited, support = strict_scores.get(key, (True, 1.0))
                    strict_scores[key] = (
                        cited and bool(valid_ids),
                        min(support, verification["support_score"]),
                    )
            try:
                sentence_index = int(claim.get("sentence_index", index))
            except (TypeError, ValueError, OverflowError):
                sentence_index = index
            claim_id = _uid()
            self.db.conn.execute(
                """INSERT INTO answer_claims
                   (id, answer_id, sentence_index, claim_text, factual,
                    support_status, support_score, contradiction_score,
                    verification_reason, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    claim_id, answer_id, sentence_index, text, int(factual),
                    verification["status"], verification["support_score"],
                    verification["contradiction_score"], verification["reason"], _now(),
                ),
            )
            for evidence_id in valid_ids:
                self.db.conn.execute(
                    """INSERT OR IGNORE INTO answer_citations
                       (id, claim_id, evidence_id, citation_label, created_at)
                       VALUES (?,?,?,?,?)""",
                    (_uid(), claim_id, evidence_id, f"S{sentence_index + 1}", _now()),
                )
            verified_claims.append({
                "claim_id": claim_id,
                "sentence_index": sentence_index,
                "text": text,
                "factual": factual,
                "evidence_ids": valid_ids,
                **{key: value for key, value in verification.items() if key != "evidence"},
            })
        # Preserve each sentence occurrence and citation in the audit trail,
        # but score each distinct strict sentence only once. Repetition must
        # not dilute a weaker or uncited assertion. Keep the worst observation
        # if repeated occurrences ever yield different verification results.
        score_factual_count = factual_count
        score_cited_count = cited_count
        if policy == "strict":
            score_factual_count = len(strict_scores)
            score_cited_count = sum(cited for cited, _ in strict_scores.values())
            support_scores = [support for _, support in strict_scores.values()]
        coverage = score_cited_count / score_factual_count if score_factual_count else 1.0
        mean_support = sum(support_scores) / len(support_scores) if support_scores else 1.0
        max_contradiction = max(contradiction_scores, default=0.0)
        confidence = max(0.0, min(1.0, coverage * 0.45 + mean_support * 0.55 - max_contradiction * 0.5))
        unsupported = sum(
            1 for claim in verified_claims
            if claim["factual"] and claim["status"] in {
                "unsupported", "weak", "contradicted", "conflicted",
            }
        )
        # Empty answers cannot earn perfect scores from an empty denominator
        # or from citations to text the answer never actually contained.
        empty_strict = policy == "strict" and factual_count == 0
        if empty_strict:
            coverage = mean_support = confidence = 0.0
        strict_failure = (empty_strict or coverage < min_coverage
                          or unsupported > 0 or confidence < min_confidence)
        status = "refused" if policy == "strict" and strict_failure else (
            "low_confidence" if strict_failure else "grounded"
        )
        verification_summary = {
            "factual_claims": factual_count,
            "cited_claims": cited_count,
            "unsupported_claims": unsupported,
            "contradiction_score": round(max_contradiction, 4),
            "mean_support": round(mean_support, 4),
        }
        if policy == "strict":
            verification_summary.update(
                score_factual_claims=score_factual_count,
                score_cited_claims=score_cited_count,
            )
        self.db.conn.execute(
            """UPDATE grounded_answers
               SET status=?, confidence=?, citation_coverage=?, verification=?
               WHERE id=?""",
            (
                status, round(confidence, 4), round(coverage, 4),
                json.dumps(verification_summary, ensure_ascii=False), answer_id,
            ),
        )
        return {
            "answer_id": answer_id,
            "status": status,
            "allowed": status != "refused",
            "confidence": round(confidence, 4),
            "citation_coverage": round(coverage, 4),
            "claims": verified_claims,
            "verification": verification_summary,
            "refusal_reason": (
                "Insufficient or contradictory evidence under strict steelprint policy."
                if status == "refused" else None
            ),
        }

    def evaluate(
        self,
        project_id: str,
        name: str,
        cases: list[dict],
        policy: str = "strict",
    ) -> dict:
        with self._conflict_write_transaction():
            if policy not in {"strict", "balanced", "permissive"}:
                raise ValueError("policy must be strict, balanced, or permissive.")
            results = []
            for case in cases:
                if not isinstance(case, dict):
                    results.append({
                        "case_id": None,
                        "expected_supported": False,
                        "correct": False,
                        "status": "invalid_case",
                        "confidence": 0.0,
                        "citation_coverage": 0.0,
                        "unsupported_claims": 1,
                        "contradiction_score": 0.0,
                    })
                    continue
                result = self._verify_answer_in_transaction(
                    project_id=project_id,
                    question=str(case.get("question", "")),
                    answer=str(case.get("answer", "")),
                    claims=case.get("claims"),
                    policy=policy, min_coverage=1.0, min_confidence=0.65,
                )
                expected_supported = bool(case.get("expected_supported", True))
                correct = result["allowed"] == expected_supported
                results.append({
                    "case_id": case.get("id"),
                    "expected_supported": expected_supported,
                    "correct": correct,
                    "status": result["status"],
                    "confidence": result["confidence"],
                    "citation_coverage": result["citation_coverage"],
                    "unsupported_claims": result["verification"]["unsupported_claims"],
                    "contradiction_score": result["verification"]["contradiction_score"],
                })
            total = len(results)
            metrics = {
                "cases": total,
                "decision_accuracy": round(
                    sum(item["correct"] for item in results) / total, 4
                ) if total else 0.0,
                "citation_coverage": round(
                    sum(item["citation_coverage"] for item in results) / total, 4
                ) if total else 0.0,
                "unsupported_claim_rate": round(
                    sum(item["unsupported_claims"] > 0 for item in results) / total, 4
                ) if total else 0.0,
                "grounded_answer_rate": round(
                    sum(item["status"] == "grounded" for item in results) / total, 4
                ) if total else 0.0,
                "contradiction_rate": round(
                    sum(item["contradiction_score"] > 0 for item in results) / total, 4
                ) if total else 0.0,
                "refusal_rate": round(
                    sum(item["status"] == "refused" for item in results) / total, 4
                ) if total else 0.0,
                "mean_confidence": round(
                    sum(item["confidence"] for item in results) / total, 4
                ) if total else 0.0,
            }
            evaluation_id = _uid()
            self.db.conn.execute(
                """INSERT INTO hallucination_evaluations
                   (id, project_id, name, metrics, cases, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    evaluation_id, project_id, name,
                    json.dumps(metrics, ensure_ascii=False),
                    json.dumps(results, ensure_ascii=False), _now(),
                ),
            )
            return {
                "evaluation_id": evaluation_id,
                "name": name,
                "metrics": metrics,
                "results": results,
            }

    def list_evaluations(self, project_id: str, limit: int = 20) -> list[dict]:
        rows = self.db.conn.execute(
            """SELECT * FROM hallucination_evaluations
               WHERE project_id=? ORDER BY created_at DESC LIMIT ?""",
            (project_id, max(1, min(int(limit), 200))),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["metrics"] = _safe_json(item.get("metrics"), {})
            item["cases"] = _safe_json(item.get("cases"), [])
            results.append(item)
        return results
