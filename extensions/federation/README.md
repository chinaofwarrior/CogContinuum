# CogContinuum Federation extension (0.1 reference)

This optional package is independent of Core, Full and their Docker builds. It
provides a local trusted-host protocol foundation, not a public federation or
a replacement cognition kernel. It has its own package metadata, dependency
on the maintained cryptography Ed25519 implementation, tests and storage.

## Install / test

From the root checkout in a fresh virtual environment (Python 3.10–3.12):

```sh
python -m pip install --no-deps -e .
python -m pip install -e './extensions/federation[dev]'
python -m pytest extensions/federation/tests
```

The local core supplies the authoritative Passport v1–v5 validator/importer;
the extension does not require the full vector/MCP stack for these operations.
Neither root package nor Core/Docker installation acquires this dependency
automatically. No transport, external-model client or public listener is started.

## Local host API and threat boundary

- `identity.py`: Ed25519 raw keys, SHA-256 domain-separated subject IDs.
  Operators must securely provision, protect and verify keys out of band.
  A key ID does not prove a person's identity, honest behavior or independence.
- `protocol.py`: canonical bounded signed Passport envelopes, origin,
  recipient, immutable channel, sequence and previous event digest.
- `ledger.py`: explicit directional scoped membership, permanent local
  revocation, prepared host-approved send/receive/apply, durable outbox and
  inbox. A channel ID is a fresh random 32-byte hex value provisioned
  independently by the trusted hosts. Send and receive grants bind it to
  their respective actual local core database files and project IDs.
  A revoked channel cannot be reopened.
  Gaps and conflicting same-sequence events fail closed.
- `ownership.py`: separate single-authority coordinator for durable
  commitment admission and fenced explicit ownership handoff. Not consensus,
  automatic failover, external tool execution or external fencing.

Review the exact Passport selection and all revisions/evidence, intended
recipient, current causal head and local project. The trusted operator calls
`authorize(store, channel=..., peer_key=..., project=..., direction=...)`.
The trusted sender calls `prepare_send(store, channel, asset_ids=[...])`
with the existing Passport's explicit evidence/receipt/location/snapshot
selection options as needed. The existing core `passport()` is invoked on
the bound source project. Only after independent explicit approval of that
exact review may the host call `publish(key, store, channel, asset_ids=[...],
approved_digest=...)` with the same selection. The current core export and
causal head must match that approval exactly; arbitrary caller-provided
Passport bodies cannot bypass the scoped export. Historical snapshot bundles retain
the core's explicit caller-supplied semantics; each detached snapshot needs
its own disclosure review and is not proof that it originated in the bound
project. Persist/transfer only the returned wire through a
separately authorized secure channel. Do not transfer private keys or unreviewed
bundles. The receiver calls `prepare_receive(raw)`, reviews the authenticated
event and target project, independently authorizes `receive(raw,
approved_digest=...)`, then separately reviews `prepare_apply(store, channel,
event_id)` and calls `apply(store, channel, event_id, approved_digest=...)`.
Approval digest calculation alone is not consent; these are trusted local
host APIs, deliberately not MCP tools. Use separate private OS accounts,
directories, ledger files and core stores. The actual SQLite main file path
and project must match the provisioned local grant. A different file with the
same project UUID is not authorized. Local paths appear only in trusted host
reviews and private ledger/approval state, never on the signed wire. File
location binding is not tamper-proof storage identity or rollback protection;
database moves, replacements and restores require trusted operator
reconciliation. Earlier reference ledgers without a core-file binding are
rejected rather than silently granting authority. Preserve their private
event history offline; explicitly provision a fresh ledger and fresh channel
IDs under the new local scope. Do not reuse old channels or delete their
history to bypass the boundary. The file transport
is manual; use a secure authorized channel, never public GitHub issues.

Import uses the original atomic Passport transaction. The federation journal
and core store are separate databases: if the core commit succeeds and the
journal update fails, the event stays pending. Explicit reconciliation uses
the existing idempotent import; no claim of cross-database atomicity or
exactly-once external effects is made. A collision remains pending and
preserves independent local history. No automatic conflict adjudication.
Revocation is enforced by the local journal and cannot recall bytes
already disclosed or revoke another independently administered node.

The signed event bodies contain potentially private data and are NOT encrypted
by this package. Protect storage with local filesystem permissions and use
authenticated encrypted transport. Do not expose this reference to untrusted
network clients. Rollback-resistant key custody, remote authentication/TLS,
revocation propagation, cross-machine transport/service, independent
identity verification, resource quotas, partition/failover testing and external
effect fencing are still required. No model output confers authority.
No mining, currency or reward issuance is included in this package.

Apache-2.0; original LICENSE and NOTICE preserved.
