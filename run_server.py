#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Entry point for Memory Curator MCP Server.

Run:
    python run_server.py
    python -I -S run_server.py --core node-check  # standard-library tools only
Or:
    python -m memory_server                 (after installation)
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def _load_source_package() -> ModuleType:
    """Load this directory as memory_server when it has not been installed."""
    package_dir = Path(__file__).resolve().parent
    init_file = package_dir / "__init__.py"
    spec = importlib.util.spec_from_file_location(
        "memory_server",
        init_file,
        submodule_search_locations=[str(package_dir)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load memory_server from {package_dir}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["memory_server"] = module
    spec.loader.exec_module(module)
    return module


def main(*args, **kwargs):
    """Preserve the original full MCP source entry point."""
    _load_source_package()
    from memory_server.server import main as server_main
    return server_main(*args, **kwargs)


def _core_main(argv):
    """Run only standard-library local tools, never the MCP server."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="run_server.py --core",
        description="Dependency-free CogContinuum local cognition tools.",
    )
    parser.add_argument("command", choices=["node-check", "passport", "configure",
                                           "setup-status", "profiles", "version"])
    parser.add_argument("args", nargs=argparse.REMAINDER)
    options = parser.parse_args(argv)
    _load_source_package()
    if options.command == "passport":
        from memory_server.passport_cli import main as passport_main
        return passport_main(options.args)
    if options.command == "version":
        if options.args:
            parser.error("version accepts no additional arguments")
        from memory_server import __version__
        print("CogContinuum Core " + __version__)
        return 0
    from memory_server.cli import main as cli_main
    return cli_main([options.command, *options.args])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--core"]:
        raise SystemExit(_core_main(sys.argv[2:]))
    main()
