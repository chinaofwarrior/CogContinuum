# Community deployment / 社区部署

CogContinuum is open source under the existing Apache-2.0 license. The goal is a federated cognitive intelligence network: independently governed memory, inference, evidence and execution nodes. The current implementation is a local-first research preview, not a production public federation.

社区参与完全自愿。欢迎独立部署本地节点、运行合成认知交换测试、开展明确授权的模型研究及安全审计。无需共享个人记忆、密钥或付费账户，也不要求捐赠算力。

## 1. Deploy a local participant from source

For the standard-library Core edition, run `python -I -S run_server.py --core node-check` from a clean checkout. No pip install is needed. The Core launcher deliberately excludes MCP, vector search and HTTP. `--core --help` lists its local tools. This is the same cognition implementation as Full, not a separate algorithm.

Use Python 3.10–3.12 in a dedicated virtual environment. CPU-only operation is sufficient for the deployment check; native dependency wheel availability depends on platform/architecture. No GPU, API key, model download or paid account is needed for this check. Installing dependencies may require Internet access.

```sh
git clone https://github.com/chinaofwarrior/CogContinuum.git
cd CogContinuum
python -m venv .venv
# POSIX shells:
source .venv/bin/activate
# On Windows PowerShell use .\.venv\Scripts\Activate.ps1 instead.
python -m pip install .
memery node-check
memery mcp-check
```

The check creates two disposable SQLite databases in a temporary isolated home, explicitly transfers fictional selected Passport records, checks exact historical/current revisions and Steelprint evidence, rejects incorrect digest and conflicting history, verifies idempotence and project isolation, compiles context and reopens the receiving database. It emits only check names and pass/fail status. It does not execute a model, send messages over a network, open the user's configured memory or prove distributed consensus. Exit code 0 means the synthetic local checks passed; it is not evidence of independent external facts or real model performance.

Run `memery --stdio` when connecting a trusted local MCP host. Use a dedicated OS account or separate storage/configuration per independent operator. Set `MEMERY_DB_PATH` and `MEMERY_DATA_DIR` to separate private locations for distinct deployments; do not share home configuration between mutually untrusted operators. See the [technical reference](REFERENCE.md#local-http-owner-boundary)'s local HTTP owner and project-reader boundaries for loopback-only use. Do not expose the owner endpoint publicly.

## 2. Optional isolated Linux container

This is a source-build Dockerfile, not a pre-published registry image. Build locally with a trusted Docker installation. Build dependencies require network access. The runtime uses an unprivileged user and publishes no port. Explicitly disable networking for the local check and stdio participant.

```sh
docker build --target core -t cogcontinuum:core .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges cogcontinuum:core
docker build -t cogcontinuum:local .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges cogcontinuum:local node-check
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges cogcontinuum:local mcp-check
docker volume create cog-node-a
docker run --rm -i --network none --cap-drop ALL --security-opt no-new-privileges -v cog-node-a:/home/cog/.memery cogcontinuum:local --stdio
```

Use separate named volumes for separate participants; never share private databases with untrusted participants or mount the Docker socket. The MCP host starts the stdio container. Use host resource limits and rootless Docker when available. The build context is deny-by-default and includes only required source/package files. Do not add private data to included source. Dependencies are not fully locked; record the tested source revision locally. Other architectures and operating environments need their own validation.

The Full `mcp-check` starts the actual installed MCP stdio service in isolated temporary homes, writes a synthetic constraint through the tool API, compiles it, restarts the server and checks a separate node cannot see the original data. It is local runtime evidence, not a remote federation test.

## 3. How to help

| Contribution | Requirements and useful output |
| --- | --- |
| CPU/local deployment | Run the isolated check; report source SHA, OS, architecture, Python version and aggregate pass/fail. |
| Independent node experiments | Use separate private volumes/accounts and explicitly approved synthetic Passport transfers; report duplicate, conflict and restart behavior. |
| Local model/GPU experiments | Voluntary, bounded compute; use the existing pinned behavioral replay interfaces with public synthetic inputs. Review each model destination and authorization. |
| Hosted model interoperability | Only with the operator's own authorization and budget. Never send real memory by default, expose keys or silently retry. Report aggregate outcomes, costs and failures. |
| Infrastructure/security | Review isolation, backup/recovery, authentication, revocation, quotas and protocol proposals. Do not operate a publicly reachable federation with the current reference node. |
| Code, tests, docs and translations | Read AGENTS.md; reuse existing interfaces; submit a small PR with a concrete regression or improvement. |

Use GitHub Issues for sanitized deployment reports. See [CONTRIBUTING.md](CONTRIBUTING.md). Participation grants no access to another operator's cognition, credentials, model account or machines. No mandatory central service, token, payment, provider, donation or automatic enrollment is introduced. No condition is added to the Apache-2.0 license.

## 4. Readiness and privacy boundaries

Keep private memory local. Review all selected revisions/evidence and the receiving project before real transfers; use the existing interactive Passport CLI for real export/import. A digest proves content consistency, not identity, consent, factual truth or execution authority. Preserve disagreements. Never publish private databases, Passport bundles, prompts, responses, secrets or raw traces.

Live federation, authenticated subject membership, revocation, signed causal event replication, partition-safe execution ownership, independent evidence verification and measured multi-model contributions remain development and validation work. A successful local check or container run must not be reported as successful multi-node networking, real-model intelligence, independent engineering outcome verification or GridRule production readiness.

Questions and contributions: https://github.com/chinaofwarrior/CogContinuum/issues
