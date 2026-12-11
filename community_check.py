"""Isolated synthetic deployment check; no user memory or model access."""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SCHEMA = "cogcontinuum/community-node-check/1"
CHECKS = (
    "passport_file_integrity",
    "explicit_digest",
    "idempotent_import",
    "exact_revision_and_evidence",
    "project_isolation",
    "conflict_rollback",
    "context_compilation",
    "restart_recovery",
)


class _CheckFailed(RuntimeError):
    pass


def _require(condition, check):
    if not condition:
        raise _CheckFailed(check)


def _ref(asset):
    return "cognitive:{asset_id}@{revision}:{digest}".format(**asset)


def _reject(operation, message, check):
    try:
        operation()
    except ValueError as exc:
        _require(message in str(exc), check)
    else:
        raise _CheckFailed(check)


def _run(root):
    # The child has a fresh temporary home and no existing Memery settings.
    from .cognitive_store import CognitiveStore
    from .cognitive_continuity import passport, import_passport
    from .context_compiler import compile_context
    from .db import MemoryDB
    from .passport_cli import _read_bundle, _write_new
    from .steelprint import MemorySteelprint

    root = Path(root)
    with ExitStack() as stack:
        left = MemoryDB(str(root / "source.db"))
        stack.callback(left.close)
        right = MemoryDB(str(root / "destination.db"))
        stack.callback(right.close)
        a, b = CognitiveStore(left), CognitiveStore(right)
        p = left.create_project("synthetic-source")["id"]
        q = right.create_project("synthetic-destination")["id"]
        other = right.create_project("synthetic-unrelated")["id"]

        steel = MemorySteelprint(left)
        origin = steel.register_source(p, "synthetic://community-check",
                                       content="Fictional routing policy")
        span = steel.add_evidence(origin["id"], "Synthetic routing evidence",
                                  locator="section 1")
        evidence = ["steelprint:" + span["id"]]
        a.put(p, "rule", "constraint", "Do not extrapolate routing.",
              "Synthetic boundary", ["synthetic-constraint"])
        old = a.put(p, "method", "method", "Synthetic routing: choose left.",
                    "Initial synthetic policy", evidence)
        a.put(p, "challenge", "counterexample", "Earlier routing is incorrect.",
              "Synthetic correction", [_ref(old)])
        statement = "Synthetic routing: choose right."
        current = a.put(p, "method", "method", statement,
                        "Corrected synthetic policy", evidence, expected_revision=1)
        hidden = a.put(p, "unselected", "method", "Synthetic unselected content.",
                       "Excluded from this transfer", ["synthetic-private"])
        selected = ["rule", "method", "challenge"]

        # The harness owns these fictional records and authorizes their
        # selection and destination. It never approves a real user's export.
        bundle = passport(a, p, asset_ids=selected, evidence_ids=[span["id"]])
        transfer = root / "transfer.json"
        _write_new(transfer, (json.dumps(bundle, ensure_ascii=True, allow_nan=False)
                              + "\n").encode("utf-8"))
        received = _read_bundle(transfer)
        _require(received == bundle, "passport_file_integrity")
        _reject(lambda: import_passport(b, q, received, expected_digest="0" * 64),
                "confirmed digest", "explicit_digest")
        _require(b.recall_revision(q, _ref(current)) is None, "explicit_digest")
        result = import_passport(b, q, received, expected_digest=bundle["digest"])
        duplicate = import_passport(b, q, received, expected_digest=bundle["digest"])
        _require(result["inserted"] == 4 and result["evidence_inserted"] == 1
                 and duplicate["inserted"] == 0 and duplicate["unchanged"] == 4
                 and duplicate["evidence_inserted"] == 0, "idempotent_import")

        historical = b.recall_revision(q, _ref(old))
        active = b.recall_revision(q, _ref(current))
        _require(historical is not None and active is not None
                 and historical["asset"]["digest"] == old["digest"]
                 and historical["current"]["digest"] == current["digest"]
                 and active["asset"]["statement"] == statement
                 and active["asset"]["evidence_details"][0]["status"] == "registered_local_span",
                 "exact_revision_and_evidence")
        _require(b.recall_revision(q, _ref(hidden)) is None
                 and b.recall_revision(other, _ref(current)) is None
                 and "Synthetic unselected content." not in transfer.read_text(encoding="utf-8"),
                 "project_isolation")

        added = a.put(p, "a-new", "method", "Synthetic additional record.",
                      "Synthetic test", ["synthetic-reference"])
        a.put(p, "z-conflict", "method", "Source version.",
              "Synthetic test", ["synthetic-reference"])
        local = b.put(q, "z-conflict", "method", "Independent local version.",
                      "Synthetic test", ["synthetic-reference"])
        collision = passport(a, p, asset_ids=["a-new", "z-conflict"])
        _reject(lambda: import_passport(b, q, collision, expected_digest=collision["digest"]),
                "revision conflict", "conflict_rollback")
        _require(b.recall_revision(q, _ref(added)) is None
                 and b.recall_revision(q, _ref(local)) is not None, "conflict_rollback")

        compiled = compile_context(b, q, "Synthetic routing", max_bytes=16384)
        projection = json.loads(compiled["serialized_context"])
        _require(any(item["asset_id"] == "method" and item["digest"] == current["digest"]
                     for item in projection["context"])
                 and any(item["asset_id"] == "rule" for item in projection["constraints"])
                 and "Synthetic unselected content." not in compiled["serialized_context"],
                 "context_compilation")

    reopened = MemoryDB(str(root / "destination.db"))
    try:
        restored = CognitiveStore(reopened)
        _require(restored.recall_revision(q, _ref(current)) is not None
                 and passport(restored, q, asset_ids=selected,
                              evidence_ids=[span["id"]]) == bundle,
                 "restart_recovery")
    finally:
        reopened.close()


