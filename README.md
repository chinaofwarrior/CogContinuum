# CogContinuum

Derived from [Cognilattice](https://github.com/Fintechain/Cognilattice), Apache-2.0. Original license and notices retained. Local-first cognitive continuity infrastructure. Never commit private memory data.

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
