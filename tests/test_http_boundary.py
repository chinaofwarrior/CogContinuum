"""No live private databases or real credentials are used in these tests."""
import os
import subprocess
import sys

import pytest
from starlette.testclient import TestClient
from starlette.responses import PlainTextResponse, StreamingResponse

from memory_server.http_boundary import (
    local_bind_host, protect_http_app, validate_owner_token,
)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.0.2.1", "example.org",
                                  "::ffff:127.0.0.1", "127.0.0.1%eth0"])
def test_nonlocal_bind_rejected(host):
    with pytest.raises(ValueError):
        local_bind_host(host)


@pytest.mark.parametrize("host, expected", [
    ("localhost", "127.0.0.1"), ("127.0.0.1", "127.0.0.1"), ("::1", "::1"),
])
def test_local_bind(host, expected):
    assert local_bind_host(host) == expected


@pytest.mark.parametrize("token", ["", "short", "a" * 31, "a" * 513, "中" * 32,
                                   "a" * 32 + "\n"])
def test_invalid_explicit_token_fails_closed(token):
    with pytest.raises(ValueError):
        validate_owner_token(token)


def test_gate_rejects_before_application_and_strips_credential():
    called = []
    token = "synthetic_" + "x" * 32

    async def app(scope, receive, send):
        called.append(scope)
        await PlainTextResponse("ok")(scope, receive, send)

    client = TestClient(protect_http_app(app, validate_owner_token(token)))
    for method in ("GET", "POST", "DELETE", "OPTIONS"):
        assert client.request(method, "/mcp").status_code == 401
    assert client.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/mcp?token=" + token).status_code == 401
    assert client.get("/mcp", headers=[
        ("Authorization", "Bearer " + token), ("Authorization", "Bearer wrong"),
    ]).status_code == 401
    assert not called
    response = client.get("/health", headers={"Authorization": "bearer " + token})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert len(called) == 1
    assert not any(k.lower() == b"authorization" for k, v in called[0]["headers"])
    assert token not in response.text
    assert protect_http_app(app, validate_owner_token(None)) is app


@pytest.mark.parametrize("status", [200, 400, 500])
def test_authenticated_streams_are_non_storable(status):
    token = "synthetic_" + "z" * 32

    async def body():
        yield b"synthetic "
        yield b"stream"

    async def app(scope, receive, send):
        await StreamingResponse(body(), status_code=status,
                                headers={"Cache-Control": "no-cache, no-transform"},
                                media_type="text/event-stream")(scope, receive, send)

    client = TestClient(protect_http_app(app, validate_owner_token(token)))
    with client.stream("GET", "/mcp", headers={"Authorization": "Bearer " + token}) as response:
        assert response.status_code == status
        assert set(part.strip() for part in response.headers["cache-control"].split(",")) == {
            "no-cache", "no-transform", "no-store"}
        assert response.read() == b"synthetic stream"
    denied = client.get("/mcp")
    assert denied.status_code == 401
    assert denied.headers["cache-control"] == "no-store"
    # This fixture implements HTTP only, not ASGI lifespan. Use the same
    # request-only TestClient mode as above and close it explicitly.
    unprotected = TestClient(protect_http_app(app, None))
    try:
        with unprotected.stream("GET", "/mcp") as response:
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-cache, no-transform"
            assert response.read() == b"synthetic stream"
    finally:
        unprotected.close()


def test_production_http_startup_and_real_sdk_tool(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("MEMERY_")}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               MEMERY_DB_PATH=str(tmp_path / "mcp.db"),
               MEMERY_DATA_DIR=str(tmp_path / "data"))
    script = """
import json
import os
import uvicorn
from starlette.testclient import TestClient
from memory_server import server

token = "synthetic_" + "x" * 32
os.environ["MEMERY_HTTP_TOKEN"] = token
p = server.db.create_project("synthetic-boundary")["id"]
server.cognitive_store.put(p, "rule", "constraint", "Required", "Reason", ["ref"])

for host in ("0.0.0.0", "::"):
    try:
        server.main(transport="streamable-http", host=host)
    except ValueError:
        pass
    else:
        raise AssertionError("network bind accepted")

def run(app, **kwargs):
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["proxy_headers"] is False
    assert kwargs["access_log"] is False
    assert kwargs["ws"] == "none"
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert c.get("/health").status_code == 401
        assert c.post("/mcp", json={}).status_code == 401
        auth = {"Authorization": "Bearer " + token}
        assert c.get("/health", headers=auth).status_code == 200
        headers = {**auth, "Accept": "application/json, text/event-stream"}
        init = c.post("/mcp", headers=headers, json={
            "jsonrpc":"2.0", "id":1, "method":"initialize",
            "params":{"protocolVersion":"2025-03-26", "capabilities":{},
                      "clientInfo":{"name":"synthetic-test","version":"1"}}
        })
        assert init.status_code == 200, init.text
        version = init.json()["result"]["protocolVersion"]
        headers["MCP-Protocol-Version"] = version
        call = {"jsonrpc":"2.0","id":2,"method":"tools/call",
                "params":{"name":"compile_cognitive_context",
                          "arguments":{"project_name":"synthetic-boundary","task":"test"}}}
        assert c.post("/mcp", headers={"Accept":headers["Accept"]}, json=call).status_code == 401
        response = c.post("/mcp", headers=headers, json=call)
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        data = response.json()["result"]
        assert not data.get("isError"), data
        assert "Required" in json.dumps(data)
        assert token not in response.text

uvicorn.run = run
server.main(transport="streamable-http", host="localhost",
            json_response=True, stateless_http=True)
server.db.close()
"""
    subprocess.run([sys.executable, "-c", script], env=env, check=True,
                   text=True, timeout=60)
