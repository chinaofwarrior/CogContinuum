"""Versioned, project-scoped cognitive assets. No network or model dependency."""
import hashlib
import json
import re

KINDS = {"principle", "method", "mental_model", "decision", "failure", "counterexample", "constraint"}

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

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
        terms=set(re.findall(r"\w+",task.casefold()))
        optional=[a for a in assets if a["kind"]!="constraint"]
        optional.sort(key=lambda a:(-len(terms & set(re.findall(r"\w+",canonical(a).casefold()))),a["asset_id"]))
        return {"constraints":required,"context":optional[:max(0,min(100,limit))],"evidence_status":"source references are declared, not independently verified"}
