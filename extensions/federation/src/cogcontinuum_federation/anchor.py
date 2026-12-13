"""Opt-in client for an independently provisioned etcd v3 JSON gateway.

Only an existing digest key is used; no provisioning, reset, retries, discovery
or private cognition transfer. The host must independently approve the endpoint,
key and digest disclosure and provision a least-privilege etcd auth token.
"""
import base64
import http.client
import json
import re

from .identity import hex_value
from .transport import _context, _host, _pin


def _b64(value):
    return base64.b64encode(value.encode("ascii")).decode("ascii")


class EtcdAuthorityAnchor:
    """Linearizable read and transactional value CAS on one exact existing key.

    This adapter trusts the independently administered etcd cluster's durability
    and consensus. It does not itself provide a distributed transaction or
    prevent a trusted operator from restoring/rewinding the anchor cluster.
    """

    def __init__(self, *, host, port, server_cert, context, cluster_id,
                 anchor_id, token, timeout=5):
        self._host = _host(host)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid anchor port")
        if type(timeout) is not int or not 1 <= timeout <= 30:
            raise ValueError("Invalid anchor socket timeout")
        if (type(cluster_id) is not str or
                re.fullmatch(r"[1-9][0-9]{0,19}", cluster_id) is None or
                int(cluster_id) >= 2**64):
            raise ValueError("Invalid independently pinned etcd cluster ID")
        if (type(token) is not str or not 1 <= len(token) <= 8192 or
                re.fullmatch(r"[!-~]+", token) is None):
            raise ValueError("Explicit bounded etcd auth token required")
        _context(context, client=True)
        self._port = port
        self._server_cert = hex_value(server_cert)
        self._context = context
        self._cluster_id = cluster_id
        self._key = _b64("/cogcontinuum/authority/1/" + hex_value(anchor_id))
        self._token = token
        self._timeout = timeout

    def review_identity(self):
        """Stable destination binding; never include credentials."""
        return {"schema": "cogcontinuum/federation/etcd-anchor/1",
                "host": self._host, "port": self._port,
                "server_cert": self._server_cert, "cluster_id": self._cluster_id,
                "key": self._key, "timeout": self._timeout}

    def _post(self, path, body):
        # Direct connection only: no proxy, redirect, retry or implicit CA.
        connection = http.client.HTTPSConnection(
            self._host, self._port, context=self._context, timeout=self._timeout)
        try:
            connection.connect()
            _pin(connection.sock, self._server_cert)
            connection.request("POST", path, body=json.dumps(body).encode("ascii"),
                               headers={"Content-Type": "application/json",
                                        "Authorization": self._token})
            with connection.getresponse() as reply:
                if reply.status != 200:
                    raise ValueError("Anchor gateway refused request")
                raw = reply.read(16385)
                if len(raw) > 16384:
                    raise ValueError("Oversized anchor gateway response")
            result = json.loads(raw)
            if (type(result) is not dict or "error" in result or "code" in result or
                    type(result.get("header")) is not dict or
                    result["header"].get("cluster_id") != self._cluster_id):
                raise ValueError("Invalid anchor response or cluster identity")
            return result
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            # Do not log credentials, response bodies, or private anchor IDs.
            # In particular, a failed txn response may follow a successful CAS.
            raise RuntimeError("Anchor gateway unavailable or response untrusted") from None
        finally:
            connection.close()

    def read(self):
        # serializable=False selects etcd's default linearizable read.
        result = self._post("/v3/kv/range", {"key": self._key, "serializable": False})
        rows = result.get("kvs")
        if (type(rows) is not list or len(rows) != 1 or
                type(rows[0]) is not dict or rows[0].get("key") != self._key or
                rows[0].get("lease", "0") != "0"):
            raise ValueError("Existing nonleased anchor key required")
        value = rows[0].get("value")
        if type(value) is not str or len(value) != 88:
            raise ValueError("Invalid anchor digest encoding")
        try:
            decoded = base64.b64decode(value, validate=True).decode("ascii")
        except (ValueError, UnicodeError):
            raise ValueError("Invalid anchor digest encoding") from None
        if _b64(decoded) != value:
            raise ValueError("Noncanonical anchor digest encoding")
        return hex_value(decoded)

    def compare_and_set(self, old_digest, new_digest):
        old, new = _b64(hex_value(old_digest)), _b64(hex_value(new_digest))
        result = self._post("/v3/kv/txn", {
            "compare": [{"key": self._key, "target": "VALUE",
                         "result": "EQUAL", "value": old}],
            "success": [{"request_put": {"key": self._key, "value": new}}],
            "failure": [],
        })
        succeeded = result.get("succeeded", False)
        if type(succeeded) is not bool:
            raise ValueError("Invalid anchor transaction result")
        if not succeeded:
            return False
        responses = result.get("responses")
        if (type(responses) is not list or len(responses) != 1 or
                type(responses[0]) is not dict or
                type(responses[0].get("response_put")) is not dict):
            raise ValueError("Unconfirmed anchor transaction")
        return True
