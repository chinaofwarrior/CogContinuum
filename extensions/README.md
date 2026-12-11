# Optional CogContinuum extensions

Keep independently deployable modules outside the local cognition package.
The base Core and Full deployments must remain usable without any extension.

| Package | Responsibility | Status |
| --- | --- | --- |
| [federation](federation/README.md) | Signed subject identities, scoped membership, causal inbox/outbox, explicit Passport application, private one-shot mTLS file transport, local fenced commitment admission | Initial local reference |
| [economy](economy/README.md) | Finite host-reviewed PoCC test point budgets and atomic settlement | Reference simulation; no currency or authenticated proof |
| [network_eval](network_eval/README.md) | Signed synthetic joint cognition and matched single/network experiments using existing replay | Local synthetic reference; no external-model evidence |

Dependency direction is extensions -> explicit trusted-host APIs -> core.
Core must not import federation, economy or evaluation. Federation must not
depend on a reward token or evaluation package. Rewards cannot confer
identity, project access, or execution authority. A signature or reward
receipt does not prove factual truth, model intelligence or real economic
value. Do not split or reimplement the existing cognition kernel.

An optional extension has independent package metadata and tests. Add actual
network interoperability, security review, independent outcome evidence and
documented constraints before claiming deployment readiness. No public
federation or automatic private-memory pooling is permitted at this stage.
