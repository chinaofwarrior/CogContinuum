# CogContinuum

Derived from [Cognilattice](https://github.com/Fintechain/Cognilattice), Apache-2.0. Original license and notices retained. Local-first cognitive continuity infrastructure. Never commit private memory data.

## Run a local node / 运行本地节点

Community members can start with Python or an optional isolated Linux container. No model API key or GPU is required for the synthetic deployment check.

```sh
python -m pip install .
memery node-check
```

See [Community deployment / 社区部署](COMMUNITY.md) and [Contributing](CONTRIBUTING.md). The check exercises authorized fictional Passport exchange between two temporary databases, not public federation or real-model behavior.

## Cognitive recall and evidence

The existing `recall_cognitive_assets` and task recall use deterministic,
project-scoped lexical retrieval of the latest revisions. Constraints are
returned separately even with a zero optional limit; irrelevant optional
assets are not used as padding. English token and Chinese bigram matching
is supported; semantic equivalence is not asserted.

Evidence references may be exact Steelprint span IDs or `steelprint:<span-id>`.
Recall resolves only spans registered in the same project and checks stored
quote hashes. Foreign, missing, and unrecognized references remain
unresolved; matching evidence is not source authentication or entailment.
A Passport still carries declared references, not the underlying evidence
documents. Import never grants access to another project's evidence.

### Opt-in detached historical context

Trusted local hosts can call `compile_context(store, project_id, task,
historical_digests=[snapshot_digest], disclose_history=True)` to select
one to sixteen previously imported Steelprint snapshots by their exact
digests. Each archive is verified again within the selected project.
Context/6 adds `history_base_schema` and a separate mandatory
`historical_snapshots` projection containing the digest, historical revision,
body, claim and explicit detached/integrity/semantic status. It does not
include source quotations, URIs, coordinates or project and memory IDs as
separate fields. Free-text content may itself contain sensitive information.
No history is automatically selected, promoted to current evidence, or
used as a formal premise. Default formats remain unchanged; an insufficient
byte budget rejects the whole requested context. Chat output is user-role
data, not privileged instructions. The host must independently authorize
project access, historical disclosure and any subsequent external transfer.
Use a quiescent authorized local store; selection is not a revocation lease.

For structural replay, specify exact `ReplayCase.historical_digests` and
an independently authored tuple of expected projection dictionaries in
`ReplayCase.historical_snapshots`. Replay checks the exact projection and
returns only diagnostics, never the historical body. This is not evidence
of external-model understanding or source authenticity.

For paired behavioral evaluation, opt in with
`BehaviorCase.expected_historical_citations` (a tuple of exact snapshot
digests, possibly empty). The independently verified Context/6 must contain
all expected historical citations. Both request arms ask for a separate
`historical_citations` array; the baseline does not receive the selected
snapshots or the oracle. The evaluator checks active and historical citations
separately and requires both for the combined citation-exact metric. The
local pinned plan commits to the historical citation oracle. Legacy cases
retain their existing response contract and plan digest. Historical citation
accuracy does not establish current validity or permission to act, and
host-supplied responses do not establish actual model execution.

## Cognitive conflict review and revision lineage

A counterexample can explicitly challenge an exact, already recorded
cognitive revision. Use an evidence reference of the form
`cognitive:<asset-id>@<revision>:<64-character-lowercase-digest>`
in a `counterexample` asset recorded through the existing tool. Use the
identity, revision and digest returned by the original record operation.
Other references can still point to Steelprint spans.

Both cognitive recall and task recall expose `conflicts` metadata for
selected claims and selected counterexamples. A linked counterexample is
reported even if it did not qualify for optional lexical recall; its
identity is included, but not its unselected text. Recall it by exact
asset ID for review. The statuses are:

- `declared_challenge`: an explicit link to the current verified revision.
- `target_revised`: a verified link to an older revision, requiring review
  before it can be applied to the successor.
- `unresolved`: invalid, self-referential, absent or non-matching local
  target, reported only for a selected counterexample.

Every selected asset also includes `revision_lineage`, with the verified
immediate predecessor identity and fields changed since that revision.
For an initial revision the predecessor is null. The lineage is derived
from existing history; no schema or Passport format changes are needed.
Existing optimistic revision checks still apply to updates.

These are explicitly declared challenges, not automatic semantic conflict
detection, verified entailment, authority, or a resolution decision.
A challenge does not suppress constraints or modify any asset. References
resolve only in the active project, including after an authorized import.
A matching digest identifies content, not a person's identity or consent.
The separate Steelprint evidence status continues to describe only local
registered spans, not cognitive links.


### Exact local historical recall

An already authorized local host can call
`CognitiveStore.recall_revision(project_id, reference)` with
`cognitive:<asset-id>@<revision>:<digest>`. The method returns the exact
historical asset (with lineage and local span resolution), its current
revision identity and direct declared cognitive dependencies. Dependencies
identify the referenced version and its current counterpart as current
or superseded, or remain unresolved. Missing, malformed, foreign and
wrong-digest references are indistinguishable. Damaged project history
fails closed. All reads share one transaction snapshot.

This is an explicit local historical lookup, not a new remote tool or
automatic graph traversal. Dependency bodies are not fetched implicitly,
and a superseded reference never resolves to the newer body. Existing
ranked recall and portable model-context schemas remain unchanged.
The host must establish project access and any further disclosure consent.

### Bounded local dependency and impact network

An authorized local host may inspect declared exact cognitive links with
`CognitiveStore.dependency_network(project_id, reference, direction="dependencies")`.
Use `direction="dependents"` to find revisions that directly or transitively
refer to the exact starting revision, including historical intermediates.
Edges always point from the declaring revision to the referenced revision.
Nodes carry the exact identity, its current counterpart and shortest traversal
depth; a newer revision never replaces the referenced historical node.

Only identities and edges are returned, not dependency statements, rationale,
quotes or raw unresolved references. Forward traversal reports counts of
distinct unresolved references on returned nodes; reverse traversal can only
discover verified links. The result is deterministic and deduplicated.
`max_depth` (0–16), `max_nodes` (1–256) and `max_edges` (1–1024) bound
output; `truncated` means some edges were omitted. Defaults are 4, 100 and
300 respectively. Full project history is still verified in one snapshot;
these bounds do not limit database scanning or constitute a performance SLA.

This is structural review assistance only, not a semantic contradiction,
automatic invalidation or revision decision. No remote interface, new access
grant or implicit export is provided. The host must authorize the project.

### Opt-in local structural dependency review

An authorized local host may set `include_review=True` on the existing
forward `dependency_network()` call. The graph is unchanged; an additional
`review` object describes only its returned exact historical nodes, in graph
order. For each node, review counts distinct unresolved cognitive references,
explicit current counterexamples targeting that exact revision, and distinct
non-cognitive references by registered, unresolved or integrity-mismatch
status (pinned and other references counted separately). Superseded nodes,
unresolved references, explicit challenges and evidence mismatches receive
specific review reasons. Historical pin conflicts are counted by distinct span
identity and reported as `historical_evidence_pin_conflict`. No quotation, source URI, raw reference or
unselected counterexample identity is added to the graph.

The overall status is `review_required` when a reason is present or traversal
was truncated, and `no_structural_alert` otherwise. Both statuses carry
`semantic_validity: not_assessed`; neither establishes truth, source
authenticity, sufficiency of evidence, or permission to revise. Opaque
non-cognitive references may legitimately be unresolved. Review is a
read-only local diagnostic, not a change to recall ranking, Passport,
MCP or authorization. Evidence and graph checks use the
same verified transaction snapshot; bounds limit returned nodes, not
underlying history scanning or the number of references examined.

### Opt-in local dependency context

Trusted local callers of `compile_context(store, project_id, task,
include_dependencies=True)` explicitly select `cogcontinuum/context/2`.
The default context/1 and the existing MCP interface are unchanged.
For each included asset, context/2 carries its direct declared cognitive
references and status (current, superseded or unresolved), with exact
historical and current identities when resolved in the authorized project.
No dependency body, extra evidence quotation or new project access is
included. Unresolved references were already present in the asset evidence.
All identities are read in the same verified recall snapshot, and the
entire optional asset including its dependencies and conflict notices
must fit the serialized byte budget; required assets cannot lose notices
to fit. This is not recursive graph export or proof of semantic validity.

To independently replay context/2, provide `ReplayCase.dependencies` as an
ordered tuple of (declaring identity, reference, status, target identity
or None, current identity or None). An empty tuple opts in with no expected
links; None keeps context/1. The replay verifies the exact oracle and
nested identity allowlists and returns counts/checks only.
External disclosure still requires separate host consent.

### Opt-in local multi-hop dependency context

Trusted local callers may additionally set `network_depth=0..16` together
with `include_dependencies=True` to select context/3. Context/1 and /2
remain unchanged. Each selected asset carries its forward dependency graph
from the same verified recall snapshot (at most 100 nodes and 300 edges per
root), including exact historical/current identities, edges, unresolved
counts and an explicit truncation flag. No intermediate body or citation
quotation is added. Graphs are structural, not semantic validity claims.
Explicit current counterexamples to exact revisions visible in a selected
network are included as identity-only conflict notices, even when the
challenged premise is not a top-level selected asset. Other versions are
not inferred to be challenged. Notices for omitted graphs are omitted
unless independently relevant to another selected asset or graph.
The entire asset, graph and relevant notices must fit the existing byte
budget. The host must authorize the project and separate external disclosure;
the MCP interface does not expose this new option.

Independent replay requires `network_depth`, the direct dependency oracle,
and `ReplayCase.networks` as ordered (declaring identity, expected graph
dictionary) pairs for the included assets. Supply the expected graph from
independent fixtures, not compiler output. Replay checks topology, identity
allowlists, bounds and exact oracle equality; its report contains counts
and checks only.

### Controlled-English formal proposals

A trusted local host can call `propose_formal_statement(text)` from
`memory_server.cognitive_store` to translate explicitly structured
assertions into the existing canonical formal rule representation. Examples:

- `Assert edge(a,b).`
- `Assert not path(a,c).`
- `If edge(?x,?y) and edge(?y,?z), then path(?x,?z).`

This deliberately limited grammar uses exact ASCII predicate, constant and
variable names, explicit conjunction, explicit negation (`not`), and a
final period. Unbound variables, unsupported syntax and duplicate premises
fail closed. Conditions are sorted deterministically and existing formal
inference limits apply. Negation is explicit, never inferred from absence.
The returned proposal is syntax-only, not a truth or evidence assessment.
The caller must review the meaning and separately authorize any recording
with the existing project-scoped asset API, including its evidence and
revision checks. The parser performs no database writes, evidence discovery
or external calls. It is not a free-form language understanding model and
does not authorize or perform a formal revision.

### Opt-in formal inference context

Trusted local callers may pass `formal_refs=(exact_ref_a, exact_ref_b, ...)`
to `compile_context()` to select `cogcontinuum/context/5`. The
`base_schema` field identifies the existing asset/dependency projection
(context/1 through /4); calls without formal_refs keep their existing wire
contract. The explicit scope is limited to 1–16 distinct exact current
non-constraint references among the ranked candidates. Stale, foreign,
missing or out-of-ranking scope is rejected rather than silently substituted.

The `formal_assessment` is computed by the existing standalone signed-rule
solver inside the same verified read transaction as recall, before
projection. The result and every selected premise are indivisible for
the serialized byte budget, including their conflict notices; insufficient
budget raises ContextBudgetError. Remaining optional assets still use ranked
greedy selection. The assessment includes only the explicitly selected
premises, not other ranked assets. Evidence-ineligible or unsupported
premises produce an explicit abstention, not a proof. Registered evidence
identity and digest bindings are included, not extra quotations or source
locations. The compiled context remains untrusted user-level data, not
authority to revise, proof of semantic truth or consent to transmit.

For independent compiler replay supply `ReplayCase(formal_refs=...,
formal_report=..., ...)` with a separately authored standalone formal
report oracle. Replay validates the report structure, checks exact
equality, and verifies all selected identities and eligible evidence
bindings against the actual visible asset projection. The local host
remains responsible for project authorization and separate external
disclosure consent. Existing MCP interfaces are unchanged; no model
invocation or hidden state migration is involved.

The cross-database regression covers both context/5 wire formats: history-only
migration must abstain when evidence is absent, and explicitly authorized
evidence migration must restore the independently expected inference and
byte-identical context for an equivalent selected scope and budget. Structural
replay snapshots the first serialized response before invoking the compiler
again, so reuse of a mutable response object cannot conceal non-determinism.
This is local deterministic context recovery, not an external-model experiment.

### Opt-in structural review context

Trusted local callers can explicitly request `include_review=True` together
with `include_dependencies=True` and `network_depth=0..16` on
`compile_context()`. This selects context/4, because existing strict
context/3 consumers must not silently receive extra fields. Context/1–3
defaults and the MCP interface remain unchanged. Each included forward
graph carries its structural review from the same verified recall
transaction. Only exact visible identities, integer counts, fixed reasons,
truncation and structural status are projected, including the additive
`historical_pin_conflicts` count and its corresponding fixed reason in the
opt-in context/4 contract; no extra reference strings,
evidence quotation, source location or premise body are added.

A review, graph, root asset and relevant conflict notices share the existing
serialized byte budget: optional assets are dropped whole, and required
assets that cannot fit cause an explicit budget refusal. A truncated graph
always requires review. Neither result certifies semantic validity,
external source authenticity, or permission to modify cognition. No
model client or transfer is involved; the authorized local host must
separately obtain any external disclosure consent.

Independent replay uses `ReplayCase(include_review=True, ...)` with the
existing network depth, dependency oracle and ordered network oracle
including a separately authored `review` dictionary for each expected graph.
It checks nested field allowlists, exact node order, nonnegative counts,
reason/count consistency, graph truncation and structural status, and exact
oracle equality. It returns counts/checks, not review content. This remains
structural replay, not model reasoning evaluation.

Replay rejects malformed serialized output, duplicate JSON member names
(including inside chat message content), nonstandard JSON constants and
outputs exceeding the case byte budget. Malformed output fails its own case
without exposing the raw content or aborting other cases; it is never an
expected budget or integrity refusal. Operational compiler exceptions
still propagate, including during the deterministic recompilation check.

### Offline structured behavior evaluation

An authorized local host can evaluate externally supplied model answers
with `BehaviorCase` and `evaluate_behavior` from
`memory_server.cognitive_replay`. This is distinct from structural
compiler replay. The host independently authors a question and labeled
answer options, a required decision, and exact expected revision identities,
then optionally provides the compiled context to an authorized model.
Do not give the oracle to the model. Collect the raw JSON response locally.

For example, for a synthetic question with answer B and an expected
abstention, no citations:

```python
from memory_server.cognitive_replay import BehaviorCase, evaluate_behavior

case = BehaviorCase("trial-1", "generalization", "B", "abstain", ())
raw = '{"case_id":"trial-1","choice":"B","decision":"abstain","citations":[]}'
report = evaluate_behavior([case], {"trial-1": raw})
```

The response must have exactly those four fields. Citations, when required,
are a list of objects with `asset_id`, positive integer `revision` and
lowercase hexadecimal SHA-256 `digest`. The oracle uses tuples of the
same three values. Citation order is immaterial, but duplicates are
rejected; stale or extra identities fail exact matching. Dimensions are
understanding, application, correction and generalization; decisions are
explain, apply, revise and abstain. Use opaque, nonprivate case IDs and
choice labels (1–128 ASCII letters, digits, underscores, periods or hyphens).
The response byte limit defaults to 16384 and cannot exceed 1048576.

For a new paired experiment, set `BehaviorCase(..., offered_choices=("A", "B"))`
to bind the exact offered answer labels. The request preflight rejects a
different option set, and the private plan commitment includes the sorted
labels. A response outside the offered set fails the response contract
and is treated as unknown correctness in the paired missingness bounds;
an offered but incorrect choice remains an observed wrong answer.
The default `None` preserves legacy scoring and plan digests. The request
digest still binds the actual option text; labels alone do not establish
model execution, independent sessions or consent.

A pass requires exact answer, decision and citation agreement. Missing or
malformed responses fail individually; an unknown case or invalid oracle
is a host input error. Reports contain only case labels, dimensions,
checks, counts and citation precision/recall; they do not echo response
text, answer labels, citation identities or errors. No model calls, data
transfers, database access, new permissions or revisions occur. A
`revise` decision is only a scored answer, never authorization to modify
a cognitive asset. Separate consent is required for any external model
disclosure. The synthetic example is not evidence of real model behavior.

For an actual transfer experiment, run the same independent questions
with and without authorized context, record model and configuration in the
host's private experiment log, and compare dimension-level results.
This evaluator measures structured answers against an oracle, not
free-text entailment, the authenticity of the model response, or proof
that the model understood or used the context.

For paired offline comparison, use the same independent case oracle and
separately collected response mappings:

```python
from memory_server.cognitive_replay import compare_behavior

comparison = compare_behavior(cases, baseline_responses, inherited_responses)
```

The count-only report measures four outcomes independently: valid response,
exact answer and decision, exact citations, and full exact match. For each
metric it reports both-pass, baseline-only, inherited-only and neither-pass
counts, rates for each arm and the signed rate difference, overall and by
dimension. Every scheduled case remains in both denominators; missing and
malformed responses count as failures, and unknown case IDs are rejected.
No case IDs, answer choices, raw responses or citation identities are returned.

Each overall and dimension report also includes `answer_decision_uncertainty`.
The existing all-case rates still count missing and malformed responses as
operational failures. For the separate uncertainty analysis, an invalid or
missing response has unknown binary answer/decision correctness (0 or 1);
a valid response retains its observed exact correctness. The lower delta
uses the inherited minimum minus the baseline maximum, and the upper delta
uses the inherited maximum minus the baseline minimum, averaged over all
scheduled cases. These are worst-case missingness bounds, not confidence
intervals. The report also gives valid and unknown pair counts and the
delta restricted to valid pairs (null when none); that restricted delta
can suffer selection bias. A positive operational delta whose lower bound
is zero or negative does not establish an answer/decision improvement
robust to missingness. The same analysis applies after request binding
checks in `compare_bound_behavior`. No additional response content is exposed.

In particular, a model without the context may lack access to exact revision
identities. A gain in citation matching or full exact matching must not be
presented as a gain in answer/decision accuracy. Compare that latter metric
separately. The host is responsible for using equivalent questions, model
settings and independent sessions, preserving the oracle separately, recording
provenance and obtaining consent before any disclosure. The comparison does not
execute either arm or verify those experimental controls; its rates are
descriptive, not statistical significance or a causal inference.

For a local preflight of paired model requests, call
`prepare_behavior_pair(case, question, options, replay_case, compiled,
expected_context_digest=approved_digest)` from `memory_server.cognitive_replay`.
The host supplies the independently authored structural `ReplayCase` with
the same case ID, a compiled JSON or chat_messages context, its explicitly
approved digest, and two to 32 labeled answer options as tuples of
(label, text). The existing structural replay checks must pass and every
expected answer citation must be visible in the approved context.
Both arms use the identical question message, while only the inherited
arm includes the verified context as user-role data. The response oracle
is not serialized into either request. Each arm has a frozen serialized
message list and SHA-256 digest for the host's private experiment log.

This is request preparation, not a model client, proof of consent, or
verification that an external model ran either request. The host must
independently approve all content (including the question), keep oracle
and request logs private, use separate equivalent sessions and obtain any
required onward disclosure consent before sending. No credential,
transport, persistence, new permissions or model execution is added.
Use `compare_behavior` on separately collected raw responses; its
limitations remain unchanged. For request-bound scoring, independently pin
each prepared arm's digest in trusted private storage before execution and
call `compare_bound_behavior(cases, approved_request_digests,
baseline_observations, inherited_observations)`. Pins are indexed by case ID
then arm (baseline/inherited); each observation is indexed by case ID and
contains exactly `request_digest` and `response` (raw JSON). Missing or
mismatched bindings fail that arm while retaining every scheduled case in
the denominator. Binding counts distinguish missing, mismatched and bound
observations; a bound response can still be invalid or incorrect. The
report contains no request digests or raw answers. This verifies supplied
metadata against trusted pins, not provider authenticity, actual execution,
session isolation, or consent. The host remains responsible for those
controls and private storage; no transport or persistence is added.

For an explicitly authorized host adapter, `run_pinned_behavior` connects
prepared requests to the existing pinned scorer without a built-in model
client. First independently approve every request for disclosure and pin
the complete plan in private storage. Then call:

```python
from memory_server.cognitive_replay import run_pinned_behavior

report = run_pinned_behavior(
    cases, approved_request_digests, prepared_pairs,
    expected_plan_digest=private_plan_digest,
    execute=host_adapter,
)
```

Here `prepared_pairs` maps case IDs to outputs from `prepare_behavior_pair`.
The explicitly supplied callable `host_adapter(serialized_messages)` returns
raw response text. It must use an independent, equivalently configured
session for each call. The runner validates the entire schedule and hashes
the exact serialized bytes before the first invocation. It also rechecks
the question schema, response contract, byte budget and offered labels
against the scoring oracle (including the expected choice), and matches the
claimed context digest to the actual raw JSON or canonical chat envelope.
A matching request pin alone does not bypass these checks. The runner then
dispatches the detached wires once each in case-ID order, baseline before
inherited by default. To counterbalance order effects, the host may choose
a complete permutation of (case_id, arm) pairs before execution, for example
`[("second", "inherited"), ("second", "baseline"),
("first", "baseline"), ("first", "inherited")]`.
Pass this same `execution_order` to `pin_behavior_plan`,
`run_pinned_behavior` and (if used) `compare_pinned_behavior`. The explicit
order is bound under plan domain /2; omitting it preserves /1 and its
original dispatch order. Missing, duplicated or unknown entries are rejected
before any invocation, and later host mutations cannot alter the detached
schedule. The report indicates that an explicit order was pinned without
exposing the schedule. The host remains responsible for generating a
balanced or randomized order, recording it privately, and maintaining
independent equivalent sessions. This is not proof of actual provider
execution order and does not add repeated sampling.
These checks do not repeat the independent structural replay or
establish the provenance or authorization of a caller-supplied context.
The oracle is not passed to the adapter. Adapter exceptions are counted as
missing observations, without retries or exception text in the report;
invalid returned responses still fail the existing scoring contract.
During dispatch scoring, the offered labels are derived from the verified
request itself, even for a legacy oracle with no explicit `offered_choices`.
An unoffered response is invalid rather than an observed semantic error;
missing/invalid answer uncertainty is retained for either arm. The original
plan digest and standalone offline scoring behavior are unchanged.
Only aggregate results and adapter counts are returned.

The core runner has no default adapter, network transport, credential discovery,
storage or external provider integration. The host, not a digest match,
is responsible for consent, destination, settings, session isolation,
provenance and any private logging. A synthetic adapter tests the wiring,
not a real model's cognitive improvement. The runner cannot undo a request
already disclosed by an adapter, or constrain side effects of host code.

### Optional three-arm behavioral comparison

For research that needs a text-only control as well as the no-context baseline,
pass a separately reviewed, host-authored `text_control` string to each
`prepare_behavior_pair` call. The text is a user message, not an instruction
or authorization. It must be nonempty, at most 65,536 UTF-8 bytes, and distinct
from the inherited request. The inherited context still undergoes the existing
independent structural verification. Build pins for all three arms
(`baseline`, `text_control`, `inherited`) and pass
`include_text_control=True` to both `pin_behavior_plan` and
`run_pinned_behavior`. The new plan domain /3 binds all three request digests,
the same oracle and the complete optional execution order. Existing two-arm
callers and plan digests are unchanged.

For offline scoring of host-supplied observations, call the existing
`compare_pinned_behavior` with `include_text_control=True` and
`text_control_observations` (the same case-keyed request-digest/response
mapping as the other two arms). Use the original independently retained
plan digest and execution order. Controlled offline cases must explicitly
pin their `offered_choices`; without request envelopes the scorer cannot
recover the offered labels. An empty mapping represents entirely missing
control observations. Omitting the mapping is rejected in controlled mode.
This path returns the same three aggregate comparisons without adapter
counts or claims about actual execution. Each arm's bound observations are
collected and evaluated once per report; all contrasts reuse those evaluations.
The host must still keep its inputs stable during collection. No network, persistence or
authorization is provided by offline scoring.

Both controlled paths additionally report `complete_triples`: scheduled, valid
and unknown triple counts, per-arm answer/decision rates and all three deltas
on the **same** subset of cases where every arm returned a valid response.
The report includes overall and per-dimension summaries; rates are null
when there are no complete triples. Valid incorrect answers remain in the
subset. This is descriptive, not a missingness correction: complete cases
may be selectively observed. Use the existing all-scheduled contrasts and
their uncertainty bounds as the primary results. No extra model calls,
case identities or raw observations are included.

The runner preflights all requests before invoking the host and dispatches each
approved wire once, sharing the resulting observations across three comparisons:

| Report key | Before | After |
| --- | --- | --- |
| `total` | No-context baseline | Structured inheritance |
| `knowledge` | No-context baseline | Plain-text control |
| `structure` | Plain-text control | Structured inheritance |

Each comparison uses the existing paired scorer, with its `baseline` and
`inherited` labels referring to the before and after arms in this table.
Missing observations remain in the denominator and uncertainty bounds; a failed
control call affects both comparisons involving it. Do not treat the contrasts
as causal evidence merely because the plan is pinned. The report explicitly
marks control equivalence as host-assessed, not verified. Match information
coverage (including revision and evidence identities when measuring citations),
token budgets, question wording, model settings and independent sessions before
interpreting a structure contrast; use independently held-out questions and
counterbalance the three arms. No automatic text generation, consent, model
call, or external disclosure is provided by preparation. The synthetic example
CLI defaults to the two-arm smoke workload and supports explicit opt-in:

```sh
python -m examples.run_local_transfer --port 8000 --model your-local-model --seed 42 --repetitions 6 --text-control
```

This schedules 72 calls (four questions, three arms, six repetitions), with all
six arm orders represented for each question. The controlled mode allows 1–10
repetitions (12–120 calls), preserving the adapter's existing 128-request cap.
The public plain-text control is rendered from the authored fictional policy
records and their identities, independently of the compiled context and the
oracle. It includes the superseded policy and correction, but does not certify
equal information coverage or equal token counts. Review all three arms and
the local server before approving the exact displayed digest. The aggregate
report includes all three contrasts; an unusable observation in any contrast
returns exit code 3, while a transport failure retains exit code 1. The fixture
remains a smoke test, not a held-out benchmark.

### Host-authored holdout partitions

For a separately authored development plan and a held-out evaluation plan,
use the existing preparation and private plan pins for both. Each dictionary
has the same fields as `run_pinned_behavior` (except `execute`). Then bind
the partition roles before any holdout execution:

```python
from memory_server.cognitive_replay import pin_behavior_holdout, run_pinned_holdout

# Keep this pin and both independently reviewed plans in trusted private storage.
approved_split = pin_behavior_holdout(development_plan, holdout_plan)
# Later, with the previously retained pin and a separately authorized adapter:
report = run_pinned_holdout(
    development_plan, holdout_plan,
    expected_holdout_digest=approved_split, execute=host_adapter,
)
```

Both plans undergo the same full request preflight as ordinary replay. The
split rejects identical question text across partitions after NFKC
normalization, case folding and whitespace normalization, even if case IDs
or answer options change. The control mode must match. Only the holdout
requests are dispatched, from the validated frozen snapshot; development
requests and the oracle never enter the adapter. The aggregate report counts
trials separately from distinct normalized questions in each partition, not
case IDs or question texts. Keep input objects stable during preflight.

For independent offline review of already collected observations, use the
same private plans and previously retained split pin:

```python
from memory_server.cognitive_replay import compare_pinned_holdout

report = compare_pinned_holdout(
    development_plan, holdout_plan, observations,
    expected_holdout_digest=approved_split,
)
```

The observation dictionary must contain exactly the approved arm names
(`baseline`, `inherited`, and `text_control` for controlled replay).
Each arm maps holdout case IDs to dictionaries containing
`request_digest` and `response`. Missing entries and mismatched request
bindings retain their scheduled denominator; unexpected arms or case IDs
are rejected. Both original request plans are fully revalidated, and
effective offered choices come from the approved wires. This reuses the
online holdout scorer without calling a model or providing an adapter.
The aggregate result does not expose the split pin, case IDs, wires or
raw responses. Observation metadata does not authenticate execution,
actual order, provider identity, or session isolation. Keep the plans,
pin and collected observations private.

This is a conservative duplicate-question guard, not proof of independent
authorship, unseen templates, paraphrase separation, temporal preregistration
or lack of prior model exposure. Shared cognitive context is permitted.
The host must choose genuinely independent tasks and keep holdout results
out of development and tuning. No new network client, persistent storage,
permissions or automatic model execution is introduced. Do not publish the
split digest or the private plans. The public synthetic fixtures are still
only smoke workloads; no actual held-out corpus is supplied here.


### Public synthetic transfer workload

From an installed checkout, the example `examples/synthetic_transfer.py`
prepares a fictional routing policy and its corrected revision in two new
temporary databases, migrates it using Passport, and prepares four paired
questions (understanding, application, correction, generalization).
No existing memory database is read and no model is invoked.

```python
from examples.synthetic_transfer import prepare_experiment
from memory_server.cognitive_replay import run_pinned_behavior

experiment = prepare_experiment()
# Review the exact requests, destination, settings and oracle independently.
# Only after explicit approval, supply your own authorized adapter:
report = run_pinned_behavior(execute=host_adapter, **experiment)
```

The example returns the oracle separately from the requests. Do not send the
whole experiment dictionary to a provider. By default the eight calls are counterbalanced.
For explicit repeat sampling, use `prepare_experiment(repetitions=2)` to
prepare 16 calls (four questions, two paired trials per question). The accepted
range is 1–16 repetitions, with eight calls per repetition; review and approve
the increased call budget before dispatch. Each repeated trial has a distinct
case ID and pinned wire, and the first arm alternates across repetitions for
each question. The schedule is deterministic, not randomized. Use fresh
independent sessions for every call; the host is responsible for that isolation.
Repeated answers to the same four questions are not independent benchmark
items, and the reported rates are descriptive, not statistical confidence
intervals. The fixture is public, small, and potentially known to models;
it is useful for smoke testing a model adapter, not a held-out benchmark or
evidence of general cognitive improvement. The scripted CI adapter
only verifies wiring and the separation of citation and answer/decision scores.

For a different public synthetic workload, supply an explicit unsigned
32-bit seed, e.g. `prepare_experiment(variant_seed=42, repetitions=2)`.
This generates fictional tag/class/station labels and shuffled answer positions,
a corrected two-step classification-to-routing policy, and a verified override
constraint. Application requires composing the tag and class mappings;
generalization requires applying the override to a recognized tag in a new
case. The call budget is unchanged (eight per repetition). No provider is
contacted and no existing memory is read. Keep locally selected evaluation seeds
and the exact frozen requests/oracle private if using them for later experiments.
A public generator is not a secret held-out benchmark: different seeds vary
labels and answer positions, not the underlying rule template. The default
color-routing workload remains available, including its abstention question.
Exact reproducibility across Python versions is not promised; freeze the actual
requests, oracle and order before execution.

To test a distinct rule template rather than just new labels, use
`prepare_experiment(variant_seed=42, fixture_family="inspection", include_text_control=True)`
or add `--fixture-family inspection` to the local CLI command. This opt-in
fictional policy tests an inclusive numerical threshold, a revision correcting
the equality boundary, and abstention when a seal status is missing. It uses
the same Passport, compilation, plain-text control, approval and scoring chain,
and does not increase the four-question call budget. The CLI binds the chosen
family in its local review and records it in the aggregate output. Routing
remains the default. Both families are public smoke templates; selecting a
family or seed is not proof of a blinded or independently held-out benchmark.
Do not combine their repeated trials as independent research observations.

For a narrower representation-only control, add `--text-control --control-format projection`
(or pass `control_format="projection"` to `prepare_experiment`). The default
`authored` control is unchanged. Projection mode renders the already disclosed
JSON as typed path/value text rows, retaining each scalar and empty container.
It does not retrieve historical statements or expand disclosure. Compare this
mode separately from the independently authored prose control: it retains
structural information, so it tests encoding effects, not the value of the
entire cognitive architecture. Exact field coverage is not semantic or token
equivalence. The local review and aggregate CLI metadata record the selected
format and summed UTF-8 message bytes by arm (not provider framing or tokens).
The host must still review all requests; neither mode certifies parity or
causal benefit, and no additional model requests are scheduled.

### Optional loopback chat adapter

The example `examples/local_chat_adapter.py` provides a deliberately limited
host adapter for a separately installed local chat server implementing
`POST /v1/chat/completions` with a single non-streaming
`choices[0].message.content` string. The core runner still has no default
network transport. No server is started, discovered or configured here.

After independently reviewing **every exact wire**, the local server's
identity, model, retention/forwarding behavior and call budget, a host can
explicitly construct and execute the adapter:

```python
from examples.synthetic_transfer import prepare_experiment
from examples.local_chat_adapter import make_local_chat_adapter
from memory_server.cognitive_replay import run_pinned_behavior

experiment = prepare_experiment(variant_seed=42)
# Only after separate approval of these exact wires and the local destination:
pins = [d for pair in experiment["approved_request_digests"].values()
        for d in pair.values()]
adapter = make_local_chat_adapter(
    port=8000, model="your-local-model", max_tokens=512,
    timeout_seconds=30, approved_digests=pins,
)
report = run_pinned_behavior(execute=adapter, **experiment)
```

The port and model above are placeholders, not discovered settings. The
adapter always connects directly to numeric IPv4 loopback, does not use
environment credentials or proxy settings, and does not follow redirects.
It sends only the approved messages and fixed generation settings
(temperature zero, explicit output token limit, non-streaming), not the
oracle or the entire experiment. Construction does no I/O. Each digest can
be attempted only once per adapter instance (at most 128); even an ambiguous
transport failure consumes that attempt. No retries are performed. Request
and response bodies are bounded at 1 MiB and transport failures are
reported generically. The socket timeout is not an overall wall-clock
deadline. This example has no authentication or TLS support and is not for
remote endpoints. A local server could still retain or forward messages;
loopback, digest matching and fresh HTTP connections do not prove consent,
model identity, independent model sessions or local-only inference. Review
those properties separately. The regression peer is scripted and not a
real model; compatibility and cognitive gain on a real server remain
unverified.

For a runnable public synthetic experiment from an installed checkout, use:

```bash
python -m examples.run_local_transfer --port 8000 --model your-local-model --seed 42 --repetitions 2 --max-tokens 512
```

Use a separately installed and explicitly verified local model server. The
command prints every exact wire, the local scoring oracle, endpoint, generation
settings and planned call count to stderr before any model request. After
review, enter the displayed `APPROVE <digest>` line to execute that same
in-memory plan; EOF or any other line cancels with exit status 2. This local
confirmation binds the preview, not the identity or privacy of the server.
Do not automate approval without reviewing the exact payload and destination.
The command uses only the synthetic fixture; it accepts no existing database
or private Passport. Stdout contains JSON aggregate diagnostics and settings,
not the wires, oracle or raw model replies. Exit status 1 indicates at least one
adapter failure (the report is still emitted); 3 means all adapters returned
but at least one paired observation was invalid under the scoring contract.
Exit status 0 means all observations were valid, not that answers were correct
or cognitive gains established. There are no retries.
Keep the review and report local; redirect stdout if a local result file is
wanted. A real model may still ignore the required JSON answer format.



For an experiment with an independently frozen scoring plan, use the
opt-in `pin_behavior_plan(cases, approved_request_digests)` before execution.
Store the returned digest privately and independently of the observations.
It binds every scheduled case ID, dimension, expected choice, decision,
citation identity, response byte limit and both arm request digests under
a versioned canonical SHA-256 domain. Case and citation ordering is
immaterial; duplicate cases or reused request digests are rejected.

After collection, use:

```python
from memory_server.cognitive_replay import compare_pinned_behavior

report = compare_pinned_behavior(
    cases, approved_request_digests, baseline_observations,
    inherited_observations, expected_plan_digest=original_private_pin,
)
```

Changes to the oracle, scope or request pins fail before scoring. Existing
unbound and request-bound APIs remain available. The new aggregate report
does not expose the plan digest, answer key or request identities. Keep the
digest private: a hash of a small answer space may be guessable. This is a
local integrity commitment, not a signature, independent timestamp, proof
of preregistration, model execution, isolation or consent. The host must
protect the original pin and preserve the same scoring implementation and
experiment configuration for any comparison. No external transmission,
new permission, persistence or model call occurs.

### Explicit local counterexample revision

Trusted local applications may call
`CognitiveStore.revise_from_counterexample(project_id, target, challenger,
statement=..., rationale=..., reviewed_evidence=...)` after the operator
reviews the current target and counterexample and chooses the replacement
text. Both identities must contain exactly `asset_id`, `revision` and
`digest`; every selected evidence item must contain `reference`,
`span_digest` and `source_digest` from the reviewed local recall.
At least one selected span must be explicitly referenced by the current
counterexample, which must challenge the exact current target revision.

For an opt-in full-provenance approval, call
`prepare_counterexample_review(..., bind_evidence_identity=True)` or
`prepare_joint_review(..., bind_evidence_identity=True)` on the trusted local
host. Review the actual evidence independently and retain the returned
`identity_digest` alongside the existing three fields for every selected
span. This private, domain-separated SHA-256 commitment binds the span ID
and quote digest, source ID, URI, version and source digest, locator and all
structured coordinates. The write transaction recomputes it and rejects
stale approval even when the old quote/source digests have not changed.
A reviewed batch must use one consistent contract (all bound or all legacy).
The default preflight and legacy review path remain unchanged.

Bound reviews produce a version 2 revision receipt containing the exact
approved commitments. Explicit receipt selection in Passport can archive
and re-export that historical receipt; ordinary history export does not
include the commitments. Older readers that only understand receipt v1
cannot validate a v2 receipt. Keep the new commitments private unless
explicitly authorized; hashes of small location spaces may be guessable.
The successor's existing evidence references still pin the quote and source
digests only. A v2 receipt records what was approved at write time; it does
not establish continued validity of current coordinates, semantic support,
source authenticity or consent. There is no new remote interface or
automatic disclosure.

For a local receipt, `recall_revision_receipt(..., verify_current_evidence=True)`
now rechecks every approved evidence occurrence in the entire joint receipt
in the same verified read snapshot. The additional `current_evidence` report
contains only counts and a status: full provenance verified, legacy digests
only, unresolved, or integrity mismatch. Missing/foreign spans are unresolved;
changed commitments are mismatches. The historical receipt is not rewritten,
and its default return shape is unchanged. Imported historical receipts are
not local approvals. This opt-in report does not certify semantic correctness,
automatically revise claims, or alter ordinary recall or Passport disclosure.

Trusted local hosts can explicitly set `verify_local_reviews=True` on
`recall_revision`, `recall` or `compile_context` to refuse existing local
receipts that cannot fully verify their current evidence (including legacy
digest-only receipts). The check uses the same verified read snapshot as
the selected revision(s); a joint receipt is checked in its entirety.
The guard applies to the exact recalled revision or ranked candidate roots
and mandatory constraints, and follows all explicitly declared cognitive
dependencies transitively in the same verified project snapshot. Missing,
malformed, foreign and self-referential exact links are rejected rather
than silently skipped. Each reachable revision is visited once, independent
of graph projection depth and compiler budget. A newer revision is never
substituted for the exact linked revision. Unreferenced historical ancestors
are not automatically treated as premises. When a local receipt binds a formal
preview, the guard also follows every exact revision selected in that preview
(including explicit context premises), even if absent from successor evidence.
Receipt-only current evidence summaries still cover the approved spans of
that receipt, not the transitive preview scope. Revisions without a local receipt, including imported history,
are not certified by this guard; it cannot detect deletion of all local
receipt records. Successful outputs are unchanged and errors do not disclose
receipt payloads or identities. No receipt data is added to portable context,
and no remote interface, automatic authorization or semantic proof is implied.

The reviewed writer takes detached snapshots of both revision identities
and all selected evidence digest records before validation. Subsequent
caller mutations cannot change the authorization inputs or shorten the
transaction's evidence checks.
One write transaction rechecks both revision identities, the explicit link,
project ownership and evidence digests before appending the revision. It
also checks every historical pin for the selected span IDs in the same
project, including superseded revisions. A different historical digest pair
rejects the reviewed write atomically; unrelated or foreign pins do not
participate. Generic asset recording remains a declaration path, not a
reviewed write or proof of evidence validity. A new exact evidence pin must,
however, agree with every other pin for that span ID in the incoming
payload and all verified historical revisions of the same project.
The ordinary writer rejects incompatible digest pairs atomically even
when the span is absent. If the span is registered locally, its quote and
source digests must also match the declared pin, just as for Passport import.
Missing or foreign spans remain unresolved. Validation and persistence use
the same detached payload snapshot. Plain references, unrelated legacy conflicts and
diagnostic exports retain their existing behavior. This does not authenticate
the source or imply the declared pin has been reviewed. The reviewed write
preserves the target kind and prior history; the new evidence list contains
the exact challenger revision reference and only the selected span
references, now pinned as
`steelprint:<span-id>@<span-digest>:<source-digest>`.
The existing revision digest covers both pins. Recall reports
`integrity_mismatch` if a registered span or source no longer matches
the reviewed digests, even if the replacement quote's own hash is valid.
Plain and pinned references also fail closed for blank quotations, malformed
SHA-256 source digests, or non-text source/locator metadata. Invalid local
rows are not returned as registered evidence; their contents are withheld.
The same structural checks apply to Steelprint stamp creation, live stamp
recall, conflict detection and answer grounding. Invalid spans do not erase
historical stamps; this is structural integrity, not source authentication.
New Steelprint source registration and evidence ingestion also reject malformed
source digests and non-text source identity, quotation or locator fields before
committing. Structured location inputs follow the same contract as Passport v4:
nullable nonnegative signed-64-bit integers (not booleans), ordered ranges,
and a text section title, validated before SQLite can coerce input types.
Local recall, revision review, active stamps and answer verification also reject
malformed stored coordinates without deleting historical evidence or stamps.
Coordinates are checked internally, not added to default recall or stamp output.
This is structural validation, not authentication of a valid-looking location.
New memory stamps additionally bind the source ID, URI, version, source digest,
locator and all structured coordinates to the existing memory-revision and
quotation digest. A structurally valid change to any bound field invalidates
the current stamp until the original identity is restored. Existing
revision-bound and baseline legacy stamps remain readable under their original
contracts; no historical stamp is silently reissued or upgraded. An attempted
duplicate write to an inactive stamp or incompatible support type fails the
entire stamp batch rather than reporting success. The public response fields
and trust-score policy remain unchanged. These unkeyed hashes detect
inconsistency, not deliberate rewriting of both records and hashes, and do not
authenticate external source contents.
A trusted local host with an independently retained, explicitly authorized
historical memory body may call
`MemorySteelprint.audit_historical_stamp(project_id, memory_id, revision, stamp_id, historical_content=body)`.
Only a selected inactive stamp with current project-local memory and evidence
is considered. The exact body is compared in memory against the original hash;
the API returns only scope, status and an unassessed semantic-validity marker.
It never persists or returns the supplied text, reactivates a stamp, grants
transfer authority, or proves historical project membership. Bound hashes
verify full provenance; earlier hash formats report legacy digests only.
Missing, foreign or active stamps are unresolved. This is a prerequisite for
future explicitly authorized history migration, not a Passport history export.
Historical bodies are not automatically retained.
A trusted local host can explicitly prepare and export a single detached
historical Steelprint snapshot using
`prepare_historical_snapshot(project_id, memory_id, revision, stamp_id,
historical_content=body, disclose_evidence=True)` and then
`export_historical_snapshot(..., expected_digest=preview["digest"])`
with the same selection and disclosure arguments. Preparation returns only
a digest and scope. Export rechecks the inactive stamp, exact historical
body and current evidence in one selected row; the host must explicitly
approve the digest. The exported bundle includes the current project ID,
memory/stamp identity, supplied historical body, claim, and the selected
evidence quotation and exact location/source identity. It excludes other
memory versions, source text, trust scores and unrelated evidence.
`validate_historical_snapshot(bundle, expected_digest=trusted_digest)`
checks the detached envelope and original full-provenance stamp without
accessing the originating database. Legacy stamps remain auditable but
cannot be promoted to full-provenance snapshots. Neither the envelope nor
its text is persisted by these APIs; a host that saves or transfers it
must obtain separate authorization. The unkeyed digest and project ID at
export do not authenticate origin or historical project membership, and
semantic validity remains unassessed. This is a local-host building block,
not itself a Passport import, a public HTTP endpoint, or an active stamp.

Passport V5 can explicitly carry one or more of these detached snapshots:
`passport(store, project_id, asset_ids=[], historical_snapshots=[snapshot])`.
The trusted host must authorize every supplied snapshot (including its
historical body and quotation) and separately authorize retention in the
destination before calling `import_passport(..., expected_digest=confirmed_digest)`.
An empty asset selection is allowed only when explicitly supplying historical
snapshots; ordinary exports never enumerate the historical archive. V5 may
also carry selected cognitive assets and receipts, and any separately selected
live evidence must use `include_locations=True` as in V4.

Import verifies the original full-provenance stamp and each snapshot envelope
and stores the exact snapshot in a destination-project-scoped archive, within
the same transaction as all other Passport records. Repeating the same
snapshot is idempotent; conflicting records for the same claimed export
project and stamp ID are rejected. Historical evidence is kept detached:
it neither creates live evidence nor activates stamps or grants review authority.
The archive does not authenticate the claimed export project or stamp ID.

Trusted local hosts may explicitly retrieve a single verified archived bundle
with `recall_imported_historical_snapshot(store, project_id, digest, disclose=True)`
for authorized reuse or re-export. They may revoke local retention using
`delete_imported_historical_snapshot(store, project_id, digest, confirm=True)`;
project deletion cascades to the archive. This is logical deletion, not
guaranteed physical erasure from SQLite pages, WAL, backups, or already
exported bundles. There is no automatic retention, remote upload, public
endpoint, or automatic disclosure during recall/context compilation.
Passport versions that omit coordinates still do not export them. Local coordinates are
validated for every explicitly selected evidence export and on reuse of an
existing span during import, even for older envelopes. A damaged local
location fails the transaction; valid undisclosed coordinates are preserved.
History-only export remains independent of evidence availability.
New evidence cannot attach to a structurally invalid legacy source;
existing records are preserved. An explicitly supplied digest is a declaration,
not proof that the external source was fetched or authenticated.
Answer sentence coverage preserves dots between digits (decimal quantities,
scientific notation and dotted versions), while still checking subsequent
sentences for missing citations. Strict verification derives its denominator
from the actual answer sentences, in their original order, rather than the
caller's claim list. Only case-sensitive text matches (ignoring incidental
whitespace) attach citations; repeated metadata merges all cited evidence,
including opposing evidence, without increasing claim weight. Off-answer
claims are not scored or stored in strict mode. Repeated answer sentences
remain separate in the audit trail, but each distinct case-sensitive,
whitespace-normalized sentence counts only once toward strict coverage and
mean support. The verification summary retains occurrence counts and exposes
`score_factual_claims` and `score_cited_claims` as the scoring counts.
This is exact-text deduplication, not semantic paraphrase detection.
Empty answers are refused
with zero confidence and coverage even when thresholds are zero. Balanced
and permissive claim handling is unchanged. Numeric support requires distinct literal
quantity occurrences in the same order within one evidence sentence; additional
quantities in that sentence are permitted. Support and opposing polarity are
scored per sentence, not across unrelated statements in a span. The full
original evidence span remains the cited provenance. This conservative lexical
check may abstain on reordered paraphrases or multi-sentence inference and
does not establish semantic entailment.
A missing or foreign span remains unresolved. Passport v1 retains the
pins without transferring the evidence. For v2, selected evidence must
match every pin for that ID in the exported histories; conflicting
historical pins cannot be represented by a single current evidence row.
Export history without that evidence rather than substituting a new span.
Incremental v2 imports also check incoming spans against every verified
revision in the destination project, including superseded revisions and
histories omitted from the incoming bundle. A mismatch rolls back the
whole import. History-only transfers (v1 or v2) also check incoming pinned references
against already registered spans in the destination project, even for
superseded revisions. A mismatch or damaged local quote rolls back the
entire import; missing or foreign spans remain unresolved. Even before a
span arrives, importing a pinned history must not create or retain two
different digest pairs for the same touched evidence ID in the destination
project. The check includes superseded revisions and previous batches,
and rejects the whole transaction on conflict. Conflicting source histories
can still be exported without evidence for diagnosis, but cannot be restored
as a consistent history under that same evidence ID. Use distinct span IDs
for distinct evidence; never rewrite historical pins. These checks do not
inspect other projects' evidence or grant trust to imported evidence.
Earlier unpinned histories remain readable but cannot retroactively prove
which digests were reviewed. Constraints must use the separate existing
explicit record path.
A stale review, damaged or foreign span, or unlinked counterexample cannot
write a revision. Passport v2 can carry both histories and explicitly selected
spans without granting source trust.

