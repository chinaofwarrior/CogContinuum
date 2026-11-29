"""Portable cognitive snapshots and immutable application charter."""
import hashlib
import hmac
from .cognitive_store import canonical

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

def passport(store, project_id):
    store._init()
    rows = store.db.conn.execute("SELECT asset_id, revision, payload, digest FROM cognitive_revisions WHERE project_id=? ORDER BY asset_id,revision", (project_id,)).fetchall()
    import json
    payload = {"schema": "cogcontinuum/passport/1", "assets": [
        {"asset_id": r["asset_id"], "revision": r["revision"], "payload": json.loads(r["payload"]), "digest": r["digest"]} for r in rows]}
    return {"payload": payload, "digest": digest(payload)}

def validate_passport(bundle):
    if not isinstance(bundle, dict) or not isinstance(bundle.get("payload"), dict):
        raise ValueError("Invalid passport")
    p = bundle["payload"]
    if p.get("schema") != "cogcontinuum/passport/1" or not isinstance(p.get("assets"), list):
        raise ValueError("Unsupported passport schema")
    if not hmac.compare_digest(digest(p), str(bundle.get("digest", ""))):
        raise ValueError("Passport integrity mismatch")
    revisions = {}
    for a in p["assets"]:
        key, rev = a["asset_id"], a["revision"]
        if type(rev) is not int or rev != revisions.get(key, 0)+1:
            raise ValueError("Non-contiguous revision history")
        if not hmac.compare_digest(digest([key,rev,a["payload"]]), a["digest"]):
            raise ValueError("Asset integrity mismatch")
        revisions[key] = rev
    return {"valid": True, "assets": len(revisions), "revisions": len(p["assets"]), "authenticity": "not verified; hashes are not signatures"}
