import json
import os
from pathlib import Path
import subprocess
import sys

from memory_server.community_check import CHECKS, SCHEMA
from memory_server.mcp_check import CHECKS as MCP_CHECKS, SCHEMA as MCP_SCHEMA


ROOT = Path(__file__).resolve().parents[1]


def _isolated_probe(tmp_path, command, schema, checks):
    home = tmp_path / "existing-home"
    config = home / ".memery"
    config.mkdir(parents=True)
    sentinel = tmp_path / "never-open.db"
    settings = json.dumps({"db_path": str(sentinel)})
    (config / "config.json").write_text(settings, encoding="utf-8")
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
               MEMERY_DB_PATH=str(sentinel), MEMERY_EMBEDDING_DIM="invalid",
               MEMERY_HTTP_PROJECT_ID="must-not-be-inherited")
    run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout
    assert json.loads(run.stdout) == {"schema": schema, "status": "passed",
                                     "checks": list(checks)}
    assert not sentinel.exists()
    assert (config / "config.json").read_text(encoding="utf-8") == settings


def test_uninstalled_core_works_without_site_packages(tmp_path):
    _isolated_probe(tmp_path, [sys.executable, "-I", "-S", str(ROOT / "run_server.py"),
                               "--core", "node-check"], SCHEMA, CHECKS)


def test_full_mcp_process_restart_and_isolation(tmp_path):
    _isolated_probe(tmp_path, [sys.executable, "-I", "-m", "memory_server.cli",
                               "mcp-check"], MCP_SCHEMA, MCP_CHECKS)


def test_core_cannot_start_mcp_server(tmp_path):
    run = subprocess.run([sys.executable, "-I", "-S", str(ROOT / "run_server.py"),
                          "--core", "serve"], cwd=tmp_path, capture_output=True,
                         text=True, timeout=15)
    assert run.returncode == 2
    assert not (tmp_path / "memory.db").exists()
