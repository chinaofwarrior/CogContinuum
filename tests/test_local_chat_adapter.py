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
            if not any(key.lower() == "content-length" for key in extra_headers):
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
    (200, {}, b'{"choices":[],"choices":[{"message":{"content":"PRIVATE_SENTINEL"}}]}'),
    (200, {}, b'{"choices":[{"message":{"content":"first","content":"PRIVATE_SENTINEL"}}]}'),
    (200, {}, b'{"choices":[{"message":{"content":"PRIVATE_SENTINEL"}}],"usage":NaN}'),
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


def test_local_adapter_rejects_ambiguous_approved_wire_before_io():
    wire = '[{"role":"system","role":"user","content":"synthetic"}]'
    with peer(lambda _: (200, {}, completion("unused"))) as (port, requests):
        adapter = make_adapter(port=port, model="local", max_tokens=64,
                               timeout_seconds=5, approved_digests=[digest(wire)])
        with pytest.raises(ValueError, match="^Invalid local chat wire$"):
            adapter(wire)
        assert requests == []


def test_local_adapter_rejects_valid_json_in_incomplete_http_body():
    # A bounded read can return parseable JSON despite a premature EOF.
    # The transport must fail, not score this as a model response.
    wire = json.dumps([{"role": "user", "content": "synthetic"}])
    data = completion("synthetic answer")
    with peer(lambda _: (200, {"Content-Length": str(len(data) + 10)}, data)) as (port, requests):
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


@pytest.mark.parametrize("approval", ["", "no\n", "APPROVE " + "0" * 64 + "\n"])
def test_local_experiment_command_denies_without_exact_review(approval):
    from io import StringIO
    from examples.run_local_transfer import main

    review, report = StringIO(), StringIO()
    with peer(lambda _: (200, {}, completion("unused"))) as (port, requests):
        status = main(["--port", str(port), "--model", "local"],
                      review_stream=review, approval_stream=StringIO(approval),
                      report_stream=report)
        assert status == 2
        assert requests == []
        assert report.getvalue() == ""
        assert "Not approved" in review.getvalue()


def test_local_experiment_command_reviews_before_real_http_and_reports_only_scores():
    from io import StringIO
    from examples.run_local_transfer import main

    review, report = StringIO(), StringIO()
    reviewed = {}

    def respond(body):
        prompt = json.loads(body["messages"][-1]["content"])
        case = next(c for c in reviewed["local_oracle_not_sent"]
                    if c["case_id"] == prompt["case_id"])
        return 200, {}, completion(json.dumps({
            "case_id": case["case_id"], "choice": case["expected_choice"],
            "decision": case["expected_decision"], "citations": [],
        }))

    with peer(respond) as (port, requests):
        class Confirm:
            def readline(self, limit):
                assert requests == []
                preview, remainder = json.JSONDecoder().raw_decode(review.getvalue())
                reviewed.update(preview)
                assert preview["endpoint"] == f"http://127.0.0.1:{port}/v1/chat/completions"
                assert preview["settings"]["model"] == "local"
                assert preview["settings"]["max_tokens"] == 64
                assert preview["call_count"] == 8
                canonical = json.dumps(preview, sort_keys=True, separators=(",", ":"),
                                       allow_nan=False)
                token = "APPROVE " + digest(canonical)
                assert review.getvalue().splitlines()[-1].endswith(token)
                return token + "\n"

        status = main(["--port", str(port), "--model", "local", "--max-tokens", "64"],
                      review_stream=review, approval_stream=Confirm(), report_stream=report)
        assert status == 0
        assert len(requests) == 8
        for (_, _, body), request in zip(requests, reviewed["requests"]):
            assert body == {"model": "local", "messages": json.loads(request["serialized_messages"]),
                            "stream": False, "temperature": 0, "max_tokens": 64}
            assert "local_oracle_not_sent" not in body
        result = json.loads(report.getvalue())
        assert result["experiment"]["planned_calls"] == 8
        assert result["report"]["overall"]["metrics"]["answer_decision"]["delta_rate"] == 0
        assert result["report"]["adapter_calls"] == {
            arm: {"returned": 4, "adapter_failed": 0} for arm in ("baseline", "inherited")}
        for field in ("serialized_messages", "local_oracle_not_sent", "expected_choice", "plan_digest"):
            assert field not in report.getvalue()


