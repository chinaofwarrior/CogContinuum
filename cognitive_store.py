"""Versioned, project-scoped cognitive assets. No network or model dependency."""
import hashlib
import json
import re
import unicodedata

KINDS = {"principle", "method", "mental_model", "decision", "failure", "counterexample", "constraint"}

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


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


def _resolve_evidence(conn, project_id, refs):
    """Resolve exact span IDs locally, never across project boundaries.

    A matching span with an intact stored quote is registered evidence, not
    independent source authentication or proof that it entails a statement.
    Missing, foreign and non-ID references intentionally look identical.
    """
    results = []
    for ref in refs:
        span_id = ref.removeprefix("steelprint:")
        row = conn.execute(
            """SELECT e.id, e.quoted_text, e.content_hash, e.locator,
                      s.id AS source_id, s.uri, s.version,
                      s.content_hash AS source_content_hash
               FROM evidence_spans e
               JOIN provenance_sources s ON s.id=e.source_id
               WHERE e.id=? AND s.project_id=?""", (span_id, project_id)
        ).fetchone()
        if row is None:
            results.append({"reference": ref, "status": "unresolved"})
            continue
        actual = hashlib.sha256(row["quoted_text"].encode("utf-8")).hexdigest()
        if actual != row["content_hash"]:
            results.append({"reference": ref, "status": "integrity_mismatch"})
            continue
        results.append({"reference": ref, "status": "registered_local_span",
                        "span_id": row["id"], "source_id": row["source_id"],
                        "uri": row["uri"], "version": row["version"],
                        "locator": row["locator"], "quoted_text": row["quoted_text"],
                        "span_digest": row["content_hash"],
                        "source_digest": row["source_content_hash"]})
    return results


class CognitiveStore:
    def __init__(self, db):
        self.db = db

    def _init(self):
        self.db.conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_revisions (
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            asset_id TEXT NOT NULL, revision INTEGER NOT NULL,
            payload TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(project_id, asset_id, revision))""")
        self.db.conn.commit()

    def put(self, project_id, asset_id, kind, statement, rationale, evidence, expected_revision=0):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", asset_id) or kind not in KINDS:
            raise ValueError("Invalid asset identity or kind")
        if not statement.strip() or not rationale.strip() or not isinstance(evidence, list) or not evidence or not all(isinstance(x,str) and x.strip() for x in evidence):
            raise ValueError("Statement, rationale and source references required")
        payload = canonical(dict(kind=kind, statement=statement, rationale=rationale, evidence=evidence))
        self._init()
        conn = self.db.conn
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT COALESCE(MAX(revision),0) FROM cognitive_revisions WHERE project_id=? AND asset_id=?", (project_id,asset_id)).fetchone()[0]
            if current != expected_revision:
                raise ValueError("Revision conflict")
            revision = current + 1
            digest = hashlib.sha256(canonical([asset_id,revision,json.loads(payload)]).encode()).hexdigest()
            conn.execute("INSERT INTO cognitive_revisions VALUES (?,?,?,?,?)",(project_id,asset_id,revision,payload,digest))
        return dict(asset_id=asset_id,revision=revision,digest=digest)

    def recall(self, project_id, task, limit=10):
        self._init()
        rows = self.db.conn.execute("""SELECT a.* FROM cognitive_revisions a JOIN
            (SELECT asset_id,MAX(revision) AS rev FROM cognitive_revisions WHERE project_id=? GROUP BY asset_id) b
            ON a.asset_id=b.asset_id AND a.revision=b.rev WHERE a.project_id=?""",(project_id,project_id)).fetchall()
        assets = [dict(asset_id=r["asset_id"],revision=r["revision"],digest=r["digest"],**json.loads(r["payload"])) for r in rows]
        required = sorted((a for a in assets if a["kind"]=="constraint"),key=lambda a:a["asset_id"])
        query_terms = _terms(task)
        ranked = []
        for asset in assets:
            if asset["kind"] == "constraint":
                continue
            score = _rank(asset, task, query_terms)
            if score is not None:
                ranked.append((score, asset))
        ranked.sort(key=lambda pair: (*(-n for n in pair[0]), pair[1]["asset_id"]))
        optional = [asset for _, asset in ranked[:max(0, min(100, limit))]]
        for asset in required + optional:
            asset["evidence_details"] = _resolve_evidence(self.db.conn, project_id, asset["evidence"])
        return {"constraints": required, "context": optional,
                "evidence_status": "local span integrity checked; source authenticity and claim entailment are not verified"}