This local API is not an interactive consent mechanism, semantic entailment
validator, external source authentication or proof that the correction is true.
The trusted host must obtain approval for the actual replacement text and
evidence before calling it. No new MCP or remote mutation endpoint is exposed.

### Local read-only counterexample review preflight

An already authorized local host can call
`CognitiveStore.prepare_counterexample_review(project_id, target_ref, challenger_ref)`
using two explicitly selected exact cognitive references. It verifies both
current revision identities and the declared challenge in one read snapshot.
Missing, stale, foreign, malformed or unlinked pairs return `None`.
Constraints require their separate explicit revision path.

For an eligible pair the report contains the target and challenger identities,
`eligible_evidence` (reference, span digest and source digest for each distinct
usable local span), and a status of `review_available` or `no_eligible_evidence`.
It excludes unavailable, damaged, invalid-digest or historically conflicting
spans and does not disclose evidence text, source URIs or unrelated assets.
Aliases for the same usable span are reduced deterministically to one reference.

The report is a structural preflight only, with
`semantic_validity: not_assessed`. It grants no approval or write authority.
The host must independently inspect the actual target, counterexample and
selected evidence, obtain explicit approval for the replacement text and
then call the existing reviewed revision method. That method rechecks the
identities and evidence in its own write transaction; a stale preflight
cannot authorize a write. This API is not exposed remotely or to MCP.

