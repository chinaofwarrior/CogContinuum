"""Exercise the scoped registry through the real MCP SDK and startup."""
import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("mode", ["stateless", "stateful"])
def test_scoped_http_registry_and_project_boundary(tmp_path, mode):
    env = {k: v for k, v in os.environ.items() if not k.startswith("MEMERY_")}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               MEMERY_DB_PATH=str(tmp_path / "scope.db"),
               MEMERY_DATA_DIR=str(tmp_path / "data"))
    script = """
import json
import os
import sys
import uvicorn
from starlette.testclient import TestClient
from memory_server import server

p = server.db.create_project("allowed-project")["id"]
q = server.db.create_project("denied-project")["id"]
local = server.steelprint.register_source(p, "synthetic://local", content="local fixture")
foreign = server.steelprint.register_source(q, "synthetic://FOREIGN_URI_SENTINEL", content="foreign fixture")
span = server.steelprint.add_evidence(local["id"], "LOCAL_QUOTE_SENTINEL")
secret = server.steelprint.add_evidence(foreign["id"], "FOREIGN_QUOTE_SENTINEL")
server.cognitive_store.put(p, "rule", "constraint", "ALLOWED_SYNTHETIC", "reason",
                           [span["id"], secret["id"], "missing-span"])
server.cognitive_store.put(q, "rule", "constraint", "DENIED_SYNTHETIC", "reason", ["ref"])
token = "synthetic_" + "q" * 32
os.environ["MEMERY_HTTP_PROJECT_ID"] = p

def must_reject(transport="streamable-http"):
    try:
        server.main(transport=transport)
    except ValueError:
        return
    raise AssertionError("invalid scope accepted")

must_reject()  # no token
os.environ["MEMERY_HTTP_TOKEN"] = token
must_reject("stdio")
os.environ["MEMERY_HTTP_PROJECT_ID"] = ""
must_reject()
os.environ["MEMERY_HTTP_PROJECT_ID"] = "nonexistent-project"
must_reject()
os.environ["MEMERY_HTTP_PROJECT_ID"] = p
stateful = sys.argv[1] == "stateful"

def run(app, **kwargs):
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["proxy_headers"] is False
    assert kwargs["access_log"] is False
    assert kwargs["ws"] == "none"
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert c.get("/health").status_code == 401
        auth = {"Authorization": "Bearer " + token}
        health = c.get("/health", headers=auth)
        assert health.json()["mode"] == "scoped-cognitive-reader"
        assert "no-store" in health.headers["cache-control"]
        h = {**auth, "Accept": "application/json, text/event-stream"}
        init = c.post("/mcp", headers=h, json={
            "jsonrpc":"2.0", "id":1, "method":"initialize",
            "params":{"protocolVersion":"2025-03-26", "capabilities":{},
                      "clientInfo":{"name":"synthetic-scope","version":"1"}}
        })
        assert init.status_code == 200, init.text
        assert "no-store" in init.headers["cache-control"]
        h["MCP-Protocol-Version"] = init.json()["result"]["protocolVersion"]
        if stateful:
            h["Mcp-Session-Id"] = init.headers["Mcp-Session-Id"]
        notification = c.post("/mcp", headers=h, json={
            "jsonrpc":"2.0", "method":"notifications/initialized"})
        assert notification.status_code == 202, notification.text
        assert "no-store" in notification.headers["cache-control"]

        def rpc(method, params=None):
            body = {"jsonrpc":"2.0","id":2,"method":method}
            if params is not None:
                body["params"] = params
            r = c.post("/mcp", headers=h, json=body)
            assert r.status_code == 200, r.text
            assert "no-store" in r.headers["cache-control"]
            return r.json()

        def call(name, **args):
            return rpc("tools/call", {"name":name, "arguments":args})

        names = {t["name"] for t in rpc("tools/list")["result"]["tools"]}
        assert names == {"recall_cognitive_assets","compile_cognitive_context","get_cognitive_charter"}
        for name in ("recall_cognitive_assets","compile_cognitive_context"):
            ok = json.dumps(call(name, project_name="allowed-project", task="rule"))
            assert "ALLOWED_SYNTHETIC" in ok and "DENIED_SYNTHETIC" not in ok
            assert "FOREIGN_QUOTE_SENTINEL" not in ok and "FOREIGN_URI_SENTINEL" not in ok
            if name == "recall_cognitive_assets":
                assert "LOCAL_QUOTE_SENTINEL" in ok and "registered_local_span" in ok
                assert "unresolved" in ok
            else:
                assert "LOCAL_QUOTE_SENTINEL" not in ok
            denied = json.dumps(call(name, project_name="denied-project", task="rule"))
            missing = json.dumps(call(name, project_name="missing-project", task="rule"))
            assert denied == missing
            assert "Project access denied" in denied and "DENIED_SYNTHETIC" not in denied

        for name in ("list_projects","get_memory","record_cognitive_asset",
                     "query_entity","inspect_cognitive_passport"):
            result = call(name)
            assert "error" in result or result.get("result", {}).get("isError"), result
            assert "DENIED_SYNTHETIC" not in json.dumps(result)

        bare = {k:v for k,v in h.items() if k != "Authorization"}
        assert c.post("/mcp", headers=bare, json={
            "jsonrpc":"2.0","id":3,"method":"tools/list"}).status_code == 401

        # Exercise revocation between the initial grant check and result
        # publication for both tools. The read completes with old data, then
        # the original project name changes before the wrapper returns it.
        original_recall = server.cognitive_store.recall
        for name in ("recall_cognitive_assets", "compile_cognitive_context"):
            completed = []
            def rename_after_read(*args, **kwargs):
                result = original_recall(*args, **kwargs)
                completed.append(True)
                with server.db.conn:
                    server.db.conn.execute("UPDATE projects SET name=?, slug=? WHERE id=?",
                                           ("renamed-during-read", "renamed-during-read", p))
                return result
            server.cognitive_store.recall = rename_after_read
            try:
                denied = json.dumps(call(name, project_name="allowed-project", task="rule"))
                assert completed == [True]
                assert "Project access denied" in denied
                assert "ALLOWED_SYNTHETIC" not in denied
                assert "LOCAL_QUOTE_SENTINEL" not in denied
            finally:
                server.cognitive_store.recall = original_recall
                with server.db.conn:
                    server.db.conn.execute("UPDATE projects SET name=?, slug=? WHERE id=?",
                                           ("allowed-project", "allowed-project", p))

        # Fault injection exercises the actual MCP response, not just the
        # internal helper. No exception text may cross the scoped boundary.
        from memory_server.cognitive_store import CognitiveIntegrityError
        from memory_server.context_compiler import ContextBudgetError
        for name in ("recall_cognitive_assets", "compile_cognitive_context"):
            for kind, expected in (
                (RuntimeError, "Cognitive read failed"),
                (ValueError, "Invalid cognitive read request"),
                (CognitiveIntegrityError, "Cognitive integrity check failed"),
                (ContextBudgetError, "Required cognitive context exceeds byte budget"),
            ):
                def fail_read(*args, **kwargs):
                    raise kind("PRIVATE_EXCEPTION_SENTINEL")
                server.cognitive_store.recall = fail_read
                try:
                    response = json.dumps(call(name, project_name="allowed-project", task="rule"))
                    assert expected in response
                    assert "PRIVATE_EXCEPTION_SENTINEL" not in response
                finally:
                    server.cognitive_store.recall = original_recall

            original_get_project = server.db.get_project
            for fail_at in (1, 2):
                checks, reads = [], []
                def fail_grant(pid):
                    checks.append(pid)
                    if len(checks) == fail_at:
                        raise RuntimeError("PRIVATE_GRANT_SENTINEL")
                    return original_get_project(pid)
                def tracked_read(*args, **kwargs):
                    reads.append(True)
                    return original_recall(*args, **kwargs)
                server.db.get_project = fail_grant
                server.cognitive_store.recall = tracked_read
                try:
                    denied = json.dumps(call(name, project_name="allowed-project", task="rule"))
                    assert "Project access denied" in denied
                    assert "PRIVATE_GRANT_SENTINEL" not in denied
                    assert "ALLOWED_SYNTHETIC" not in denied
                    assert "LOCAL_QUOTE_SENTINEL" not in denied
                    assert reads == ([] if fail_at == 1 else [True])
                finally:
                    server.db.get_project = original_get_project
                    server.cognitive_store.recall = original_recall

        # Normal validation and required-context budget failures remain distinct.
        invalid = json.dumps(call("compile_cognitive_context",
                                  project_name="allowed-project", task="rule", max_bytes=0))
        assert "Invalid cognitive read request" in invalid
        budget = json.dumps(call("compile_cognitive_context",
                                 project_name="allowed-project", task="rule", max_bytes=1))
        assert "Required cognitive context exceeds byte budget" in budget

        # A valid session and token must not follow a recycled project name.
        with server.db.conn:
            server.db.conn.execute("UPDATE projects SET name=?, slug=? WHERE id=?",
                                   ("renamed-project", "renamed-project", p))
        replacement = server.db.create_project("allowed-project")["id"]
        server.cognitive_store.put(replacement, "rule", "constraint",
                                   "REPLACEMENT_SENTINEL", "reason", ["ref"])
        for name in ("recall_cognitive_assets", "compile_cognitive_context"):
            for requested in ("allowed-project", "renamed-project"):
                denied = json.dumps(call(name, project_name=requested, task="rule"))
                assert "Project access denied" in denied
                assert "REPLACEMENT_SENTINEL" not in denied and "ALLOWED_SYNTHETIC" not in denied
        # Restore the original identity/name before deletion so this checks
        # deletion independently of the preceding rename denial.
        with server.db.conn:
            server.db.conn.execute("UPDATE projects SET name=?, slug=? WHERE id=?",
                                   ("replacement-project", "replacement-project", replacement))
            server.db.conn.execute("UPDATE projects SET name=?, slug=? WHERE id=?",
                                   ("allowed-project", "allowed-project", p))
        for name in ("recall_cognitive_assets", "compile_cognitive_context"):
            ok = json.dumps(call(name, project_name="allowed-project", task="rule"))
            assert "ALLOWED_SYNTHETIC" in ok and "REPLACEMENT_SENTINEL" not in ok

        # create_project creates a default wing with a non-cascading FK.
        # Remove only that fixture's dependent wings; keep foreign keys on.
        with server.db.conn:
            assert server.db.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            server.db.conn.execute("DELETE FROM wings WHERE project_id=?", (p,))
            server.db.conn.execute("DELETE FROM projects WHERE id=?", (p,))
        assert server.db.get_project(p) is None
        assert server.db.get_project(replacement) is not None
        assert not server.db.conn.execute("PRAGMA foreign_key_check").fetchall()
        for name in ("recall_cognitive_assets", "compile_cognitive_context"):
            denied = json.dumps(call(name, project_name="allowed-project", task="rule"))
            assert "Project access denied" in denied and "REPLACEMENT_SENTINEL" not in denied

uvicorn.run = run
server.main(transport="streamable-http", host="localhost",
            json_response=True, stateless_http=not stateful)
server.db.close()
"""
    subprocess.run([sys.executable, "-c", script, mode], env=env, check=True,
                   text=True, timeout=90)
