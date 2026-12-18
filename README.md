# CogContinuum

**Preserve cognition. Transcend models.**

Local-first infrastructure for verifiable cognitive continuity and an eventual federated cognitive intelligence network.

[简体中文](README.zh-CN.md) · [Deployment](COMMUNITY.md) · [Technical reference](REFERENCE.md) · [Contributing](CONTRIBUTING.md) · [Engineering charter](AGENTS.md) · [License](LICENSE)

[Project website](https://cogcontinuum.benjamin0123.chatgpt.site) · [Private-node deployment and acceptance](DEPLOYMENT.md)

[![Regression tests](https://github.com/chinaofwarrior/CogContinuum/actions/workflows/tests.yml/badge.svg)](https://github.com/chinaofwarrior/CogContinuum/actions/workflows/tests.yml)

CogContinuum separates durable knowledge, constraints, provenance, responsibilities and evidence from a replaceable model. Agents and models are participants, not the network itself. Today it provides local cognition and portable, explicitly authorized Passport exchange. The federated network is a development goal, not a deployed public service.

## Choose a deployment edition

One source tree, one cognition implementation, several deployment profiles. Editions are not separate protocol versions or independently versioned forks.

| Edition | Runtime | What you can do |
| --- | --- | --- |
| **Core / CPU** | Python 3.10–3.12, no third-party runtime packages | Local cognition and Passport CLI, offline synthetic node check, trusted Python integration |
| **Full / MCP** | Python venv with existing dependencies | Full memory, vector search, MCP stdio, loopback HTTP, core tools |
| **Docker Core / Full** | Linux containers, local source build | Isolated deployment with independent volumes; Full runs the actual MCP server |
| **Model Lab** | Full checkout and your own approved local chat-compatible model | Bounded synthetic A/B or A/B/C behavior comparisons; no default model or credentials |
| **Federation (optional reference)** | [Separate extension](extensions/federation/README.md); not a public service | Signed local Passport exchange and scoped revocation; remote federation and independent evaluation remain incomplete |

### 1. Core — lowest setup cost

Clone the repository; no pip install, API key, GPU, model download or server is required for the offline check.

```sh
git clone https://github.com/chinaofwarrior/CogContinuum.git
cd CogContinuum
python -I -S run_server.py --core node-check
python -I -S run_server.py --core --help
```

The source launcher uses the standard library with site-packages disabled. It exposes local setup/profile and Passport tools, not vector search, MCP or HTTP. Real Passport operations require an existing explicitly selected local project and interactive digest confirmation. See the [deployment guide](COMMUNITY.md) and [Passport reference](REFERENCE.md#local-passport-transfer).

### 2. Full — MCP client and memory service

From the cloned checkout, use a fresh virtual environment:

```sh
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install .
cogcontinuum node-check
cogcontinuum mcp-check
```

The existing `memery` command remains supported. For an owner-authorized local MCP client configure its stdio command to the absolute path of the installed `cogcontinuum` (or `memery`) executable with `--stdio`. Use a dedicated OS account/configuration and database per independent operator. The full service can access that operator's memory; do not share its owner credential.

An optional loopback-only HTTP service can be started with `memery serve --host 127.0.0.1 --port 8765`. Read [the HTTP boundary](REFERENCE.md#local-http-owner-boundary) first; configure a random owner token via a trusted secret mechanism, and never expose this endpoint to the public Internet. The [project-scoped reader](REFERENCE.md#optional-project-scoped-http-cognitive-reader) is read-only, not multi-tenant federation.

### 3. Docker — independent local deployment

```sh
docker build --target core -t cogcontinuum:core .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges cogcontinuum:core
docker build -t cogcontinuum:full .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges cogcontinuum:full mcp-check
```

Both targets use a non-root runtime and no published port. For real local MCP operation use an independent private named volume per participant as described in [COMMUNITY.md](COMMUNITY.md). The runtime commands above explicitly disable networking; the Full build may download dependencies. No registry image is claimed to have been published.

### 4. Model Lab — optional, locally approved research

Use a Full installation and your own trusted chat-compatible server on numeric loopback. From the checkout:

```sh
python -m examples.run_local_transfer --help
python -m examples.run_local_transfer --port 8000 --model YOUR_LOCAL_MODEL --text-control --control-format projection
```

The tool displays the exact synthetic requests, oracle, destination and call count for review and requires an explicit confirmation before dispatch. Replace the port and model with your own reviewed settings. Never paste a key or private memory. No paid account is required by CogContinuum; compute and provider costs are the operator's responsibility. A synthetic experiment does not establish real-world cognitive superiority.

## What is implemented

- Project-scoped cognitive recall, immutable revision identities, declared conflicts and explicit revisions.
- Passport v1–v5: selected histories and evidence, local authorization, validated atomic import and duplicate-safe replay.
- Steelprint evidence and provenance; hashes establish integrity, not truth or source authenticity.
- Model-neutral bounded context compilation, responsibility ledger, action governance and local evidence-gated acceptance.
- Frozen behavioral evaluation plans, holdouts, independent disclosure grants and local adapter interfaces.
- Offline synthetic checks across two databases; Full `mcp-check` exercises real stdio tool calls, process restart and independent storage.

## Optional network and economy extensions

Install the independent [Federation](extensions/federation/README.md), [Network Evaluation](extensions/network_eval/README.md), or [PoCC test-credit Economy](extensions/economy/README.md) packages only when needed. The local core has no dependency on them. The economy is a finite host-attested test-point simulation, not a currency, monetary reward, wallet or guarantee of earnings. The network evaluation reference uses signed fictional contributions and the existing pinned scorer; no real network or model performance claim is made.

## Community and security

Contribute CPU compatibility testing, independent local nodes, opt-in model experiments, security reviews, evidence research, translations or code. No mandatory provider, paid account, token, donation or private-memory sharing. Use [GitHub Issues](https://github.com/chinaofwarrior/CogContinuum/issues) for sanitized reports. Follow [CONTRIBUTING.md](CONTRIBUTING.md).

**Do not expose a public federation yet.** The [separate federation extension](extensions/federation/README.md) provides local signed exchange, scoped revocation and single-authority commitment fencing. The optional one-shot private-network mTLS transport reference does not establish physical multi-machine interoperability, public service safety, independent identity/evidence verification, partition-safe external execution or real cross-provider network performance. No global mandatory belief, implicit disclosure or unrestricted execution authority is introduced. Never commit private conversations, keys, real databases or hidden model state.

Read the complete [technical reference](REFERENCE.md) for APIs, trust boundaries and all existing capabilities. See [AGENTS.md](AGENTS.md) for acceptance criteria. Code, integration, execution and independently verified outcomes are distinct.

## License and acknowledgements

Apache-2.0. Derived from [Cognilattice](https://github.com/Fintechain/Cognilattice); original [LICENSE](LICENSE) and [NOTICE](NOTICE) retained. The existing `memery-mcp` package name is preserved for compatibility. Contributions are welcome across backgrounds and beliefs, with care, honesty, humility, privacy and consent.

## Cognitive consistency development specification
[Evidence-governed cognitive continuity](COGNITIVE_CONTINUITY.md) defines the next development priority: enforce durable decisions at governed action boundaries, audit causal chains including prior AI instructions, and require evidence for acceptance. This is a normative roadmap, not a claim that every contract is implemented.