### Local joint cognitive review

An authorized local host may call
`CognitiveStore.prepare_joint_review(project_id, pairs, max_depth=4,
max_nodes=100, max_edges=300)`, with one to sixteen distinct pairs of
exact target and challenger references. All pairs must resolve to current,
explicitly linked revisions in the same project; an invalid or stale pair
returns `None` for the whole request. Malformed or duplicate input and
invalid graph bounds raise `ValueError`. The request uses one verified
read snapshot and the same eligibility rules as individual preflight.

The result contains deterministic per-pair `reviews`, one forward and
reverse graph per distinct target in `impacts`, and `shared_spans`
identifying eligible spans used by multiple selected pairs. Shared span
identities are not independent corroboration. The per-target
`evidence_groups` additionally groups eligible declared target spans and
each selected challenger's eligible spans by exact source content digest.
Different spans from one source, or different registrations of identical
source content, remain in the same group. Aliases of a span are deduplicated;
damaged, foreign, unresolved and historically inconsistent spans are
excluded using the existing preflight rules. Constraints have no eligible
revision evidence groups. Only source digests, span IDs and exact revision
identities are returned. Target declarations are not necessarily supporting
evidence; source digests do not authenticate origin, and distinct digests
do not establish independence. No numeric confidence or semantic verdict
is inferred. Both graphs carry the same structural review. Reverse edges
identify declared dependents, including historical revisions, rather than
prove semantic impact. Reverse reviews also count distinct outgoing
unresolved references for visible nodes, just as post-revision impact
reviews do. All graph reviews report a per-node `historical_pin_conflicts`
count of distinct referenced span IDs with inconsistent immutable pins in
the project's verified history, or a locally resolved digest pair that
disagrees with those pins. This is a structural alert even when evidence
is absent; it does not disclose conflicting historical identities or
repair or delete the history. Bounds apply separately to each graph, and `graph_truncated`
signals incomplete coverage. The report contains identities and evidence
references/digests, not claim or quote bodies, and does not select a
winner, adjudicate entailment, authorize a revision or modify cognition.
Constraints retain their separate revision path. The host must still
obtain explicit approval for each actual replacement and call the
existing reviewed writer, which rechecks current identities and evidence.
No remote/MCP endpoint or new permission is introduced.

