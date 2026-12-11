# CogContinuum Network Evaluation

Optional orchestration package. It reuses the federation's signed event
exchange, the original context compiler, and the existing pinned
three-arm replay runner. It does not introduce a new cognition or scoring
algorithm, provider client, automatic model dispatch or reward calculation.

```sh
python -m pip install --no-deps -e .
python -m pip install -e './extensions/federation'
python -m pip install -e './extensions/network_eval[dev]'
python -m pytest extensions/network_eval/tests
```

`prepare_synthetic_experiment(seed=42)` uses independent fresh core and
federation databases for two fictional knowledge contributors and a receiving
subject. The first supplies a safety constraint and a classification;
the second supplies the routing mapping and a signed later correction.
Three signed Passport transfers are applied through the original importer.
This returns a private frozen comparison plan and an aggregate fixture receipt.
There are no remote calls. This is a public synthetic fixture, not a hidden
benchmark or proof of real cross-machine replication.

`prepare_comparison_pair` independently checks the structural oracles for
single and joint contexts, uses the same JSON representation and same
question, and verifies that the single context is a strict subset by exact
revision identities. The existing three arms are reused:

- baseline: no retrieved cognition;
- text_control: single-node JSON cognition;
- inherited: joined JSON cognition.

The existing scorer's "structure" contrast here means joint minus single,
not a comparison of text vs structured representation. The report states
the interpretation explicitly; answer/decision outcomes remain distinct
from citations. `run_comparison` requires a separately retained plan pin,
trusted model adapter, local store and exact durable disclosure grant from
the original replay API. For each additional model, review and authorize
a fresh destination and single-use grant; there is no automatic dispatch.
A host can reuse the existing loopback adapter from the source checkout.
Reports preserve failure denominators, paired uncertainty, attempted
wire-byte counts and observed local adapter wall time. Wire bytes are not
tokens, and provider charges are not measured.

Tests use a deterministic test double that reads the actual supplied wire.
A gain on that fixture proves only the synthetic plumbing and scoring
behavior, not actual cross-model or network intelligence. External model
identity, independently authored holdouts, task diversity, matched resource
budgets, real remote nodes, costs and independent evidence are required
before claiming cognitive or economic benefit. No result automatically
becomes an authoritative belief, action or mining reward.

Apache-2.0; original LICENSE and NOTICE retained.
