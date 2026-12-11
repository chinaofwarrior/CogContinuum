# CogContinuum Economy — PoCC test credits

Independent, standard-library-only experimental economy. No imports of the
cognition or federation packages. No token, cryptocurrency, wallet transfers,
automatic emissions, market listing, cash redemption or promised income.

Install and test:

```sh
python -m pip install -e './extensions/economy[dev]'
python -m pytest extensions/economy/tests
```

A trusted host pre-approves a finite per-task point budget by contribution
kind: compute, inference, memory, cognition, verification and research.
`prepare_pool` and `TestCreditLedger.fund` bind the exact budget and permitted
reviewers. Each candidate binds an immutable result digest, worker, kind and
four explicitly reviewed scores (quality, novelty, evidence, utility) in
integer basis points. At least two distinct allowlisted review identities
must attest the exact proof digest; self-review, duplicates and changed
scope are rejected. These identities and reviews are host-attested, not
authenticated or independently established. No score is automatically
inferred from a hash, number of tokens, model assertion or signed event.

Positive value is the product of the four scores. Within each category,
the budget is allocated in proportion to positive value by deterministic
integer largest remainder, conserving every point. Zero-value/no-result
categories leave their budget unallocated. The host reviews and pins the
complete settlement using `prepare_settlement`; `settle` commits one
immutable allocation per task and permits identical replay without double
awards. `earned` reports nontransferable test points, not money or a wallet.
A duplicate result within a task is refused, including across categories.

This is a reference simulation with an explicit trust boundary. It does not
prove novelty, causal contribution, actual useful work, independent reviewer
identity, Sybil resistance, collusion resistance, economic sustainability,
or funded real-world service supply. The scores, budgets and reviewer
selection require independent experiments and security review. Do not
reward real network work or advertise financial value on this basis.
No reward can grant cognition access, membership, or execution authority.

Apache-2.0; original LICENSE and NOTICE retained.