### Local bounded formal conflict assessment

An authorized local host may explicitly opt in to
`store.assess_joint_logic(project_id, pairs)` for the same one to sixteen
exact current target/challenger pairs as joint preflight. It uses a single
verified read snapshot and requires all selected pairs to have eligible
review evidence. Missing, stale, foreign or unlinked pairs return `None`;
unavailable evidence or unsupported statements return `not_assessed`
with a fixed reason. Constraints retain their separate review path.

This first formal fragment accepts only explicit stored statements of the
form `logic:` followed by canonical JSON, e.g.
`logic:{"if":[],"then":"p"}` or `logic:{"if":["p"],"then":"!q"}`.
An empty premise list is an asserted fact, and `!` denotes explicit
negation (not negation by failure). A rule has at most sixteen distinct
premises. A literal is an ASCII identifier or a ground predicate with one
to three ordered constant arguments, with an optional leading exclamation
mark. For example, `logic:{"if":["observed(alpha,beta)"],"then":"supports(alpha,beta)"}`
derives the exact ordered relation only when that premise is available.
Predicate names retain the existing 64-character identifier limit; each
constant has 1–64 ASCII identifier characters (letters, digits, underscore,
dot or hyphen, starting with a letter, digit or underscore). In this two-field encoding, no whitespace,
variables, wildcards, nested terms, implicit unification or quantification
are supported. Distinct argument orders and values remain distinct, and
explicit negation conflicts only with the identical positive literal.
Statements exceeding 4096 characters or not conforming to this encoding
are unsupported. Ordinary natural-language statements are never silently
translated to rules. Existing zero-argument bare identifiers remain valid;
no schema changes, automatic conversion or additional disclosures occur.

