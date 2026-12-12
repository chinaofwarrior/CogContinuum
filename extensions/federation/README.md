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
automatically. No transport, external-model client or listener starts on import.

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
- `transport.py`: opt-in, one-event private IPv4 mTLS transfer with pinned
  certificates, exact approved offer, bounded framing and a quarantine file.
  It never imports cognition or starts a background listener.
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
history to bypass the boundary. Use a separately authorized secure file channel, or the explicit mTLS
reference below. Never send these files through public GitHub issues.

Import uses the original atomic Passport transaction. The federation journal
and core store are separate databases: if the core commit succeeds and the
journal update fails, the event stays pending. Explicit reconciliation uses
the existing idempotent import; no claim of cross-database atomicity or
exactly-once external effects is made. A collision remains pending and
preserves independent local history. No automatic conflict adjudication.
Before deciding whether to apply, the receiving trusted host can independently
approve the `preview_approval` from `prepare_apply` and call
`preview_apply(store, channel, event_id, approved_digest=...)`.
This rehearses the same Core Passport import SQL and validation under a write
transaction, always rolling back the revisions, evidence, archives and first-use
schema changes. A successful result is labeled `preview_only`, with projected
counts under `would_import`; it does not set the inbox receipt or grant import
authority. A conflict raises the existing Core error and stays pending.
For a verified collision at the same asset ID and revision, the Core now
raises `PassportRevisionConflict` (a `ValueError` subclass) from both preview
and apply. Its `local_ref` and `incoming_ref` identify the exact divergent
revisions, not necessarily either current head. The trusted destination
host can use the former for project-scoped exact recall and compare the
latter with the reviewed bundle. These references are private review data;
the exception message remains generic. Neither reference is transmitted
automatically. The transaction still rolls back and the event remains
pending; no overwrite, truth adjudication, or permission to revise is granted.
Other integrity and evidence conflicts retain their existing error behavior.

A verified revision collision can be explicitly declined by the receiving
host, without changing or admitting either history. Obtain the exact
`preview_approval` from `prepare_apply`, independently authorize the preview,
and call `prepare_decline(store, channel, event_id,
approved_preview_digest=...)`. Review both returned exact revision references
and independently approve the refusal digest before calling
`decline(store, channel, event_id, approved_digest=...)`. The refusal rechecks
the live conflict and grant, stores a private review record durably, and is
idempotent. A declined event cannot later be applied or previewed on that
channel. It remains in the signed causal history, but no longer blocks review
of later events. Later bundles still undergo the full Core import validator;
this does not resolve a semantic disagreement, validate truth, or grant
authority to depend on rejected cognition. Nothing is sent to the peer.

