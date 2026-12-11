# Contributing to CogContinuum

Everyone is welcome irrespective of background, provider or beliefs. We aim to practice care for others, honesty, humility, privacy, consent and respect for authority boundaries. The existing Apache-2.0 license and notices remain unchanged; submit only material you have the right to contribute under that license.

Read AGENTS.md. Start from current main, inspect real callers, preserve behavior and privacy boundaries, and avoid parallel replacement kernels. Prefer small changes with independently checkable regression tests. Never derive disclosure or execution permission from recalled cognition or model output.

Install in a fresh virtual environment: `python -m pip install -e '.[dev]'`. Run `python -I -S run_server.py --core node-check`, `memery node-check`, `memery mcp-check`, `python -m pytest`, and `python tests/test_smoke.py`. Container contributors can use [COMMUNITY.md](COMMUNITY.md). Tests must use fictional or explicitly public, licensed fixtures and temporary stores. No private chats, model internals, credentials or real user databases are needed.

Open a PR identifying the source revision, exact change, affected callers, tests actually run and results. Separate implementation, integration, runtime observation and independently validated outcome. Disclose failed tests and unverified platforms. Merge only after review and required CI checks pass; never disable checks to obtain a merge.

Public deployment reports must contain only source SHA, non-identifying platform details, commands, aggregate statuses and sanitized failure descriptions. Omit private memory, Passport bundles, credentials, hostnames, IP addresses and raw logs. For suspected security vulnerabilities, request a private reporting channel from the maintainer without posting sensitive details publicly.

Do not expose owner-level HTTP/MCP services publicly, collect other operators' secrets, add automatic external disclosure or advertise unsupported security/network capabilities. See [COMMUNITY.md](COMMUNITY.md).