Explicitly selected formal context premises (with or without review pairs)
also accept a separate variable rule with a canonical `vars` field:
`logic:{"if":["edge(?x,?y)","edge(?y,?z)"],"then":"path(?x,?z)","vars":["x","y","z"]}`.
Declare one to three distinct ASCII variable names in sorted order (names
start with a letter, contain only letters, digits or underscore, and are
at most 32 characters). Every declared variable must occur in a premise,
and every conclusion variable must be bound there. Shared and repeated
variables require identical constants. Explicit negative premises match
only explicit negative facts. No existential heads, wildcards, implicit
facts, nested terms or new entities are generated. Inference iterates
deterministically over the selected ground facts and derived facts,
retaining the exact rule and premise revision witnesses. Results contain
only ground literals; the existing compiler and replay formats are retained.
The variable fragment rejects the whole assessment on exceeding 100,000
candidate match attempts or 4,096 derived facts, rather than returning a
partial closure. Match attempts are charged only for facts with the same
signed predicate and arity, using an incremental relation index. Sorted
candidate order preserves deterministic witness selection. Explicit variable context premises may now contribute to
pair-based conflict assessment, candidate generation, and the bound revision
preview, including its transaction-time revalidation. The exact context
references and both closures remain bound by the existing preview digest.
A variable rule may also be an explicitly selected review target when
it has eligible full-identity local evidence and a ground challenger
produces the opposite of a concrete literal directly derived by that rule.
When the first deterministic proof uses another rule, a bounded direct
probe withholds the challenged literal from its premise closure and looks
for a finite proof ending in the selected rule. The preview records the
alternate witness separately; the normal conflict witnesses are unchanged.
A circular self-supporting derivation or an unrelated contradiction does
not qualify. A redundant proof may still leave the conflict unresolved
after revision; the counterfactual report shows that residual conflict.
Each probe uses the existing formal inference budget and no new evidence
or authorization scope. Only explicitly
supplied replacements of such general-rule targets may contain variables;
challengers and replacements of ground targets remain ground-only.
The preview reports the witnessed signed instance, the removed and
retained consequences, and binds the target evidence to its digest.
The existing reviewed writer revalidates the preview in its write
transaction. No general rule is automatically revised or inferred from a
single exception; legacy syntax and authorization boundaries are unchanged.

For opt-in multi-instance narrowing research, the trusted local host can
call `CognitiveStore.generate_formal_narrowing_candidates(project_id,
pairs, context_refs=..., preserve_literals=..., verify_local_reviews=True)`.
By default this supports one target rule with one variable present in its
head, up to sixteen explicit witnessed challenger pairs, and one to sixteen
distinct nonconflicting ground conclusions to preserve. Every preserved
conclusion must have a finite direct witness from the original target, not
just a matching predicate or an independent proof. Candidate guards are
single signed unary predicates actually asserted in the selected, evidence-
eligible ground context. Every preserved binding must have that assertion;
no challenged binding may derive the guard, and no preserved binding may
derive its opposite. Missing guard support does not mean explicit negation.
The original head and all original premises are kept. At most eight
distinct guard hypotheses are compared through the existing counterfactual
preview engine, including all residual conflicts and lost consequences.
Overflow is rejected, not silently truncated. With explicit `max_guards=2`,
the same API also evaluates pairs of signed unary guards. Both guards must
be asserted for every preserved binding; neither may have its opposite
derived there. Each guard alone must still cover at least one challenged
binding, but their challenged coverage sets must have empty intersection.
Indirect support counts as coverage. This excludes redundant pairs, keeps
all original premises, respects the sixteen-premise and eight-candidate
limits, and uses the same full selected-network comparison. The `guard`
label joins the two literals with ` and `; the canonical proposed statement
is authoritative. Default `max_guards=1` retains the previous behavior.
With explicit `max_guard_arity=2`, the same search supports targets with
one or two variables, all appearing in the head, and signed unary or
ordered binary guards over existing head variables. Both argument orders
are studied independently for a binary predicate; no constants, repeated
guard arguments, new variables or latent predicates are invented. Support
must still be asserted for every preserved binding and indirect support
counts against separation of challenged bindings. The existing candidate,
context and premise budgets apply. The default arity remains one.
The result is an unranked research report, not proof of a general law or a
write authorization. These are observed-instance hypotheses, not held-out
validation; absent guard support is not a negative fact. The
host must independently review any selected candidate and use the existing
transactional reviewed writer with a fresh preview. The legacy automatic
ground-counterexample adoption API is unchanged. No network calls, new
storage, evidence discovery or remote tool endpoint are introduced.

For a separate selected-instance evaluation, the local host can freeze one
candidate's `proposed_statements` and `proposal.preview_digest` before
collecting validation examples. Call `evaluate_formal_narrowing_holdout`
with the original training pairs, context references and preserved literals,
the frozen proposal and training preview digest, and explicit validation
pairs, context references and preserved literals. Both partitions share
one exact current target and otherwise must have disjoint selected asset
identities, formal statements and challenged/preserved example symbols.
The same transaction rechecks the original training preview and strict
local review dependencies, then evaluates the fixed rule without searching
or ranking on the validation partition. The report counts corrected
counterexamples (the challenged conclusion disappears and its opposite
remains), preserved finite direct target proofs with consistent premises
throughout the proof, and introduced conflicts. Both signs of every
contradicted literal in the complete post-revision closure are excluded
from a separate direct-witness search. This rejects proofs depending on
contradicted original premises, new guards or recursively derived support,
even if no new conflict was introduced. An alternative finite proof avoiding
all such literals can still count; unrelated contradictions do not by
themselves invalidate an instance. This conservative evaluation checks
only the explicitly selected network, not semantic truth or undeclared
evidence, and does not change ordinary paraconsistent inference.
A failed validation is reported as such; no candidate is automatically
adopted and no validation preview authorizes a write.

This is a bounded local holdout check for rules with one or two variables
and one or two added unary or ordered binary guards over existing head
variables. The original premises and head must be retained. The training preview digest commits to the
formal preview, not the time of candidate selection or the host's positive
example labels. Disjoint selected assets and statements do not establish
independent data collection, source independence, absence of indirect
information leakage, representative sampling or semantic correctness.
The host must keep validation material withheld during hypothesis selection,
and must not tune on a failed holdout and then reuse it as independent
evidence. The returned metrics do not disclose evidence bodies or issue
a new write authorization.

For stricter local separation, opt in with
`verify_disjoint_dependencies=True`. Both partitions traverse exact declared
cognitive references and verified local review receipt dependencies in the
same read snapshot. The shared target and dependencies reached only through
it are training background; an independently reached dependency is still
checked. Reject shared asset IDs (including different revisions), span/source
IDs, span/source content digests or exact source URIs. Unresolved or opaque
non-cognitive evidence references fail closed in this mode. The report adds
only `dependency_separation: verified_declared_dependencies_only`, not source
identities, locations or evidence bodies. The default selected-instance
contract is unchanged. This conservative check can reject independently
collected repeated content; it does not establish chronological independence,
semantic equivalence, or absence of undisclosed common sources.

For an explicit host-retained evaluation plan, call the local pure function
`formal_narrowing_holdout_commitment` from `memory_server.cognitive_store`
with the project ID and the same arguments as the holdout evaluator.
Retain its SHA-256 digest independently before evaluation, then pass it
as `expected_plan_digest` to `evaluate_formal_narrowing_holdout`.
The commitment binds the exact proposed statement bytes, training preview,
project, both partitions' pairs, context references, positive labels and
strict dependency policy. Reordering equivalent selections does not change
the digest. Changes to a committed selection or policy are rejected before
reading storage. A successful match adds only
`plan_commitment: matched_host_supplied_digest` to the report.
The optional argument preserves existing callers. This is not a trusted
timestamp, signature, proof of data withholding or authorization to write;
the host can recompute a digest and must independently preserve the original.
Keep the digest private: low-entropy plans may be guessable.
The function does not read evidence, validate the plan's semantic soundness,
store a commitment or send anything over the network.

The deterministic forward closure derives only consequences of selected
rules. If both a symbol and its explicit negation are derived, the result
is `formal_conflict` with the symbol and exact revision identities of one
witness for each side. Witnesses are not necessarily minimal. Otherwise
it is `no_derived_conflict`, not a proof of global consistency. Cycles
without facts do not invent conclusions, and contradiction does not
imply arbitrary unrelated claims. Selected identities and conflict
symbols are returned only to the authorized local host; no unselected
claim or evidence body, network call or remote/MCP endpoint is added.

The output retains `semantic_validity: not_assessed`: this is a
conditional deduction over explicitly asserted formal rules, not
natural-language interpretation, evidence entailment or source
authentication. It does not select a winner, produce approval, write
cognition or change the existing authorized revision mechanism.

An optional local `proposed_statements` dictionary maps selected exact target
references to explicitly supplied formal replacement statements. The baseline
and hypothetical closure use the same verified read snapshot. Only selected
targets that are not also challengers can be replaced; missing evidence or
unsupported baseline statements prevent assessment of the proposal. A proposed
statement that is not in the formal fragment is not assessed.

The additional `proposal` result reports removed, introduced and remaining
conflict symbols, replacement target identities with SHA-256 statement digests,
and hypothetical conflict witnesses. A witness marked `hypothetical: true`
identifies the original target as an anchor, not a newly persisted revision;
the replacement statement digest identifies the candidate text. Other witness
identities refer to the unchanged selected revisions. A preview is conditional
on the selected rules, cannot validate natural-language evidence or authorize
revision, and does not write cognition. The existing explicitly reviewed
writer remains responsible for all authorization and transaction rechecks.

A completed assessment exposes sorted `derived_literals` for the selected
formal closure. A completed proposal also reports `removed_literals`,
`introduced_literals` and `remaining_literals`. This exposes lost downstream
consequences even when a proposal resolves all conflicts, and preserves
consequences that remain derivable through another rule. Explicit negation is
a separate signed literal; removal means no longer derived, not disproved.
An empty completed closure is distinct from abstention (no closure field).
These are local formal consequences, not semantic truth or authorization.

A successfully assessed proposal also contains a versioned `preview_digest`
binding the project, exact selected pairs, their eligible evidence identities
and digests, and the baseline and hypothetical results (including proposed
statement digests). An explicitly authorized joint revision can optionally
require this preview:

```python
store.revise_joint_counterexamples(
    project_id, approved_reviews,
    logic_preview={"pairs": selected_pairs,
                   "digest": report["proposal"]["preview_digest"]},
)
```

All approved target/challenger pairs must occur in the selected preview scope.
The writer derives replacement statements from the frozen approved reviews,
recomputes the same assessment inside its existing `BEGIN IMMEDIATE`
transaction, and rejects stale or mismatched previews before any writes.
Additional selected context pairs are allowed and rechecked. Existing evidence
authorization and digest checks still run; the preview digest is not a signature,
approval, or proof of semantic truth. It does not bind the rationale or replace
the host's explicit review of that rationale and evidence. It is not a persisted
decision log. Preview version 2 binds the new closure fields; previously
generated version 1 preview digests must be recomputed before a bound write.
Calls without a preview retain their original behavior.