Before applying, the ledger commits a durable attempt marker. This fences
refusal whenever Core might have committed without the ledger receipt.
Only the first attempt's definite revision-conflict rollback clears the
marker; interrupted, superseded or otherwise uncertain attempts require
explicit idempotent apply reconciliation. Existing pending rows from the
previous schema are conservatively treated as uncertain, not automatically
declinable. A legacy conflict that cannot be reconciled may still require
a new explicitly authorized channel, with the old history preserved.
Upgrade all processes using a ledger together; do not use older code on
an upgraded ledger, as it cannot interpret the refusal and intent fields.
No claim of cross-database atomicity or protection against hostile rollback
is made.
The Core's host-only `preview_passport_import` helper is not an MCP tool.
Preview uses temporary SQLite journal data and requires a private trusted
destination. It is not a read-only connection, semantic judgment, or promise
that future application will succeed: the real import still requires its own
approval and rechecks the live destination. No data is automatically sent
back to the source.
Revocation is enforced by the local journal and cannot recall bytes
already disclosed. Either operator can explicitly export a signed, recipient-bound
terminal revocation notice after local closure. The other operator can independently
review and accept it, closing only the matching opposite-direction grant and
journaling the notice atomically. No notice is sent or accepted automatically;
see [deployment instructions](../../DEPLOYMENT.md#explicit-peer-revocation-trusted-host-api).
An undelivered notice does not close a remote grant.

The signed event bodies contain potentially private data and are NOT encrypted
by this package. On POSIX, the federation ledger and commitment coordinator
create new database files with mode 0600 (or stricter under the host umask).
Every transaction rejects an existing main database or standard SQLite
sidecar (-journal, -wal, -shm) with group/other mode bits or a nonregular
file (including sidecar symlinks); it does not silently change permissions
or remove recovery files. The coordinator resolves its database path at
construction so a later working-directory change cannot redirect authority. For an
existing reference database, the operator should stop its users, review
ownership and private directory access, and explicitly restrict its mode
(e.g. chmod 600) before reopening; preserve existing state and review any
previous exposure. Investigate unsafe sidecars offline before reopening;
do not delete recovery files to bypass checks. Protect backups and the
core store as well. Windows ACL provisioning remains the host's responsibility. These
checks assume a trusted private parent directory and are not an ACL audit,
encryption, rollback protection or defense against hostile path replacement.
Use authenticated encrypted transport. Do not expose this reference to untrusted
network clients. Rollback-resistant key custody, automatic revocation delivery and confirmation, independent
identity verification, multi-host interoperability, sustained-service quotas,
partition/failover testing and external-effect fencing are still required. No model output confers authority.
No mining, currency or reward issuance is included in this package.

The opt-in `cogcontinuum-federation` command wraps these transport APIs for
operator-run deployment. `send-review` and `receive-review` print exact reviews;
`send` and `receive` require separate approvals and handle one event only.
See [deployment instructions](../../DEPLOYMENT.md) for private-host commands,
independent container runners and acceptance stages. Installation and import
never start a listener.

## Optional one-shot private-network transfer

Each operator provisions its own Ed25519 signing key and trusted TLS CA,
leaf certificate and private key outside this project. Exchange and verify
the public keys and leaf SHA-256 pins out of band. The receiver certificate
must have the actual numeric private IPv4 address in its IP SAN. Only IPv4
loopback and RFC1918 private addresses are supported by this reference.
There is no peer discovery, open membership, automatic forwarding, public
endpoint or long-running server. Protect the private key files and databases;
the event itself is signed, not encrypted at rest.

Use the `transport` API from an already trusted host:

1. Use the existing scoped ledger export to obtain exact approved signed bytes.
   Provision an explicit receiver address, port and both leaf certificate pins
   and call `make_offer`. Review the entire wire and destination independently.
2. Receiver independently reviews the exact offer (event, origin, recipient,
   channel, wire hash, TLS pins and endpoint) and a new private quarantine
   file. `prepare_receive` computes its review digest. The receiver explicitly
   binds a socket to that private numeric IPv4 address and port, calls
   `listen(1)`, and invokes `receive_once` with `server_tls` and its approved
   digest. A trusted host must close the listening socket after the attempt.
3. Sender independently approves `prepare_send(offer)`, then invokes
   `send_once` with the source `FederationLedger`, the original outbound
   approval and `client_tls`. The transport obtains the exact wire from the
   durable outbox via `read_outbound`, which rechecks the active local scoped
   grant and original event approval before opening the socket. Caller-held
   bytes cannot bypass this gate. TLS validates
   both certificate chains and pins; the client checks the IP SAN. The
   receiver verifies the signed event and the exact wire digest before
   atomically publishing a complete new quarantine file. The sender receives
   an acknowledgement for that wire, not proof of core import.
4. The receiver separately inspects the quarantined file, checks the scoped
   ledger grant via `prepare_receive`, and uses the existing reviewed
   `receive` / `prepare_apply` / `apply` sequence. No transport acknowledgement
   can replace those approvals. Revoked grants cannot import a received file.

Both transfer functions take bounded network deadlines, accept a single event
and never retry automatically. The outbound read is the local release decision:
revocation blocks later reads, not already admitted in-flight transmissions
or copies of bytes that the trusted operator previously obtained. This is
not remote revocation propagation. An interrupted acknowledgement may leave a
published file; reconcile explicitly rather than issuing another event.
Certificate revocation/renewal and mapping certificate pins to operator
identity remain trusted operator responsibilities. CI exercises a real TLS
socket on loopback with newly generated synthetic certificates and distinct
databases. Physical multi-machine deployment, ongoing peer sessions,
partition handling and public network security are not yet independently
verified.

Apache-2.0; original LICENSE and NOTICE preserved.
