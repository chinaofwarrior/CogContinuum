# CogContinuum engineering charter

Mission: evolve the existing local-first cognition infrastructure into a cognitively consistent single-agent runtime. The model is a replaceable inference engine, not the authoritative store of goals, commitments or evidence.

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