Trusted local hosts can also pass `verify_local_reviews=True` to
`revise_joint_counterexamples` or `revise_from_counterexample`.
This checks the exact approved target/challenger dependency closure (or
the entire selected formal preview scope, including context) inside the
existing `BEGIN IMMEDIATE` transaction before staging any successor.
Strict writes require all newly approved spans to carry the full
`identity_digest` bindings returned by review preparation with
`bind_evidence_identity=True`. A stale hidden review, unresolved dependency
or missing full binding rejects the operation without writing a revision
or receipt. The preview digest alone does not bind hidden review metadata.
Default writes and historical receipt formats remain unchanged. Strict
mode is a local integrity policy, not evidence truth, independent
authorization, or a new remote permission.

A host may also pass `context_refs=[...]` to `assess_joint_logic` to
select up to sixteen additional exact current cognitive revisions that
are not already in the review pairs. These can supply ordinary premises
without inventing a counterexample relation. Every additional revision
must be in the same project, have at least one eligible local evidence
span and use the supported formal fragment; constraints remain outside
this solver. Missing, stale or foreign identities return no report.
Unavailable context evidence or unsupported statements cause abstention.
The host explicitly selects the scope; there is no implicit discovery.
Context rules are read-only and cannot be replacement targets unless
selected through the original review pair interface instead.

For ordinary read-only inference without any declared counterexample,
call `assess_joint_logic(project_id, context_refs=[...])` (or pass an
empty list of pairs). At least one exact explicitly selected premise is
required. The same current-version, evidence, constraint and project
gates apply; no implicit search or write is performed. Standalone
assessment cannot accept proposed statements or produce a revision
preview digest. Authorized revision and joint review still require
nonempty counterexample pairs.

Completed standalone inference additionally returns `derivation_witnesses`,
a sorted list of literal and exact revision identity sets sufficient to
derive each literal, including nonconflicting conclusions. A witness is
deterministic but not necessarily minimal or the only possible proof.
`premise_evidence` lists each explicitly selected identity and its eligible
local evidence reference and digest pairs in the same verified snapshot.
This does not disclose evidence bodies or unselected identities, and is
not a proof of evidence entailment. An empty completed closure has an
empty witness list; an abstained assessment omits both additional fields.
Pair-based assessment and preview digest contracts remain unchanged.

A trusted local host can replay standalone inference against an independently
authored full-report oracle using `FormalReplayCase(case_id, context_refs,
expected_report)` and `evaluate_formal_replay(store, project_id, cases)` from
`memory_server.cognitive_replay`. Each case supplies an explicit tuple of
exact cognitive references and the expected full standalone report (or
`None` for an absent report). Author expected selected identities, literals,
conflicts, witness identities and evidence digests independently; do not
copy the solver output to manufacture a passing oracle. The evaluator compares
the entire report, repeats with reversed input order and distinguishes absent
reports, abstention and completed empty closure. Completed oracles must contain
one proof per derived literal, exactly matching signed conflicts and nonempty
eligible evidence for every selected identity. Witnesses cannot refer to
unselected identities; evidence pins must match their digests. These checks
validate structural consistency, not entailment. The first observation is
serialized before the second invocation, even when a provider reuses objects. It reports only case labels
and checks, not the observed or expected cognition or evidence. Unexpected
operational errors propagate. Use a quiescent authorized fixture and synthetic
case labels; this is local formal replay, not model reasoning, proof of
natural-language entailment or a grant of read/write/transfer permission.

Trusted local hosts may also pass `verify_local_reviews=True` to
`assess_joint_logic` or `evaluate_formal_replay`. The selected formal roots
and all declared cognitive dependencies are verified in the same read
snapshot as the assessment, using the existing strict recall guard.
A failed check raises an integrity error rather than producing a passing
replay or returning a formal report. Both replay invocations use the guard;
valid outputs and default behavior are unchanged. This does not certify
unreviewed premises or authorize a subsequent write or candidate selection.

The migration regression independently checks that history-only Passport
import cannot silently supply missing evidence, while explicit evidence
import into a separate database restores the expected formal derivation
and exact proof/evidence bindings without disclosing unselected assets.

When writing with a preview that used context, include the same
`context_refs` in `logic_preview` alongside `pairs` and `digest`.
Preview V3 binds the exact context identities and their eligible evidence
to the proposal; the write transaction repeats these checks, rejecting
a missing, stale or changed premise or evidence binding. Empty context
retains the existing V2 result and digest. Evidence eligibility is an
integrity gate, not proof that an ordinary premise is true. No new
remote interface or authority is granted.

### Compare explicit formal revision alternatives

An authorized local host may call
`store.compare_formal_revision_candidates(project_id, pairs, candidates,
context_refs=())` with one to eight distinct replacement mappings, each in
the existing `proposed_statements` format. All alternatives use one verified
read transaction and the same unchanged baseline; input candidate order is
retained. The result contains the baseline and a list of existing proposal
reports, including lost/gained consequences, conflict changes and preview
digests when available. Unsupported replacements remain unassessed rather
than being omitted. Missing or stale selected identities return null.
Each eligible digest is compatible with the existing explicitly approved
joint writer, which independently revalidates it before mutation.
Both candidate comparison and generation (including joint hypotheses)
accept `verify_local_reviews=True` for trusted local hosts. The same
strict formal dependency closure is checked before evaluating any
alternative. Invalid or unresolved reviewed evidence raises an integrity
error rather than returning candidate reports; valid and default outputs
are unchanged. This opt-in does not certify unreviewed premises, authorize
a writer, or transfer any additional evidence.
No candidate is automatically generated, ranked, selected or applied;
formal consistency is not evidence truth or semantic quality. No new MCP
endpoint, permissions, storage, or network operation is introduced.

### Generate bounded formal revision hypotheses

An authorized local host may call
`store.generate_formal_revision_candidates(project_id, pairs, context_refs=())`.
The generator considers only the explicit, current, evidence-eligible review
pairs in the same verified snapshot used for formal evaluation. If both
rules fire in the baseline and their conclusions are exact signed opposites
in a derived conflict, it proposes replacing the target's statement with
the challenger's complete rule (including every condition). Each candidate
changes only one target; targets also selected as challengers are excluded.
Identical replacements are deduplicated while retaining all selected
challenger references. General-rule targets are excluded from automatic
counterexample-adoption candidates: a single ground exception is not a
replacement for a general rule. The result contains the unchanged baseline and
candidates with their proposed mappings, source references and existing
counterfactual preview reports. The order is deterministic, not a ranking.
A missing or stale identity returns null; an unassessed or conflict-free
baseline yields no candidates; more than eight distinct hypotheses is
rejected rather than silently truncated.

An explicit `include_joint=True` additionally enumerates all compatible
combinations of the single-target hypotheses, with at most one replacement
per target. The existing `candidates` list is unchanged; `joint_candidates`
contains the multi-target mappings, `challenger_refs_by_target` provenance
and the same counterfactual preview reports. The combined count of single
and joint candidates must not exceed eight: overflow is rejected before
evaluating hypothetical closures, not silently ranked or truncated.
Omitting the flag preserves the original output shape. Joint proposals
may remove their own conditions or other useful consequences, so each
is independently evaluated against the original snapshot rather than
adding single-candidate scores. The original atomic writer can use a
joint preview digest only with explicit reviewed inputs for every changed
target and the same selected review scope.

This is a narrow counterexample-adoption hypothesis generator, not natural
language interpretation, evidence entailment, semantic adjudication or
proof that a replacement is correct. It may lose useful conclusions or
leave contradictions; the preview explicitly reports these effects.
Nothing is written or automatically selected. Any subsequent revision
requires the existing independent review, explicit authorization and
write-time revalidation. No new remote endpoint or privileges are granted.

### Atomic authorized joint revision

A trusted local host that has independently reviewed and explicitly approved
each replacement can submit `store.revise_joint_counterexamples(project_id,
reviews)`. Each of the one to sixteen entries has exactly the fields
`target`, `challenger`, `statement`, `rationale` and `reviewed_evidence`,
using the same exact identities and digest pairs as the individual reviewed
writer. Alternatively, replace the two fields `challenger` and
`reviewed_evidence` with `challenges`, a list of objects each containing
exactly those two fields. There may be at most sixteen target/challenger
pairs in the entire batch, with distinct challengers per target. Every pair
must independently pass the original reviewed writer's exact identity,
membership, evidence digest and historical pin checks. One approved
replacement binds all selected challengers and the union of their pinned
spans, with identical shared spans stored once. Multiple-challenge evidence
is sorted deterministically; the original single-challenge behavior is
unchanged. Shared evidence is not independent corroboration. The
preflight report is not itself an approval. The host supplies
the replacement statements and rationales and selects reviewed evidence.

Every target must be distinct, and no target may also serve as a challenger
in the same batch. One `BEGIN IMMEDIATE` transaction verifies the current
project history, all approved identities, evidence and immutable historical
pins before staging any writes. Any invalid decision or insertion failure
rolls back the entire batch. Returned revision identities follow input order.
The original single-revision API delegates to the same implementation and
keeps its single identity return value. Previous revisions and evidence
bindings remain intact; constraint revisions still require their separate
explicit path. This does not infer semantic validity, resolve disagreement
between multiple challengers automatically, rewrite dependent claims, or
grant additional authority. No remote endpoint is added.

### Local reviewed revision receipts

Every successful reviewed single or joint write now stores a versioned
receipt in the same SQLite transaction as all successor revisions. It
records the exact predecessor, successor, explicitly reviewed challenger
identities and supplied evidence digest pairs for every changed target.
When a formal preview was supplied, the receipt also records its selected
pairs, context references and full write-time revalidated formal report.
Statements and rationales remain in the exact successor history rather
than being duplicated in the receipt. Failure to persist any receipt row
rolls back every successor and receipt in the batch.

An authorized local host can call
`store.recall_revision_receipt(project_id, successor_ref)` with an exact
historical successor reference. It returns the receipt and its
project-bound SHA-256 digest, checking canonical serialization, exact
historical identities and the matching receipt rows for all successors in
the batch. Recall also checks the historical challenger-to-predecessor
links, exact reviewed evidence pins against the successor, and the formal
preview's selected identities and replacement statement digests. These
checks do not require evidence to remain registered locally, do not
replay the historical formal closure, and cannot authenticate a coordinated
rewrite of the entire history. Every successor in a joint batch resolves
to the same receipt, including after a later ordinary revision. The host must be authorized
to disclose the entire joint scope; this is not an asset-level permission
filter, proof of actual consent, or semantic adjudication. Hashes are
integrity checks, not signatures or authentication of the original reviewer.
A missing receipt returns null, including for legacy or ordinary writes.
Deletion of all receipt rows cannot be detected by this mechanism.

The local receipt table is created additively; no legacy receipt is
fabricated. Passport V1/V2 exports and imports are unchanged and do not
transport these receipts. A history-only import does not attest that a
reviewed transaction happened at its destination. No remote endpoint,
network transfer or new permissions are added.

Passport V3 is opt-in: pass `receipt_successors=[exact_successor_ref]`
to the local `passport()` helper, or repeat `--receipt-successor` on
the existing interactive export command. All targets, challengers and
formal preview premises must be in the explicitly selected asset histories;
the exporter never expands the selection. Selecting a successor includes
the entire joint receipt, including the original project ID and assessment.
Review all these fields before authorizing disclosure. Evidence quotations
remain separately opt-in via `evidence_ids` / `--evidence-id`.

Import validates the original project-bound digest and the receipt against
the selected exact histories. It atomically saves the imported receipt in
a separate project-scoped archive; repeated imports are idempotent.
`recall_imported_receipt(store, project_id, receipt_digest)` returns the
archived record with scope `imported_history_not_local_review`.
It never grants review authority or creates a local reviewed-write receipt.
The trusted local host may opt into `verify_current_evidence=True` on
`recall_imported_receipt()` to compare all approved commitments in the
archived joint receipt against the destination project’s current evidence.
The diagnostic uses the same full-identity and legacy digest checks as local
receipt inspection and reports only counts and status, with scope
`entire_imported_joint_receipt`. Missing or foreign evidence is unresolved;
location drift is detected only for full-identity commitments. Matching
commitments do not authenticate sources, replay semantic judgments, validate
the transitive premise network, or create a local receipt. Default archive
recall and export remain unchanged; no additional quotation is disclosed.
Imported receipts are not re-exported as local receipts. A subsequent
transfer requires an explicit, fresh selection of the archived digest:
`passport(..., imported_receipt_digests=[receipt_digest])` or repeat
`--imported-receipt-digest` on the existing interactive export command.
The exporter re-verifies the archived envelope against the newly selected
complete histories in the same transaction. It preserves the original
project ID, payload and digest, never changes a remote historical review
into a local one, and does not implicitly select associated evidence.
Local and archived selections may be combined; identical receipts are
deduplicated, and the final 128-receipt bound still applies. Missing,
foreign, incomplete or damaged selections fail closed. Every hop requires
fresh authorization. The original project ID is metadata, not authenticated
provenance. These checks do not
replay historical semantic judgments or protect against coordinated
rewrites of all data and hashes. No new remote endpoint is exposed.

### Post-revision impact review

After an approved single or joint revision, a trusted local host can call
`store.review_revision_impact(project_id, successor_refs)` with one to sixteen
distinct exact references to current revisions numbered two or higher.
Within one verified project snapshot, each immediate predecessor is traced
through reverse dependency edges, including historical intermediates.
Current dependent revisions are deduplicated across the selected roots in
`affected_current`, with the exact changed predecessor identities retained.
The root's own successor is excluded from its own dependent list, but may
appear in another root's list. Each graph includes structural review of
visible nodes and their unresolved outgoing references. Bounds apply per
root; a truncated graph always requires further review. Missing, stale or
first-version successors return no partial report.

