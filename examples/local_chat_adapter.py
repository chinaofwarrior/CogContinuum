"""Opt-in adapter for an independently approved local chat endpoint.

No provider discovery, credentials, redirects, retries or implicit execution.
The caller must verify the local server's identity, retention and forwarding
policy before approving the exact request digests. Loopback is not proof of
privacy or of independent model sessions.
"""
import hashlib
import http.client
import json
import re
from threading import Lock


_MAX_BYTES = 1024 * 1024


def _strict_json(raw):
    # Keep the standalone transport boundary unambiguous even when used
    # without the cognitive replay runner's strict JSON preflight.
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON member")
            result[key] = value
        return result

    def reject_constant(_value):
        raise ValueError("Nonfinite JSON constant")

    return json.loads(raw, object_pairs_hook=unique_keys, parse_constant=reject_constant)


def make_local_chat_adapter(*, port, model, max_tokens, timeout_seconds,
                            approved_digests):
    """Return a one-attempt-per-approved-wire callable; construction does no I/O.

    The endpoint contract is POST /v1/chat/completions on 127.0.0.1, with
    non-streaming choices[0].message.content. No oracle enters the payload.
    Approval is a host responsibility, not established by this helper.
    """
    if (type(port) is not int or not 1 <= port <= 65535
            or type(max_tokens) is not int or not 1 <= max_tokens <= 4096
            or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 120
            or not isinstance(model, str)
            or re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", model) is None):
        raise ValueError("Invalid local chat configuration")
    if (not isinstance(approved_digests, (list, tuple, set, frozenset))
            or not 1 <= len(approved_digests) <= 128
            or any(not isinstance(item, str) or re.fullmatch(r"[0-9a-f]{64}", item) is None
                   for item in approved_digests)):
        raise ValueError("Invalid local chat request approval")
    remaining = set(approved_digests)
    if len(remaining) != len(approved_digests):
        raise ValueError("Duplicate local chat request approval")
    lock = Lock()

    def execute(wire):
        try:
            if not isinstance(wire, str):
                raise ValueError
            raw = wire.encode("utf-8")
            if len(raw) > _MAX_BYTES:
                raise ValueError
            messages = _strict_json(wire)
            if (not isinstance(messages, list) or len(messages) not in (1, 2)
                    or any(not isinstance(message, dict)
                           or set(message) != {"role", "content"}
                           or message["role"] != "user"
                           or not isinstance(message["content"], str)
                           for message in messages)):
                raise ValueError
            body = json.dumps({"model": model, "messages": messages, "stream": False,
                               "temperature": 0, "max_tokens": max_tokens},
                              ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(body) > _MAX_BYTES:
                raise ValueError
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise ValueError("Invalid local chat wire") from None

        identity = hashlib.sha256(raw).hexdigest()
        with lock:
            if identity not in remaining:
                raise ValueError("Unapproved or already attempted local chat wire")
            # Consume before I/O: an ambiguous failure must not trigger a retry.
            remaining.remove(identity)

        connection = http.client.HTTPConnection("127.0.0.1", port,
                                                timeout=timeout_seconds)
        try:
            connection.request("POST", "/v1/chat/completions", body=body,
                               headers={"Content-Type": "application/json",
                                        "Accept": "application/json",
                                        "Connection": "close"})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError
            data = response.read(_MAX_BYTES + 1)
            # Bounded HTTPResponse.read() may silently return early on EOF
            # even when a declared Content-Length has not been satisfied.
            if len(data) > _MAX_BYTES or response.length not in (None, 0):
                raise ValueError
            decoded = _strict_json(data)
            choices = decoded["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise ValueError
            choice = choices[0]
            if choice.get("finish_reason") not in ("stop", None):
                raise ValueError
            answer = choice["message"]["content"]
            if not isinstance(answer, str):
                raise ValueError
            return answer
        except (OSError, http.client.HTTPException, ValueError, TypeError,
                KeyError, AttributeError, RecursionError, OverflowError):
            # Do not relay server response bodies or private prompt text.
            raise RuntimeError("Local chat request failed") from None
        finally:
            connection.close()

    return execute
