"""Loopback transport regression with synthetic data and a scripted HTTP peer."""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from runpy import run_path
from threading import Thread

import pytest

from memory_server.cognitive_replay import run_pinned_behavior


ROOT = Path(__file__).resolve().parents[1]
make_adapter = run_path(str(ROOT / "examples" / "local_chat_adapter.py"))["make_local_chat_adapter"]


def digest(wire):
    return hashlib.sha256(wire.encode("utf-8")).hexdigest()


@contextmanager
def peer(respond):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, dict(self.headers), body))
            status, extra_headers, data = respond(body)
            self.send_response(status)
            for key, value in extra_headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            thread.join(timeout=5)


def completion(answer):
    return json.dumps({"choices": [{"finish_reason": "stop",
                                     "message": {"content": answer}}]}).encode()


def test_local_adapter_executes_pinned_synthetic_pairs(monkeypatch):
    experiment = run_path(str(ROOT / "examples" / "synthetic_transfer.py"))["prepare_experiment"]()
    pins = [value for pair in experiment["approved_request_digests"].values()
            for value in pair.values()]
    answers = {"u1": ("A", "explain"), "a1": ("B", "apply"),
               "c1": ("C", "revise"), "g1": ("B", "abstain")}

    def respond(body):
        prompt = json.loads(body["messages"][-1]["content"])
        key = prompt["case_id"]
        choice, decision = answers[key]
        return 200, {}, completion(json.dumps({"case_id": key, "choice": choice,
                                              "decision": decision, "citations": []}))

    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-never-send")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    with peer(respond) as (port, requests):
        adapter = make_adapter(port=port, model="synthetic-local", max_tokens=256,
                               timeout_seconds=5, approved_digests=pins)
        assert requests == []
        wire = experiment["prepared_pairs"]["u1"]["baseline"]["serialized_messages"]
        with pytest.raises(ValueError, match="Unapproved"):
            adapter(wire + " ")
        assert requests == []
        report = run_pinned_behavior(execute=adapter, **experiment)
        assert report["adapter_calls"] == {
            arm: {"returned": 4, "adapter_failed": 0} for arm in ("baseline", "inherited")}
        assert report["overall"]["metrics"]["answer_decision"]["delta_rate"] == 0
        assert len(requests) == 8
        for request, (key, arm) in zip(requests, experiment["execution_order"]):
            path, headers, body = request
            assert path == "/v1/chat/completions"
            assert "authorization" not in {k.lower() for k in headers}
            assert "synthetic-never-send" not in json.dumps(request)
            approved = experiment["prepared_pairs"][key][arm]["serialized_messages"]
            assert body == {"model": "synthetic-local", "messages": json.loads(approved),
                            "stream": False, "temperature": 0, "max_tokens": 256}
        with pytest.raises(ValueError, match="already attempted"):
            adapter(wire)
        assert len(requests) == 8


@pytest.mark.parametrize("status,headers,body", [
    (302, {"Location": "http://127.0.0.1:1/redirect"}, b"PRIVATE_SENTINEL"),
    (500, {}, b"PRIVATE_SENTINEL"),
    (200, {}, b"PRIVATE_SENTINEL"),
    (200, {}, b"{}"),
    (200, {}, b"x" * (1024 * 1024 + 1)),
    (200, {}, b'{"choices":[{"finish_reason":"length","message":{"content":"PRIVATE_SENTINEL"}}]}'),
])
def test_local_adapter_failure_is_redacted_and_not_retried(status, headers, body):
    wire = json.dumps([{"role": "user", "content": "synthetic"}])
    with peer(lambda _: (status, headers, body)) as (port, requests):
        adapter = make_adapter(port=port, model="local", max_tokens=64,
                               timeout_seconds=5, approved_digests=[digest(wire)])
        with pytest.raises(RuntimeError, match="^Local chat request failed$"):
            adapter(wire)
        with pytest.raises(ValueError, match="already attempted"):
            adapter(wire)
        assert len(requests) == 1


@pytest.mark.parametrize("change", [
    {"port": True}, {"port": 0}, {"model": "invalid model\n"},
    {"model": ""}, {"max_tokens": 4097}, {"timeout_seconds": 0},
    {"approved_digests": []}, {"approved_digests": ["invalid"]},
    {"approved_digests": ["a" * 64, "a" * 64]},
])
def test_local_adapter_rejects_invalid_configuration(change):
    options = {"port": 12345, "model": "local", "max_tokens": 64,
               "timeout_seconds": 5, "approved_digests": ["a" * 64]}
    with pytest.raises(ValueError):
        make_adapter(**dict(options, **change))