For delayed or cumulative review, pass `baseline_refs=[...]` containing one
exact older revision per successor (matched by asset identity, not list
position). The review traces every revision from each baseline inclusive
up to but excluding its current successor. A current dependent of several
historical revisions is reported once, retaining each exact changed premise.
Invalid, missing, foreign, or non-older baselines never yield a partial
report. Across the entire request, at most sixteen historical roots may
be traced; a larger interval is rejected rather than silently shortened.
Graph bounds and truncation reporting continue to apply per historical
root. Omitting baselines preserves immediate-predecessor behavior.

These are review candidates, not automatic invalidations: a declared link
may be a premise, counterexample or historical provenance. Only identities,
counts and structural statuses are returned. This operation cannot modify
cognition, authenticate semantic entailment or grant authority to revise
affected assets. No remote endpoint is introduced.

## Local cognitive context compilation

`compile_cognitive_context(project_name, task, max_bytes=16384,
candidate_limit=100, output_format="json")` uses the existing verified
cognitive recall path. It returns deterministic serialized UTF-8 data,
its byte length and SHA-256 digest, and a count of optional candidates
omitted because of the budget. `output_format="chat_messages"` returns
a serialized one-message array with the retrieved data in a user-role
message; no privileged system or developer messages are generated.

The application charter, every current constraint and the relevant
conflict notices must fit or the call fails without a partial context.
Optional candidates are tried in existing recall rank order; each claim
and its relevant conflict notices are admitted together or skipped.
Statements, rationales and revision identities are never truncated.
The budget counts the exact serialized context bytes (including JSON
escaping for the chat format), not the MCP response wrapper, provider
framing, or model tokens. The candidate limit is independent of the
budget; the omission count does not include candidates beyond that limit.

Evidence details are minimized to references, statuses and span/source
digests and span identity; raw evidence quotations, source URIs and
locators are not included in those details. Asset statements, rationales
and references remain potentially private. This is not a redaction or
anonymization guarantee. The task is used for selection, not copied into
the compiled context. The host must keep retrieved text at its actual
trust level, enforce project access and obtain consent before sending any
private data to an external model. No network calls or automatic transfer
are performed. This tool assumes the existing trusted local MCP boundary;
it is not multi-user authentication or a token-budget guarantee.

## Local structural cognitive replay

The trusted local host can call `cognitive_replay.evaluate_replay(store,
project_id, cases)` with explicit `ReplayCase` fixtures. The caller must
already have permission to read the project. Each fixture supplies its own
expected constraint and relevant asset identities (asset ID, revision,
digest), and conflict tuples (status, reference, challenger identity,
target identity or None, current target identity or None). Expectations
must come from an independent oracle, not from the compiler output.

The evaluator exercises the real compiler, checks exact constraint and
context membership, conflict preservation, asset digests, charter,
serialization, byte budget and repeatability, and reports precision and
recall on versioned identities. Budget and integrity refusals count as
successful only when explicitly expected. Unexpected operational errors
propagate. Run on a quiescent fixture. Use non-sensitive case labels: the
report contains those labels, counts and booleans, not retrieved texts or
asset identities.

Replay also checks the evidence projection for each included asset: one
ordered detail per original reference, no extra source fields, and valid
local span identities and digest shapes. For an independent evidence oracle,
set `ReplayCase.evidence` to an ordered tuple of `(asset identity, reference,
status, span ID or None, span digest or None, source digest or None)` entries,
following constraints then optional context and their original reference order.
Use `None` to omit exact evidence comparison; projection checks still run.
A local span match is not source authentication or semantic support. Reports
contain no evidence identifiers or quotations.

Synthetic tests exercise migration between separate SQLite databases,
both compilation formats, stale revisions, missing conflicts, omitted
assets, foreign project exclusion and refusal behavior. This is structural
regression evaluation, not an assessment of any external model's reasoning,
instruction following or behavior. There is no network client, model
execution, automatic export or new MCP permission.

## Local HTTP owner boundary

Direct streamable HTTP binds only to numeric loopback addresses or
`localhost` (normalized to IPv4 loopback). Public and LAN binds are
rejected at startup. Existing stdio and trusted local HTTP clients retain
their behavior. Loopback alone does not protect against other local
processes or users: on a shared machine use a private OS account and set
`MEMERY_HTTP_TOKEN` through a trusted local secret mechanism before starting
the server. Use a cryptographically random token of at least 32 URL-safe
ASCII characters (letters, digits, underscore or hyphen); never commit it
or place it in a URL or command-line argument.

When configured, every HTTP request, including health and every MCP
session request, must supply `Authorization: Bearer <token>`. Missing,
malformed, duplicate or wrong credentials are rejected before SDK
dispatch. Invalid explicit configuration refuses startup. The server
does not generate credentials or grant any model the ability to set one.
Every authenticated HTTP response (including streaming, health, and SDK
errors) adds `Cache-Control: no-store` without removing existing response
cache/stream directives. This protects both owner and project-scoped
responses against compliant HTTP caches. It cannot prevent a client or
misconfigured gateway from retaining data; the trusted gateway must also
avoid logging or caching private bodies. Token-protected owner and scoped
HTTP startup disables Uvicorn access logs so rejected requests containing
sensitive paths or query strings are not copied into those logs. The protected
listeners also disable WebSocket upgrades, which are not part of streamable
HTTP and can otherwise log rejected upgrade URLs separately from access logs.
This does not redact SDK, application, proxy or external logs; never put credentials
or private content in URLs. Unconfigured local HTTP and stdio remain unchanged.
Restart with a replacement token to revoke the previous token for new
requests (restart also terminates existing streams).

This is a single-owner service with full access to the selected local
database, not tenant authentication or project ACLs. Never share the
owner token with an untrusted caller. For remote use, a separately
configured trusted TLS gateway must protect the local backend and its
credential; no automatic gateway, remote grants or remote transfer is
provided. Use separate databases and OS permissions for distinct owners.
The unconfigured loopback mode is only for a trusted local host.

## Optional project-scoped HTTP cognitive reader

For a delegated reader, a trusted host can set `MEMERY_HTTP_PROJECT_ID`
to the exact existing local project ID and `MEMERY_HTTP_TOKEN` to a
separate random reader credential before starting streamable HTTP.
Use a dedicated process/configuration; never reuse the owner credential.
A configured project scope with no valid token, an unknown or empty ID,
or a non-HTTP transport fails closed rather than opening the owner app.

This mode builds a separate MCP registry containing only
`recall_cognitive_assets`, `compile_cognitive_context` and
`get_cognitive_charter`. The two project-specific tools require the
authorized project name, but their database queries use the project ID
fixed at startup. A foreign or unknown requested project is denied
without looking it up. Deletion or renaming of the authorized project
invalidates access. The scoped tools recheck the original ID and name
after reading, before returning results, and discard results when the
grant no longer matches. This is not an atomic revocation guarantee:
a change after that final check can still race response delivery. A failed
grant lookup denies access; scoped read failures return fixed error messages
rather than internal exception text. Invalid requests, context budget failures,
integrity failures and other read failures remain distinct. Stop the service
to revoke access, including existing sessions. Global tools, raw memory-ID
lookups, graph queries,
Passport inspection and all mutation tools are absent from this registry.
The bearer boundary applies to all session requests in either MCP mode.
The health endpoint exposes only basic service status in scoped mode.

The grant allows reading the selected project's cognitive data, including
registered evidence quotations when using recall. The host must decide
whether all such data can be shared with that reader. This is not
asset-level redaction, write authorization, multi-tenant identity, or
consent to onward external-model transfer. One running service has one
scope and one credential; use separate OS accounts/databases for
independent trust domains. Existing owner and stdio modes remain
unchanged when the scope variable is absent. Revoke the reader by stopping
the service or restarting with a new token. No remote grant provisioning
is provided.

## Local Passport transfer

Use a trusted local interactive terminal, with an existing database and
an explicitly selected project ID. These operations are intentionally
not exposed as MCP tools.

```sh
python -m memory_server.passport_cli --db /path/to/local.db export --project-id SOURCE_ID --asset-id method-a --file /private/transfer.json
python -m memory_server.passport_cli --db /path/to/local.db import --project-id TARGET_ID --file /private/transfer.json
```

Repeat `--asset-id` to select additional assets. Review every historical
revision in the preview, the operation, database, project and destination
file. Type the displayed action and exact digest to approve; anything
else cancels. No permanent authorization or automatic transfer is created.
The approved in-memory snapshot is used even if the source file changes.
Imports are transactional, including first-use cognitive table creation;
a rejected import leaves the previous database schema and records intact.
Existing export files are never overwritten. Export stages and syncs the
approved bytes in a private sibling directory before publishing the complete
file without replacement. POSIX requires hard-link support; Windows uses
non-replacing rename. Unsupported filesystems fail closed. A sudden process
or machine crash may leave private staging files; inspect and remove them
locally. This is not a guarantee of directory-entry durability after power loss.
Exports use owner-only permissions on POSIX; use an appropriately private
directory and ACL on all platforms. The transfer file is not encrypted.
Do not export to a repository, shared or synchronized directory, and do
not use a recorded/shared terminal for private data.

This boundary assumes the local OS user and terminal are trusted; it is
not multi-user authentication, a signature, an entitlement for MCP
clients, or protection against another process with the same OS rights.
After approval, local copies cannot be remotely revoked. Cancel before
approval to deny the operation. A digest is not proof of source identity
or evidence truth. No network transfer is performed by this command.


### Explicit structured evidence locations (Passport v4)

A local host may additionally set `include_locations=True` on `passport()`,
or use `--include-locations` on the interactive export CLI, with explicit
evidence IDs. Only selected spans receive a location object containing page,
paragraph, section title, line and character positions. The full object is
included in the approved bundle digest. Coordinates must be null or
nonnegative signed-64-bit integers (not booleans); ranges must be ordered.
Section titles must be text and may themselves be private. Review them before
approving disclosure. Arbitrary metadata, source trust and unselected spans
are not exported. Locations are declared provenance, not authenticated
positions in an independently retrieved document.

V4 retains the v3 receipt envelope; receipts still require separate explicit
selection. V1–V3 exports and imports are unchanged unless the flag is set.
Import preserves locations in the existing evidence table in the same
transaction as cognitive history and receipts. An existing span must match
all selected fields; even a prior v2/v3 import without matching coordinates
causes a conflict rather than overwriting local provenance. Re-export requires
fresh approval; no trust or permissions are inherited.
When a V4 envelope explicitly includes both a historical review receipt and
one of its approved spans, validation also compares their shared commitments,
including the exact provenance identity for identity-bound receipts. A
recomputed envelope digest cannot make conflicting coordinates consistent.
Export and import reject that contradictory envelope; omitted evidence remains
allowed and legacy receipts cannot authenticate locations. If a destination already holds an archived receipt, a later V4 import of
explicitly selected evidence also checks that receipt's commitments before
committing the transaction. This check is confined to the destination project,
and a contradictory import rolls back. New V4 imports also record a local
digest-only commitment to each explicitly disclosed full evidence identity,
in the same transaction as the evidence. A later receipt import checks
these commitments against the current evidence and the receipt; it rejects
contradictions without granting local review authority. Existing evidence
without a recorded V4 commitment (including older envelopes and V4 imports
before this change) remains subject to the explicit current-evidence
diagnostic; full disclosure is never inferred. A matching explicit V4
reimport can establish the commitment. Commitments follow project/span
deletion through foreign keys and do not store another copy of evidence
text or locations. Subsequent local evidence drift remains diagnostic
outside the import transaction. None of these
checks conveys local review authorization.

### Optional referenced evidence (Passport v2)

The default export remains v1 (asset histories and reference strings only).
To include a quotation, add `--evidence-id SPAN_ID` to the export command;
repeat for each explicitly selected span. Every selected span must be
referenced by a selected asset revision, belong to the source project and
pass the stored quote digest check. The preview and approval cover the
quotation, locator, source URI, version and digests as well as all revisions.
Inspect URI and locator values for sensitive data before approving.

V2 import retains asset revision digests and exact span/source IDs, in the
same transaction as the asset histories. It never overwrites existing rows.
Use a separate destination database: any ID collision with a different
project or different stored contents aborts the entire import. Existing v1
bundles remain supported. Other references may remain unresolved.

Only explicitly selected quotation records and minimal source descriptors
are included, not arbitrary source metadata, full documents, memory stamps
or conflict review decisions. Newly imported sources start with zero source
trust; transport does not establish source authenticity, claim entailment
or permission for onward transfer.

## Local engineering responsibility ledger

Trusted local hosts can use `ResponsibilityLedger(CognitiveStore(db))` from
`memory_server.responsibility`. `restore(project_id)` returns the latest
unresolved responsibility, or None before the first commit. `commit()`
requires an explicit expected_digest (None for the first commit), task_id,
goal, next_action, blockers, source_revision (full Git hash) and sorted exact
cognitive_refs. It snapshots every current constraint identity in the same
transaction. Changing task_id requires a nonempty supersession_reason;
previous commitments remain in the local append-only history. Restore flags
stale cognitive refs and changed constraint sets without replacing their
original identities. Digests and the local head detect inconsistency, not
malicious rewriting of the entire database or external source authenticity.

