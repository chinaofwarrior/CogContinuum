import json
import os
import subprocess
import sys

from memory_server.community_check import CHECKS, SCHEMA


def test_community_check_uses_isolated_synthetic_databases(tmp_path):
    home = tmp_path / "existing-home"
    config = home / ".memery"
    config.mkdir(parents=True)
    sentinel = tmp_path / "never-open.db"
    settings = json.dumps({"db_path": str(sentinel)})
    (config / "config.json").write_text(settings, encoding="utf-8")
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
               MEMERY_DB_PATH=str(sentinel), MEMERY_EMBEDDING_DIM="invalid")
    run = subprocess.run([sys.executable, "-I", "-m", "memory_server.cli", "node-check"],
                         env=env, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout
    assert json.loads(run.stdout) == {"schema": SCHEMA, "status": "passed",
                                     "checks": list(CHECKS)}
    assert not sentinel.exists()
    assert (config / "config.json").read_text(encoding="utf-8") == settings
