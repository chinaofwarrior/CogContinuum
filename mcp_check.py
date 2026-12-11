"""Verify the installed MCP stdio service, not just the cognition kernel.

All inputs are fictional. The service receives two newly created independent
homes, never the operator's configuration, credentials or memory database.
"""
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .community_check import _isolated_env

SCHEMA = "cogcontinuum/mcp-deployment-check/1"
CHECKS = ("stdio_initialization", "tool_registry", "cognitive_write_and_compile",
          "process_restart", "independent_node_isolation")


class _CheckFailed(RuntimeError):
    pass


def _require(condition, check):
    if not condition:
        raise _CheckFailed(check)


@asynccontextmanager
async def _session(root):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    root.mkdir(exist_ok=True)
    env = _isolated_env(root)
    env.update(MEMERY_DB_PATH=str(root / "memory.db"),
               MEMERY_DATA_DIR=str(root / "data"))
    # The SDK starts the actual installed server in its own process.
    # Capture diagnostics locally; the report never emits raw server logs.
    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-m", "memory_server.cli", "--stdio"],
        env=env,
        cwd=str(root),
    )
    with (root / "server.stderr").open("a", encoding="utf-8") as errlog:
        async with stdio_client(params, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                initialized = await session.initialize()
                _require(bool(initialized.protocolVersion), "stdio_initialization")
                yield session


async def _call(session, name, arguments, check):
    result = await session.call_tool(name, arguments)
    _require(not result.isError, check)
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        data = structured
    else:
        _require(len(result.content) == 1 and result.content[0].type == "text", check)
        data = json.loads(result.content[0].text)
    _require(isinstance(data, dict), check)
    return data


async def _run(root):
    import anyio

    project = "synthetic-deployment"
    statement = "Synthetic node constraint: never infer missing evidence."
    args = {"project_name": project, "task": "synthetic constraint"}
    root = Path(root)
    first, second = root / "node-a", root / "node-b"
    with anyio.fail_after(60):
        async with _session(first) as session:
            names = {tool.name for tool in (await session.list_tools()).tools}
            _require({"create_project", "record_cognitive_asset", "recall_cognitive_assets",
                      "compile_cognitive_context"}.issubset(names), "tool_registry")
            created = await _call(session, "create_project", {"name": project},
                                  "cognitive_write_and_compile")
            _require(created.get("status") == "created", "cognitive_write_and_compile")
            revision = await _call(session, "record_cognitive_asset", {
                "project_name": project, "asset_id": "synthetic-rule",
                "kind": "constraint", "statement": statement,
                "rationale": "Synthetic fixture only", "evidence": ["synthetic-ref"],
            }, "cognitive_write_and_compile")
            _require(revision.get("revision") == 1 and isinstance(revision.get("digest"), str),
                     "cognitive_write_and_compile")
            context = await _call(session, "compile_cognitive_context", args,
                                  "cognitive_write_and_compile")
            projection = json.loads(context["serialized_context"])
            _require(any(item["digest"] == revision["digest"] and item["statement"] == statement
                         for item in projection["constraints"]), "cognitive_write_and_compile")
        # A completely new MCP server process restores the exact revision.
        async with _session(first) as session:
            restored = await _call(session, "compile_cognitive_context", args, "process_restart")
            _require(restored.get("digest") == context.get("digest"), "process_restart")
        # A distinct service home and database must not contain node A's project.
        async with _session(second) as session:
            listed = await _call(session, "list_projects", {}, "independent_node_isolation")
            _require(not any(p.get("name") == project for p in listed["projects"]),
                     "independent_node_isolation")
            created = await _call(session, "create_project", {"name": project},
                                  "independent_node_isolation")
            _require(created.get("status") == "created", "independent_node_isolation")
            independent = await _call(session, "compile_cognitive_context", args,
                                      "independent_node_isolation")
            _require(statement not in independent["serialized_context"]
                     and revision["digest"] not in independent["serialized_context"],
                     "independent_node_isolation")


def main():
    try:
        import anyio
        with TemporaryDirectory(prefix="cog-mcp-check-") as root:
            anyio.run(_run, root)
    except _CheckFailed as exc:
        print(json.dumps({"schema": SCHEMA, "status": "failed", "check": str(exc)}))
        return 1
    except Exception:
        print(json.dumps({"schema": SCHEMA, "status": "failed", "check": "runtime_error"}))
        return 1
    print(json.dumps({"schema": SCHEMA, "status": "passed", "checks": list(CHECKS)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