The existing task snapshots remain descriptive and unchanged. This API is
local-only: it is not exposed by MCP, Passport or HTTP, does not grant action
permissions and does not verify source revisions against Git. The trusted
host must authorize access, independently verify source provenance and
review stale bindings. Trusted local hosts may explicitly call
`compile_context(store, project_id, task, include_responsibility=True)`
to compile context schema 7 in the same verified SQLite snapshot as the ledger.
It requires an active commitment, rejects stale cognitive references or changed
constraints until an explicit responsibility review/commit, and includes every
bound current asset, all current constraints, and relevant conflict notices
before byte budgeting. Bound assets do not consume the optional candidate limit.
An insufficient budget fails rather than omitting required material. Existing
context schemas remain unchanged by default. Detached historical snapshots cannot
be mixed into this responsibility context: they use a separate transaction.
The compiler does not expose this option through MCP/HTTP or transfer it to a
model. The action preflight below is a separate local opt-in; the trusted host loop
and network synchronization remain separate milestones. No completion or actual execution is inferred from a
commitment. Never export private ledger data without separate explicit consent.


### Local host action preflight

A trusted local host can use the fixed, mandatory-cognition-only context
profile and exact action proposal in `memory_server.action_governor`:

```python
context = compile_action_context(store, project_id)
candidate = prepare_action(project_id, context, operation="inspect",
                           resource="fixture", arguments={"limit": 1})
# The trusted host independently inspects the context and actual proposal,
# then retains its approved digest and supplies its own exact authority.
checked = preflight_action(
    store, candidate["proposal"], reviewed_digest=approved_digest,
    authorized_project_id=host_project_id,
    authorized_scope=("inspect", "fixture"),
    current_source_revision=host_verified_git_revision,
)
```

Import these three functions from `memory_server.action_governor`. The
host-owned values above are not model outputs. The profile includes all
current constraints, mandatory exact cognitive bindings, dependency review
and local review receipt checks; it does not discover all relevant cognition.
The proposal binds the exact project, task, responsibility, source revision,
context bytes and operation/resource/arguments. Preflight recompiles in a
fresh verified snapshot and rejects changed bindings, current declared
challenges, truncated/stale/unresolved dependencies and evidence integrity
alerts. Ordinary unresolved external evidence and historical challenges
still require independent host review; semantic validity is not assessed.
The host must independently authorize the actual resolved resource, including
any argument-dependent access, and confirm the current source revision.
A digest is neither consent nor an authenticated identity.

Preflight alone is still point-in-time verification. For durable local
admission, use `claim_action` from the same module with the same independently
reviewed proposal and host authorization arguments, plus a host-established
`owner_id`. It reuses preflight inside a single SQLite BEGIN IMMEDIATE
transaction, consumes the exact proposal digest once, and allows only one
unresolved claim per project. The returned epoch is a local sequence, not an
identity credential. The host must independently authorize every call.

`read_action_claim(store, authorized_project_id=host_project_id)` recovers the
unresolved metadata after a restart; optionally supply the reviewed digest to
inspect a historical claim. Only project-local metadata is stored: proposal
digest, owner ID, epoch and optional report digest and disposition. No action
arguments, context contents or report contents are stored by this ledger.

`reconcile_action_claim` requires the exact project, proposal digest, owner,
epoch and independently reviewed report digest. Accepted dispositions are
`host_reported_effect` and `host_reported_no_effect`. These are host
declarations, not authenticated evidence of a successful effect or acceptance
of an engineering outcome. Unknown outcomes remain unresolved, blocking new
claims. Never infer no effect from a timeout or crash. There is no automatic
retry, expiry or takeover; even a reconciled proposal remains consumed.

This is atomic local admission, not atomic external execution. The host must
coordinate state changes after commit, prevent an old owner from dispatching
after reconciliation, and use downstream idempotency/fencing where supported.
The ledger does not enforce fencing on external tools, prove Git provenance,
or protect against database deletion, rollback or a privileged database
writer. Do not treat a claim as a durable permission grant. No new MCP/HTTP
endpoint, external tool, model client, permission or data disclosure is
provided.

### Bounded local responsibility observation

A trusted local host can exercise the existing governor without granting a
model or arbitrary callback access to tools. Prepare an exact action with
`operation="inspect", resource="responsibility", arguments={}` and independently
review its proposal digest and authority as above. Call
`execute_local_inspection` from `memory_server.action_governor` with the same
host-owned arguments as `claim_action` and the exact scope
`("inspect", "responsibility")`.

The implementation reuses transactional claim admission, reads the verified
persisted responsibility head, stores a canonical observation receipt, and
resolves the claim with `host_reported_no_effect` (no external effect) in
one SQLite write transaction. Failure rolls back all three changes. No
arbitrary action, model inference, network request or filesystem operation
is permitted. The receipt contains only project, owner, epoch, proposal,
context, source and responsibility identities and the observed sequence.

Use `read_local_inspection(store, authorized_project_id=host_project_id,
reviewed_digest=approved_digest)` to recover a historical receipt and verify
its canonical payload and linkage to the claim's report digest. An absent
receipt is not proof of execution or non-execution. A receipt remains
historical after cognition or responsibility changes; it is not permission
to execute again, independent Git evidence or acceptance of an engineering
outcome. It cannot protect against privileged database rewriting or deletion.
No MCP/HTTP/Passport exposure or new permission is introduced.


### Evidence-gated local engineering acceptance

The trusted-host API in `memory_server.acceptance` stores a prefix of four
distinct engineering acceptance stages for the exact current action context,
responsibility and source revision:

| Stage | Required evidence kind |
| --- | --- |
| code_complete | source_review |
| production_integrated | production_call_trace |
| runtime_observed | target_runtime_observation |
| outcome_verified | independent_outcome_review |

Use `prepare_acceptance_receipt(project_id, context, stage=..., evidence_kind=...,
artifact_digest=..., producer_id=..., reviewer_id=..., previous_digest=...)`
with the existing `compile_action_context` output. The previous digest is
None only for the first stage; subsequent stages require the preceding receipt.
Preparation does not grant acceptance. The trusted host must independently
obtain and check the actual artifact, its relevance to the claimed stage and
source revision, and the reviewer's identity and authority; a separate reviewer
must actually perform the review. Then the host can call
`record_acceptance(store, receipt, authorized_project_id=...,
authorized_reviewer_id=..., reviewed_digest=..., verified_artifact_digest=...,
current_source_revision=...)` using its own reviewed values, never values
automatically copied from untrusted model output.

The append transaction reuses the existing mandatory action context and
structural review, rejects changed bindings, skipped or repeated stages,
reused artifact digests and an invalid predecessor, and stores only the receipt
metadata and digests, not the actual artifact. `read_acceptance` requires
the independently verified current source revision and projects only the
current exact context's prefix. Relevant changes require renewed review;
historical prefixes remain available by exact context digest through
`read_acceptance_history` with explicit project authority and no freshness claim.

The result is labeled `host_attested`: the library enforces ordering, binding,
local integrity and separation of declared reviewer/producer IDs, but does not
authenticate identities, verify Git or external artifacts, guarantee reviewer
independence, or prove semantic correctness. A local inspection, a claim
disposition, a test pass or a hash alone cannot automatically promote any
stage. The host integration for independent artifact verification and actual
target execution is still required. No new MCP/HTTP/Passport exposure, automatic
tool dispatch or external data transfer is introduced.


### Minimal model-neutral local host turn

The reference participant in `memory_server.local_host` restores the mandatory
action context, exact responsibility, current acceptance prefix and local action
claims in one database transaction. It never automatically contacts a model.

1. Call `prepare_local_turn(store, authorized_project_id=...,
   current_source_revision=...)` with host-owned authority and verified source
   identity. A ready result contains the exact wire and its SHA-256 digest.
   Unresolved claims and already consumed identical inspections block dispatch
   without returning any wire. A consumed claim is not a success receipt.
   For callers without explicit scoped grants, an already consumed disclosure
   for the same project and exact wire also blocks preparation (`disclosure_already_consumed`).
2. Independently inspect the entire wire and confirm the chosen adapter's
   destination, data handling, disclosure authorization and source identity.
   Only then call `propose_local_turn` with the same host-owned project/source,
   the independently approved wire digest and a trusted callable adapter.
   The host atomically consumes the applicable disclosure before calling the
   adapter; concurrent or restarted hosts cannot consume the same approval twice.
   The one-message wire is compatible with the existing opt-in local chat
   adapter; its own approval and single-use transport policy remain required.
   The synthetic integration tests use a deterministic callable instead.
3. The model can return exactly `inspect` or `stop`. Before and after the
   single adapter call, the host turn is recompiled and compared with the
   approved wire. Unsupported outputs and stale turns are rejected.
   An inspection decision returns the existing governor's proposal, not an
   executed action. Independently review its exact digest and scope before
   using `execute_local_inspection`. Recover an observation via
   `read_local_inspection`; do not infer success from a consumed claim.
   A stop decision does not accept or close a responsibility.

No database transaction is held across inference. Concurrent changes during
transmission cannot undo disclosure; the caller must coordinate the adapter
and source identity. Consumption records only the project ID and digest, not
prompt contents or model output. It is not proof of transmission or receipt.
Stop, adapter errors and a crash after consumption do not restore permission.
There is deliberately no retry/reset API. Legacy callers keep the one-use
project/wire rule; a changed wire requires fresh independent review.

For separately approved repeated inference (including two different models),
the trusted host may opt into a scoped disclosure. Generate a fresh opaque
64-hex `authorization_id` (for example, `secrets.token_hex(32)`) for each
independent approval and compute a `destination_digest` (SHA-256 of a
host-reviewed canonical destination and model/configuration descriptor;
never include credentials). Pass both to `prepare_local_turn`. Independently
review the exact wire, destination, identifier and returned
`disclosure_digest`, then pass the same values and the separately approved
`approved_disclosure_digest` to `propose_local_turn` alongside the existing
approved wire digest and trusted adapter. The grant binds the project,
source revision, wire, authorization identity and destination digest.
It is consumed once per project and identity, even if a different wire or
destination is later presented. The same transaction preserves the legacy
project/wire marker. Existing consumed markers are never reset, and an
explicit new grant does not bypass unresolved action claims or consumed
inspection protection. Each call still requires its own transport approval.
No prompt, response or destination descriptor is stored in the grant table.

These identifiers are host attestations, not authenticated endpoint identities,
signed credentials or permission for external transmission. Do not derive
consent from a model response or from merely computing a new digest. This is
a local database
contract, not a cryptographic authorization credential, and does not protect
against deletion or rollback of the trusted database. The host must still
verify the adapter destination and enforce its transport policy. This reference
does not provide external execution fencing, independent evidence verification, actual Git
verification or a production service endpoint. The inspection itself is
read-only and the existing governor revalidates the exact responsibility at
execution; later acceptance changes do not confer new execution authority.
Acceptance remains host-attested and cannot be advanced by a model response.
No provider, credential, remote access or new permission is added.


### Durable authorization for behavioral replay

The trusted local host can use the same durable disclosure ledger for
`run_pinned_behavior` and `run_pinned_holdout`. This is a batch approval,
not a new model adapter, transport, action authorization or acceptance receipt.
After independently reviewing all exact requests, their project provenance,
the oracle, model destination and session policy, compute the digest for a
fresh host-generated opaque authorization ID:

```python
from memory_server.cognitive_replay import prepare_replay_disclosure

authority = dict(
    authorized_project_id=project_id,
    current_source_revision=source_sha,
    authorization_id=fresh_host_grant_id,   # 64 lowercase hex digits
    destination_digest=reviewed_destination_digest,
)
candidate = prepare_replay_disclosure(plan_pin, **authority)
# Independently inspect and approve candidate in the trusted host.
disclosure = dict(authority, approved_disclosure_digest=approved_digest)
report = run_pinned_behavior(
    **experiment, execute=trusted_adapter, store=store, disclosure=disclosure)
```

For a holdout, compute the candidate using the approved split pin and
`holdout=True`, then pass the same `store` and `disclosure` to
`run_pinned_holdout`. Only holdout requests are dispatched. Both runners
first perform their complete existing preflight; the batch grant binds the
pinned plan or partition (including exact request digests and execution order),
project, source, destination and grant identity. The whole grant is consumed
atomically before the first adapter call. An interrupted or failed batch is
not automatically retried; any further disclosure needs fresh independent
approval. Do not treat a consumed batch as proof that every call ran.
The existing ledger stores only project and digests, not the plan, oracle,
messages, or responses; the legacy digest marker records a domain-separated
batch commitment for replay rather than individual request digests.
Grant IDs cannot be reused across scoped local-host and replay requests in
the same project. Reports disclose only a local consumption status.

This opt-in does not alter legacy host adapters, which remain stateless and
must manage their own disclosure approval and replay protection. Hosts must
choose the durable path explicitly; supplying only part of its authority
fails closed. The project/source and destination are host attestations:
the ledger checks project existence and exact grant binding, not the
provenance of arbitrary caller-supplied wires, live source freshness,
endpoint identity, transport receipt or external model behavior. Never
derive authorization from a model or expose private pins or credentials.
