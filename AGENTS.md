# CogContinuum engineering charter

Mission: evolve the existing local-first cognition infrastructure into a distributed cognitive intelligence network. Agents are participants, not the network itself. The model is a replaceable inference engine, not the authoritative store of goals, commitments or evidence.

## Development rules
- Read current main, README, actual implementation and tests before changing behavior. Preserve working recall, revision, evidence, Passport, privacy and replay contracts.
- Trace existing callers before adding modules. Extend the authoritative implementation in place; remove obsolete paths only after proving callers are migrated. No parallel compatibility algorithms merely to avoid integration.
- Maintain one durable active engineering responsibility; record blockers, next action, exact source revision and evidence. New work must not silently supersede unfinished work.
- Distinguish declared claims, verified structural facts, semantic hypotheses and observed outcomes. Never promote model-generated assertions to trusted evidence automatically.
- Keep project isolation, explicit disclosure consent and local owner boundaries. No automatic external transfer, shell execution or trading authorization from recalled text.
- Report code implementation, production integration, actual execution and outcome validation separately. Tests and structural replay are not proof of model behavior.

## Delivery order
1. Audit existing task persistence and context compilation. Implement or extend a transactional responsibility ledger with optimistic concurrency, explicit supersession and restart recovery. Bind commitments to exact cognitive revisions and source revision.
2. Integrate task restoration into the existing context compiler and trusted host execution entry point. Required constraints and unresolved responsibilities must not silently disappear under budget pressure.
3. Add an execution governor: action proposals bind to task, context digest, current constraints and scoped host authorization. Reject stale or conflicting state; unknown semantic validity requires review, not invented certainty.
4. Bind source changes and runtime observations to evidence receipts. Enforce monotonic acceptance stages with independently verified evidence and explicit invalidation on relevant revision changes. Do not equate hashes with truth.
5. Build a minimal single-agent host loop using the existing compiler, ledger and governor, with a replaceable model adapter. Start with deterministic fake adapter and local sandbox. No implicit network disclosure or unrestricted tools.
6. Evaluate restart, context compression, conflicting instructions, stale evidence, task switching and repeated errors. Use independent fixtures and then explicitly authorized real-model trials. Compare against a baseline without continuity infrastructure.
7. Pilot on a bounded engineering task before expanding to GridRule production. No live trading actions or claims of profitability from this pilot.

At each step inspect current code for existing equivalents, implement the smallest complete vertical slice, add regression tests, check actual integration and report commit and remaining blockers. Do not claim a step complete on documentation alone.


## Distributed cognitive intelligence network and universal AI access
The network must be model-neutral and federated, with local-first operation preserved. Support MCP clients, a versioned authenticated HTTP API and provider adapters for hosted and local models; no provider-specific semantics in the cognitive kernel. Clients lacking tools require an explicit host bridge. Do not claim universal compatibility without interoperability tests.

- Each cognitive subject has a stable identity, project-scoped authority, explicit membership and revocable credentials. Separate identities and tenants; never pool private memories by default.
- Reuse existing exact revision identities, Passport and evidence commitments. Replicate immutable events idempotently with causal parents, origin identity, signatures and schema validation. Signatures establish origin, not truth. Preserve conflicting revisions for review; never use last-write-wins for authoritative cognition.
- Start with one authoritative writer per subject and read replicas. Use transactional compare-and-swap and fencing epochs for execution ownership; fail closed on stale authority or partition. Do not implement ad hoc consensus; use a proven consensus-backed coordinator if automatic failover is required.
- Parallel inference and read-only research are allowed. A single current task owner commits authoritative changes and external effects. Use durable action IDs, outbox and reconciliation; do not promise exactly-once effects on arbitrary external tools.
- Keep private content local unless explicit scoped disclosure authorizes transfer. Enforce TLS, authentication, authorization, audit, quotas and revocation before remote exposure. Preserve existing local MCP boundaries.
- Delivery sequence: first complete local vertical slice in steps 1–5 above; then versioned remote protocol and two-node replication, partition/restart/conflict tests, fenced execution handoff, and real cross-provider interoperability. Do not introduce distributed complexity into the existing store until the local contracts are proven.
- Acceptance: two independent nodes converge on authorized immutable history; stale writers cannot commit; network partitions cannot create two authoritative owners; replay and duplicate delivery do not duplicate commitments; unauthorized peers cannot read or write; model handoff restores the same active goal, exact constraints and unfinished responsibility. Validate actual execution separately from structural replay.


## Network-level intelligence (authoritative architectural clarification)
CogContinuum is not a single agent or a distributed deployment of one agent. It is a federated network of cognitive, memory, inference, evidence and execution nodes. The local single-agent loop is only a reference participant and integration milestone, not the product boundary.
- Support multiple independent cognitive subjects, concurrent research, typed cognitive edges, provenance-preserving knowledge exchange and explicit disagreement. No global mandatory belief state or central model.
- Separate shared evidence, hypotheses, subject-specific beliefs, and authorized commitments. Network-wide knowledge exchange does not imply universal consensus, truth or permission to act.
- Scope single-writer/fencing rules to authoritative commitments and external effects within a subject/task/resource domain, not to all network cognition. Independent domains may progress concurrently.
- Develop network intelligence through task routing, dependency-aware reasoning, evidence aggregation, conflict review, feedback and measured learning. Do not claim emergent intelligence merely from connecting models.
- Reuse the existing cognition graph, exact revisions, Passport, context compiler and evidence machinery. Establish a minimal two-node vertical slice with independent subjects, scoped knowledge exchange, preserved disagreement and a verified handoff before expanding topology.
- Evaluate network contribution against single-node baselines using held-out tasks, correctness, continuity, cost, latency, privacy and failure recovery. Do not infer superiority from node count.

## Mandatory cognitive consistency contract
[COGNITIVE_CONTINUITY.md](COGNITIVE_CONTINUITY.md) is the normative development and acceptance specification. Follow its T01–T08 sequence within the existing delivery order; extend existing mechanisms rather than duplicating them. Before issuing engineering instructions or changing code, check active decisions, prohibitions, unfinished obligations and prior causal errors. Algorithm replacement is not accepted until obsolete mandatory production paths are retired and same-input capability and resource evidence is verified. Documentation is not implementation.
