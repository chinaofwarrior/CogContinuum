"""Real TCP regression for protected production HTTP listeners.

Use only synthetic credentials and a temporary database. Unlike TestClient,
this exercises Uvicorn protocol negotiation and its actual process logs.
"""
import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("mode", ["owner", "scoped"])
def test_protected_listener_does_not_log_rejected_urls(tmp_path, mode):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MEMERY_", "FASTMCP_"))}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               MEMERY_DB_PATH=str(tmp_path / "network.db"),
               MEMERY_DATA_DIR=str(tmp_path / "data"))
    script = """
import http.client
import os
import queue
import socket
import sys
import threading
import time

import uvicorn
from memory_server import server

token = "synthetic_" + "x" * 32
marker = "SYNTHETIC_PRIVATE_QUERY_17"
os.environ["MEMERY_HTTP_TOKEN"] = token
if sys.argv[1] == "scoped":
    os.environ["MEMERY_HTTP_PROJECT_ID"] = server.db.create_project("synthetic-network")["id"]
server.mcp.settings.log_level = "INFO"

def run(app, **kwargs):
    # Preserve production configuration. Supply an already bound socket
    # rather than racing another process for a free port.
    config = uvicorn.Config(app, **kwargs)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        port = listener.getsockname()[1]
        service = uvicorn.Server(config)
        outcomes = queue.Queue()

        def request(path, headers):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                return response.status, response.read()
            finally:
                connection.close()

        def probe():
            try:
                deadline = time.monotonic() + 15
                while not service.started:
                    if time.monotonic() >= deadline:
                        raise AssertionError("Listener did not start")
                    time.sleep(0.02)
                assert request("/health?probe=" + marker, {})[0] == 401
                upgrade = {
                    "Connection": "Upgrade", "Upgrade": "websocket",
                    "Sec-WebSocket-Version": "13",
                    "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
                }
                assert request("/mcp?probe=" + marker, upgrade)[0] == 401
                assert request("/health", {"Authorization": "Bearer " + token})[0] == 200
                outcomes.put(None)
            except BaseException as exc:
                outcomes.put(exc)
            finally:
                service.should_exit = True

        worker = threading.Thread(target=probe, daemon=True)
        worker.start()
        service.run(sockets=[listener])
        worker.join(timeout=5)
        assert not worker.is_alive(), "Network probe did not finish"
        outcome = outcomes.get_nowait()
        if outcome is not None:
            raise outcome

uvicorn.run = run
try:
    server.main(transport="streamable-http", host="localhost", port=0,
                json_response=True, stateless_http=True)
finally:
    server.db.close()
"""
    result = subprocess.run([sys.executable, "-c", script, mode], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert "Application startup complete" in result.stderr
    assert "SYNTHETIC_PRIVATE_QUERY_17" not in result.stdout + result.stderr
    assert "synthetic_" + "x" * 32 not in result.stdout + result.stderr
