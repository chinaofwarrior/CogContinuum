# Evidence-governed cognitive continuity — normative development specification

Status: ACTIVE DESIGN DECISION; implementation and operational acceptance are not claimed.
Authority: this specification refines AGENTS.md; existing privacy, authorization, subject isolation and federation boundaries remain mandatory.

## 1. Objective and failure model
CogContinuum is a federated cognitive intelligence network, not an agent or a memory retrieval product. Models are replaceable inference participants. Durable cognition must constrain engineering decisions across tasks, restarts, context compression and model handoffs. Retrieval alone is insufficient: a remembered decision can still be ignored.

GridRule is the motivating engineering case: a decision to replace expensive enumeration was followed by repeated repairs to the obsolete enumeration's recovery and scheduling. New solver presence was mistaken for old solver retirement. Local correctness did not establish global progress. Treat this as a regression fixture, not proof of profitability or a claim that any particular solver is equivalent.

## 2. Authoritative state
Extend existing cognition graph, immutable revisions, responsibility ledger, evidence/Steelprint, Passport, compiler and action governance in place. Do not introduce a second authoritative database or parallel agent framework.
Represent objectives, scoped invariants, active decisions, prohibitions, evidence, causal edges, unresolved contradictions, obligations and observed engineering state. Every record has stable ID, subject/project scope, revision, provenance, status and authority. Distinguish observation, claim, hypothesis, normative decision and verified outcome. Model output is a proposal, never trusted evidence by default.
Decision records include rationale, evidence references, affected obligations, supersession links, executable checks where possible and explicit acceptance conditions. Preserve immutable history; current projections may be rebuilt from it.

## 3. Cognitive transactions
All authoritative engineering decisions, implementation instructions, governed tool actions and acceptance updates must bind to a current cognitive revision and scoped authorization. Ordinary conversation and read-only research need not become transactions.
Proposed transaction fields: transaction_id, subject_id, project_id, base_revision, task_id, action_digest, referenced_decisions, expected_effects, evidence_refs, acceptance_conditions, authorization_scope.
Validate exact revision, active responsibility, relevant constraints, prohibited actions, evidence provenance and authorization before committing. Use existing transactional storage and compare-and-swap; reject stale revisions. A transaction cannot authorize itself. Revalidate before external effects; durable action IDs and reconciliation handle retries. No claim of exactly-once arbitrary external effects.
Deterministic checks enforce machine-verifiable constraints. Semantic conflicts are tri-state (pass/conflict/unknown); unknown consequential actions require authorized review, not automatic approval or invented certainty. A model cannot override a prohibition by paraphrasing it.

## 4. Revision and self-correction
A decision remains active until explicitly superseded by authorized revision with contradictory evidence, rationale, affected obligations and regression requirements. Preserve disagreements; do not enforce universal beliefs across subjects. New instructions cannot silently erase active constraints or unfinished obligations. A scoped migration exception must specify allowed paths, reason, expiration and exit evidence; it does not mark retirement complete.
Record typed causal links: motivates, implements, contradicts, supersedes, produces, invalidates, verifies. Trace objective -> decision -> AI instruction -> implementation -> source revision -> execution -> outcome -> correction. Audit prior AI instructions as potential causes, not only downstream code. A correction must invalidate affected acceptance claims and reopen relevant obligations.

## 5. Context and host integration
Compile mandatory active constraints, relevant decisions, prohibitions, unresolved obligations and exact revision into the existing bounded context. If required material cannot fit, fail explicitly or narrow the task; never silently truncate it. Bind context digest to governed action. Retrieve supporting evidence by relevance, not authority by similarity. Integrate at actual host tool dispatch and acceptance boundaries; advisory prompts alone do not enforce consistency. External clients bypassing the host are outside enforcement coverage.

## 6. Evidence-gated acceptance
Track separately: code implemented, production connected, operationally verified, objective verified. Each stage requires scoped evidence tied to source revision, environment, input identity and verifier. Tests and hashes do not establish truth or live outcomes. Relevant changes invalidate affected receipts; unrelated changes need not erase valid evidence.
For algorithm replacement require old production call-path retirement, preserved necessary economic capability on identical inputs, measured resource consumption, actual production integration and operational evidence. A new function or successful compile is insufficient. Legacy reference code may remain in tests; any temporary production exception must be explicit.
GridRule fixture: one 0–240 minute economic research domain, profit thickness and fee-net efficiency, no obsolete mandatory member/donor enumeration, no fake completion, no budget inflation, measured target <=10^7 work units per defined cut and 2GB deployment target. Define work units and RSS measurement before comparing. No live orders in CogContinuum tests; profitability remains unverified.

## 7. Implementation sequence and exit tests
T01 inventory existing APIs, storage, callers and tests; map each requirement to existing implementation or gap. No new subsystem before mapping.
T02 extend revision/decision/obligation schema and migrations; test restart, idempotence, scope isolation and stale CAS.
T03 integrate mandatory context projection and transaction validation into actual host governor; test conflicting instructions, context pressure, stale authorization and unknown semantics.
T04 add causal instruction/commit/evidence links and explicit supersession/invalidation; test repeated error detection and correction of an earlier AI instruction.
T05 integrate evidence-gated acceptance and retirement checks; test that a new solver with an old mandatory path cannot pass production integration, and that compile success cannot imply runtime or objective success.
T06 run deterministic GridRule-inspired fixture across restart, task switch and model handoff; compare against retrieval-only baseline. Use sanitized synthetic data first, no credentials or live trading.
T07 run authorized real-model trials with independent frozen evaluation, report cost, latency, violations, false blocks, unknowns, repeated work and objective completion. Do not claim superiority from synthetic tests.
T08 extend optional federation only after local vertical slice passes: signed immutable events, causal parents, scoped disclosure, conflict preservation, revocation, fenced authoritative commitments, partition/restart tests and two independent nodes. Independent subjects may disagree; no global mandatory belief or unrestricted tool authority.

## 8. Metrics and delivery
Measure historical decision violations, prohibited-path recurrence, unsupported supersession, false acceptance, false rejection, unresolved conflicts, repeated work, causal trace coverage, task completion, latency and cost. Report denominators, fixture identities and limitations. Targets are zero unauthorized violations and false completion, not a guarantee of perfect semantic reasoning.
Every implementation report must cite exact source revision, changed production callers, removed obsolete paths, tests actually run, observed results, blockers and next unfinished obligation. Do not declare implementation complete from this document.