@pytest.mark.parametrize("malformed,expected_status", [(True, 3), (False, 0)])
def test_local_experiment_command_distinguishes_invalid_from_wrong_answers(
        malformed, expected_status):
    from io import StringIO
    from examples.run_local_transfer import main

    review, report = StringIO(), StringIO()

    def respond(body):
        prompt = json.loads(body["messages"][-1]["content"])
        if malformed:
            # Exactly one arm has an unusable observation; the others are valid.
            if prompt["case_id"] == "u1" and len(body["messages"]) == 1:
                return 200, {}, completion("PRIVATE_SENTINEL")
        preview, _ = json.JSONDecoder().raw_decode(review.getvalue())
        case = next(c for c in preview["local_oracle_not_sent"]
                    if c["case_id"] == prompt["case_id"])
        # Deliberately choose a wrong offered answer without breaking its schema.
        wrong = next(option for option in prompt["options"]
                     if option != case["expected_choice"])
        return 200, {}, completion(json.dumps({
            "case_id": prompt["case_id"], "choice": wrong,
            "decision": case["expected_decision"], "citations": [],
        }))

    with peer(respond) as (port, requests):
        class Confirm:
            def readline(self, limit):
                return review.getvalue().splitlines()[-1].split("type: ", 1)[1] + "\n"

        status = main(["--port", str(port), "--model", "local", "--seed", "42"],
                      review_stream=review, approval_stream=Confirm(), report_stream=report)
        assert status == expected_status
        assert len(requests) == 8
        result = json.loads(report.getvalue())["report"]
        assert all(arm["adapter_failed"] == 0 for arm in result["adapter_calls"].values())
        assert result["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == int(malformed)
        assert result["overall"]["metrics"]["answer_decision"]["baseline_passed"] == 0
        assert result["overall"]["metrics"]["answer_decision"]["inherited_passed"] == 0
        assert "PRIVATE_SENTINEL" not in report.getvalue()


def test_local_experiment_command_reports_failed_transport_without_retry():
    from io import StringIO
    from examples.run_local_transfer import main

    review, report = StringIO(), StringIO()
    with peer(lambda _: (500, {}, b"PRIVATE_SENTINEL")) as (port, requests):
        class Confirm:
            def readline(self, limit):
                return review.getvalue().splitlines()[-1].split("type: ", 1)[1] + "\n"

        status = main(["--port", str(port), "--model", "local"],
                      review_stream=review, approval_stream=Confirm(), report_stream=report)
        assert status == 1
        assert len(requests) == 8
        assert "PRIVATE_SENTINEL" not in report.getvalue()
        assert json.loads(report.getvalue())["report"]["adapter_calls"] == {
            arm: {"returned": 0, "adapter_failed": 4} for arm in ("baseline", "inherited")}


@pytest.mark.parametrize("mode,expected_status", [("denied", 2), ("valid", 0),
                                                   ("invalid_control", 3), ("failed_control", 1)])
@pytest.mark.parametrize("family,control_format", [("routing", "authored"), ("inspection", "projection")])
def test_controlled_local_command_binds_all_arms_and_checks_control(mode, expected_status,
                                                                  family, control_format):
    from io import StringIO
    from examples.run_local_transfer import main

    review, report = StringIO(), StringIO()
    preview = {}
    count = 0

    def respond(body):
        nonlocal count
        request = preview["requests"][count]
        count += 1
        assert body["messages"] == json.loads(request["serialized_messages"])
        assert "local_oracle_not_sent" not in body
        if request["arm"] == "text_control" and request["case_id"] == "u1":
            if mode == "invalid_control":
                return 200, {}, completion("PRIVATE_SENTINEL")
            if mode == "failed_control":
                return 500, {}, b"PRIVATE_SENTINEL"
        case = next(c for c in preview["local_oracle_not_sent"]
                    if c["case_id"] == request["case_id"])
        return 200, {}, completion(json.dumps({
            "case_id": case["case_id"], "choice": case["expected_choice"],
            "decision": case["expected_decision"], "citations": [],
        }))

    with peer(respond) as (port, requests):
        class Confirm:
            def readline(self, limit):
                assert requests == []
                preview.update(json.JSONDecoder().raw_decode(review.getvalue())[0])
                assert preview["call_count"] == 12
                assert preview["control_equivalence"] == "host_assessed_not_verified"
                assert preview["fixture_family"] == family
                assert preview["control_format"] == control_format
                for arm, byte_count in preview["request_bytes_by_arm"].items():
                    assert byte_count == sum(len(r["serialized_messages"].encode("utf-8"))
                                             for r in preview["requests"] if r["arm"] == arm)
                assert {r["arm"] for r in preview["requests"]} == {
                    "baseline", "text_control", "inherited"}
                canonical = json.dumps(preview, sort_keys=True, separators=(",", ":"),
                                       allow_nan=False)
                token = "APPROVE " + digest(canonical)
                assert review.getvalue().splitlines()[-1].endswith(token)
                return "no\n" if mode == "denied" else token + "\n"

        status = main(["--port", str(port), "--model", "local", "--text-control",
                       "--fixture-family", family, "--control-format", control_format],
                      review_stream=review, approval_stream=Confirm(), report_stream=report)
        assert status == expected_status
        if mode == "denied":
            assert not requests and not report.getvalue()
            return
        assert len(requests) == count == 12
        output = json.loads(report.getvalue())
        for field in ("control_format", "request_bytes_by_arm", "fixture_family"):
            assert output["experiment"][field] == preview[field]
        result = output["report"]
        assert result["control_equivalence"] == "host_assessed_not_verified"
        assert set(result["comparisons"]) == {"total", "knowledge", "structure"}
        for key, contrast in result["comparisons"].items():
            unknown = int(key != "total" and mode != "valid")
            assert contrast["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == unknown
        for field in ("PRIVATE_SENTINEL", "serialized_messages", "local_oracle_not_sent",
                      "expected_choice", "plan_digest"):
            assert field not in report.getvalue()