def _child(root):
    try:
        _run(root)
    except _CheckFailed as exc:
        print(json.dumps({"schema": SCHEMA, "status": "failed", "check": str(exc)}))
        return 1
    except Exception:
        # Never emit exception messages, local paths or database contents.
        print(json.dumps({"schema": SCHEMA, "status": "failed", "check": "runtime_error"}))
        return 1
    print(json.dumps({"schema": SCHEMA, "status": "passed", "checks": list(CHECKS)}))
    return 0


def _isolated_env(root):
    root = str(root)
    allow = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL", "LC_CTYPE"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allow}
    env.update(HOME=root, USERPROFILE=root, TEMP=root, TMP=root, TMPDIR=root)
    return env


def main():
    """Run the installed check in a fresh temporary home and sanitized environment."""
    fallback = {"schema": SCHEMA, "status": "failed", "check": "isolated_process"}
    try:
        with TemporaryDirectory(prefix="cog-community-") as root:
            # Do not inherit memory settings, provider keys, proxies or
            # Python path overrides. This check has no model/network client.
            env = _isolated_env(root)
            # Load precisely this checkout or installed package, even with
            # site-packages disabled. The child cannot fall back to another
            # installed version or require any third-party runtime dependency.
            package = Path(__file__).resolve().parent
            bootstrap = (
                "import importlib.util, sys; "
                "spec = importlib.util.spec_from_file_location('memory_server', "
                "sys.argv[1] + '/__init__.py', submodule_search_locations=[sys.argv[1]]); "
                "pkg = importlib.util.module_from_spec(spec); "
                "sys.modules['memory_server'] = pkg; spec.loader.exec_module(pkg); "
                "from memory_server.community_check import _child; "
                "sys.exit(_child(sys.argv[2]))"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-c", bootstrap, str(package), root],
                cwd=root, env=env, capture_output=True, text=True, encoding="utf-8",
                timeout=90, check=False,
            )
            report = json.loads(result.stdout)
            success = {"schema": SCHEMA, "status": "passed", "checks": list(CHECKS)}
            if result.returncode == 0 and report == success:
                print(json.dumps(success))
                return 0
            if (result.returncode != 0 and isinstance(report, dict)
                    and set(report) == {"schema", "status", "check"}
                    and report["schema"] == SCHEMA and report["status"] == "failed"
                    and report["check"] in (*CHECKS, "runtime_error")):
                fallback = report
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    print(json.dumps(fallback))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
