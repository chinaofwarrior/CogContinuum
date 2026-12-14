# CogContinuum deployment and operational acceptance

The project website is https://cogcontinuum.benjamin0123.chatgpt.site . Its audience
is configured separately from the open-source repository. It contains static
project information and has no access to cognitive stores, keys or participant
data. Its source is in `website/`. Website publication does not deploy the
Python cognition service or federation nodes.

## Installation and local service

Use Python 3.10–3.12. From a fresh checkout:

```sh
python -I -S run_server.py --core node-check
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install '.[dev]' -e './extensions/federation[dev]'
cogcontinuum node-check
cogcontinuum mcp-check
python -m cogcontinuum_federation.cli --help
```

The existing `--stdio` MCP entry point remains local to the owner. See
[COMMUNITY.md](COMMUNITY.md) for independent MCP accounts and database volumes.
Use a private OS account per independent operator, with separately provisioned
secrets and backups. Keep the owner HTTP endpoint on loopback.

## Private federation transport

The deployment CLI reuses the scoped durable outbox and mTLS transport.
It handles one approved event, exits on completion or timeout, and never
retries or imports automatically. It does not provision memberships, export
private histories, issue certificates or choose approval digests.

Follow [the trusted-host reference](extensions/federation/README.md) first:
provision separate Ed25519 identities, private ledgers and core files,
project-bound directional grants and independently approved Passport export.
The sender's `publish` returns signed bytes; retain its original exact outbound
approval. Provision and independently verify a trusted CA, IP SAN server
certificate, client certificate, private keys and both leaf pins. Protect TLS
keys, ledgers, core stores and backups in private directories. Only numeric
loopback/RFC1918 IPv4 endpoints are supported.

The trusted sender uses `transport.make_offer` on the approved wire and writes
the offer with `protocol.canonical(offer)` (no trailing newline). Share this
offer with the intended receiver through an approved private channel. Offers
contain routing identities and event commitments; do not publish them in
GitHub or on the website.

Each operator reviews the exact signed content, identities, channel, endpoint
and pins. The receiver also reviews its new private quarantine path. Run the
corresponding review command on each respective host:

```sh
python -m cogcontinuum_federation.cli receive-review \
  --offer /private/offer.json --output /private/quarantine/event.json

python -m cogcontinuum_federation.cli send-review --offer /private/offer.json
```

A computed review digest is not consent. After independent approval, launch
the receiver first, then the sender:

```sh
# Receiver: one exact event, maximum 30 seconds.
python -m cogcontinuum_federation.cli receive \
  --offer /private/offer.json --output /private/quarantine/event.json \
  --ca /private/ca.pem --cert /private/receiver.pem --key /private/receiver.key \
  --approved-digest RECEIVER_REVIEW_DIGEST --timeout 30

# Sender: reads the existing outbox and rechecks the active scoped grant.
python -m cogcontinuum_federation.cli send \
  --offer /private/offer.json --ledger /private/federation.db \
  --local-public-key SENDER_ED25519_PUBLIC_HEX \
  --outbound-approval ORIGINAL_EXPORT_APPROVAL \
  --ca /private/ca.pem --cert /private/sender.pem --key /private/sender.key \
  --approved-digest SENDER_REVIEW_DIGEST --timeout 30
```

Exit code 0 means the one-shot command completed; 1 means refused/unavailable;
2 means invalid arguments. Review output contains local review data; transfer
output contains status and event ID only. Errors are generic to avoid leaking
private paths or contents into service logs; inspect configuration locally.

On the sender, `peer_file_acknowledged` now means the exact ACK from the
pinned TLS peer was observed and its event ID and approved offer digest were
committed to the existing local ledger. This is a historical local observation,
not a peer-signed receipt, proof of current file availability, import, truth,
remote revocation or execution permission. Repeated acknowledgement of the
same event and offer is idempotent. A different approved offer can yield a
separate observation for the same event. Revocation does not erase history
or allow another send. A lost ACK or local receipt commit failure can leave
the remote file present without a recorded observation; use the explicit
recovery procedure below, never infer non-delivery from absence of a receipt. An interrupted ACK may still leave
a complete file. If it exists, review the original offer and exact file with
`receive-review --recover-existing` (same offer and output arguments). Only
after separately approving that recovery digest, run the same receiver
command with `--recover-existing` and the new approval. The sender explicitly
reruns its original approved send; the active outbox grant is checked again.
The receiver revalidates the existing private regular file against the signed
offer before listening and again before re-acknowledging matching bytes.
It never replaces or creates a file in recovery mode. A missing, different or
unsafe file is refused; preserve it for local review. If no file was published,
review and authorize ordinary new delivery instead. No automatic retry, import
or revocation synchronization is implied. A re-ACK is evidence of exact
quarantine bytes, not a Core receipt or a power-loss durability guarantee.
The receiver separately uses the
existing `prepare_receive`/`receive` and `prepare_apply`/`apply` APIs with
independent approvals. `preview_apply` rehearses import under rollback.
Preserve conflicts for review; do not delete state to bypass them.

## Explicit peer revocation (trusted-host API)

Either operator may close its local directional grant with the existing
`ledger.revoke(channel)`. Closing is permanent. To communicate that closure,
review `ledger.prepare_revocation_export(channel)`, independently approve its
digest, then call `ledger.export_revocation(key, channel, approved_digest=...)`.
The resulting signed terminal control notice contains only the origin,
recipient, channel, direction and schema; no Passport, project or local path.
It is still private routing metadata. Transfer it only through a separately
authorized authenticated private channel or the explicitly reviewed closure
transport described below.

The intended peer calls `ledger.prepare_remote_revocation(raw)`, reviews the
authenticated notice and the exact local grant, independently approves that
digest, then calls `ledger.accept_remote_revocation(raw, approved_digest=...)`.
The pinned Ed25519 key, intended recipient, channel and opposite directional
grant must match. This closes the local grant and persists the notice in one
SQLite transaction. Duplicate delivery after restart is idempotent. No
previous cognition or receipts are deleted; pending operations are refused
through the existing active-grant gate. A fresh channel requires independent
provisioning. Older ledgers acquire an empty notice table during normal
initialization; historical local closures are not backfilled as peer notices.

This control notice is not an automatic network broadcast, remote receipt,
proof that a peer received it, recall of released bytes or cancellation of
an already admitted in-flight send. During a partition, a disconnected peer
cannot know of an undelivered closure. Keep the local grant closed, suspend
affected transfers until reconciliation, and verify the peer's closure
out of band. A notice bypasses Passport sequence gaps only to remove
authority, never to create it or import content. No remote endpoint is added.

### Local operator CLI for signed closure notices

The same trusted-host ledger APIs are available as one-shot local commands.
First close the channel through the existing local operator API. On the
origin host, review the exact new private destination before export:

```sh
python -m cogcontinuum_federation.cli revocation-export-review \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --channel CHANNEL_HEX --output /private/closure.json

python -m cogcontinuum_federation.cli revocation-export \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --channel CHANNEL_HEX --output /private/closure.json \
  --signing-key /private/ed25519.raw --approved-digest EXPORT_FILE_APPROVAL
```

The signing file must be an existing raw 32-byte Ed25519 private key, not a
TLS PEM key. Provision it through the trusted local key custodian; these
commands never generate, display or transfer private keys. POSIX inputs
must be private regular files, and symlink inputs are rejected. Keep all
paths in trusted private directories; Windows ACLs remain the host's
responsibility. Export approval binds the exact notice and destination.
An existing destination is never overwritten; review a different new
path and obtain a fresh approval if re-export is needed.

Transfer the notice file via an independently authorized authenticated
private channel (including the one-shot closure transport below). On the intended peer host:

```sh
python -m cogcontinuum_federation.cli revocation-accept-review \
  --ledger /private/federation.db --local-public-key PEER_ED25519_PUBLIC_HEX \
  --notice /private/closure.json

python -m cogcontinuum_federation.cli revocation-accept \
  --ledger /private/federation.db --local-public-key PEER_ED25519_PUBLIC_HEX \
  --notice /private/closure.json --approved-digest ACCEPTANCE_APPROVAL
```

Review output contains private routing and local scope metadata; do not
publish it. Execution output reports only the local result. Review is
not approval; both sides use independent approvals. The commands require
an existing ledger; ordinary ledger initialization may migrate its schema.
The receiver can independently approve a reciprocal terminal notice.
Its peer can accept that notice even when already closed, obtaining
durable signed evidence of the peer's asserted channel closure. This is
not a receipt bound to the original notice, a guarantee of the peer's
current database state, or automated network synchronization. No socket
is opened by these commands.

### Reviewed one-shot mTLS closure delivery

A trusted local host may call `transport.make_closure_offer(raw, origin_key=...,
host=..., port=..., server_cert=..., client_cert=...)` on an existing signed
closure file and share the canonical offer through an approved private
channel. Use the same certificate provisioning and independent send/receive
review commands as for a Passport, but a distinct terminal offer schema
binds the exact notice bytes and pinned endpoint. The sender must use
`--notice /private/closure.json` **instead of** `--outbound-approval`:

```sh
python -m cogcontinuum_federation.cli send \
  --offer /private/closure-offer.json --ledger /private/federation.db \
  --local-public-key LOCAL_ED25519_PUBLIC_HEX --notice /private/closure.json \
  --ca /private/ca.pem --cert /private/sender.pem --key /private/sender.key \
  --approved-digest CLOSURE_SEND_REVIEW_DIGEST --timeout 30
```

Use the existing `receive-review` and `receive` commands with the closure offer
and a new private destination. Both operators independently approve the
exact routing metadata and transfer. The sender verifies that the signed
notice exactly matches its own permanently closed grant; the ordinary
Passport outbox still requires an active send grant. A terminal offer
cannot carry a Passport. The receiver verifies the signed bounded notice
and pins before publishing a quarantine file; it does not close a grant.
Use the separately approved `revocation-accept` procedure afterward.

An observed pinned TLS ACK is committed to the sender's existing ledger
before success (`peer_closure_file_acknowledged`). This is not a signed peer
closure declaration or proof of acceptance. If the ACK is lost or the
local commit fails, use the same explicit `--recover-existing` procedure
on the receiver, with an independently approved recovery digest; no file
overwrite or automatic retry. The sender rechecks its closed grant and
exact signed notice. The status counter `closure_ack_recorded` counts
distinct channels with a recorded transport ACK, not remote closure.
Historical ledgers without the table report zero recorded observations
without migration or backfill. Remote acceptance and current state remain
separate evidence; a network partition still prevents prompt delivery.
No automatic notice broadcast or persistent listener is introduced.

## Durable sender admission

Before opening a socket, the sender commits an intent for the exact reviewed
offer to the existing private ledger and rechecks the local grant (active
for Passport, permanently closed for a signed closure). Failure to commit
prevents network I/O. Revocation after this final local admission check
cannot retract already admitted bytes. The record stores routing commitments,
not another copy of the Passport or approval authority.

The counters `transport_offers_started` and `transport_offers_unconfirmed`
count distinct admitted offers, grouped by current grant status. An
unconfirmed offer has no recorded ACK for that exact offer; an ACK for a
different endpoint/offer cannot resolve it. Repeating the same offer is
idempotent at this level; a matching historical ACK resolves the offer
but does not describe the outcome of every later invocation. A started
offer may never have reached a socket. Unconfirmed means unknown, including
an interrupted local receipt commit. This is not an automatic queue or a
per-attempt log. Reopen the ledger after restart and use the independently
approved normal delivery or existing-file recovery procedure as appropriate.
The intent cannot create consent, bypass a closed grant, or schedule retries.
Older ledgers report zero intent counts without migration or inferred
backfill; historical ACK counters remain intact.

### Inspect an exact offer after interruption

Keep the original canonical offer in a private regular file (0600 on POSIX).
From the authorized sender account, inspect the exact offer without opening a
socket, reading the Passport body, migrating the ledger or generating approval:

```sh
python -m cogcontinuum_federation.cli offer-status \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --offer /private/offer.json
```

The result reports the kind (Passport or closure), current local grant state,
and whether an exact intent and exact historical ACK are recorded. It contains
no routing identities, paths, approval digests or cognition. The three
observation values are:

- `ack_recorded`: an exact historical ACK exists, even if it predates intents.
  Do not infer the outcome of later attempts or remote import from this record.
- `unconfirmed`: an exact admission exists without its corresponding ACK.
  Coordinate with the receiver and independently approve new delivery or
  existing-file recovery according to the receiver's actual private file state.
- `not_recorded`: neither observation exists. This is not proof that no
  transmission occurred (including historical ledgers or restored backups).

A revoked grant prohibits further Passport sends; closure offers still require
a matching closed grant, signed notice and explicit approvals. This snapshot
does not validate the actual wire, establish consent, schedule retries, verify
remote state or prevent a concurrent grant change. The existing send and
receive entry points remain authoritative for every actual transfer. Retain
original offer files independently; the ledger stores commitments, not a
reconstructible endpoint configuration. A missing or mismatched local scope
is refused rather than reported as a negative observation.

### Adopt a finite recovery plan

An exact previously admitted but unconfirmed offer can be adopted by the
local operator into a durable, non-resettable recovery plan. Keep the same
private offer file and coordinate actual receiver state before every attempt.
Use the same local ledger and public key flags as for `offer-status`.

```sh
python -m cogcontinuum_federation.cli recovery-review \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --offer /private/offer.json --max-attempts 2
python -m cogcontinuum_federation.cli recovery-create \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --offer /private/offer.json --max-attempts 2 --approved-digest PLAN_APPROVAL
python -m cogcontinuum_federation.cli recovery-status \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --offer /private/offer.json
```

A plan has 1–5 additional admission ordinals. Creating it does not send,
schedule, authorize import, or replace the original disclosure approval.
Once adopted, ordinary sends of that exact offer are refused. Review the
next ordinal with `send-review --offer /private/offer.json --recovery-attempt 1`;
independently approve both the original send review and the additional
ordinal digest. Use the ordinary send command with the original export
approval (or exact closure notice), TLS material and send approval, plus
`--recovery-attempt 1 --recovery-approval ORDINAL_APPROVAL`.
The receiver independently approves ordinary delivery or existing-file
recovery as before. Do not attempt another ordinal while a prior transfer
may still be running; reconcile it with the receiver first.

Each ordinal is consumed transactionally at final local admission before a
socket opens, even if a crash or connection failure follows. Replayed or
skipped ordinals, exhausted or stopped plans, exact acknowledged offers and
unavailable grants are refused. The count is admissions, not failed sends.
Recreating the same plan cannot replenish the budget. To stop permanently:

```sh
python -m cogcontinuum_federation.cli recovery-stop \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --offer /private/offer.json
```

Stop cannot retract an already admitted in-flight transfer. Plan state and
historical ACK are not remote-state or per-attempt outcome evidence. There
is no automatic retry, listener, queue scheduler, distributed lease or
rollback-resistant counter. Plans apply only to the exact adopted offer;
other offers still require their own original approvals. Do not use new
offers to bypass a stopped plan. Upgrade all ledger writers together, and
reconcile restored backups before any new admission. No private routing or
content is added to aggregate logs.

### Local in-flight ownership

Every ordinary or managed send (Passport or closure) now takes nonblocking
OS file ownership for the exact offer before durable admission, retaining it
until the socket closes and the ACK commit returns or fails. A competing
local invocation is refused without consuming an ordinal or opening a socket.
Unrelated exact offers have separate ownership files. Stop and revocation
still update the ledger independently; they cannot retract an admitted send.

Use a single canonical ledger path on a trusted private **local** filesystem
(no hard links, shared network filesystem, path replacement, or live backup
restore). Empty private `*.send-*.lock` sidecars contain no cognition, but their
names commit to private offer metadata: keep them with the ledger, never
publish them or remove/rename them while any writer may be active. The file
remaining on disk does not mean ownership is held. Ownership is released by
closing the descriptor or process termination; do not fork a child retaining
the descriptor during a send. POSIX uses flock, Windows uses a byte-range
lock and requires host-provisioned ACLs. This is not a distributed lease or a
fencing epoch for separate ledger copies or hosts. No stale-time takeover or
automatic retry is introduced. After a process crash, the existing durable
intent and recovery budget survive: coordinate with the receiver before
independently approving another ordinal. Local lock release never proves the
receiver has finished, failed, or imported cognition.

### Bounded local recovery worklist

A trusted operator can run a finite ordered worklist of **existing** recovery
plans from a private, canonical JSON file, using the same ledger and client
TLS identity. This is a supervised local lifecycle entry point, not a daemon,
automatic retry or remote service. Retain the manifest across process restarts.
It contains no Passport bodies or keys, but does contain private routing and
approval metadata; keep it outside the repository/build context (0600 on
POSIX, private ACL on Windows).

Use the existing review and approval procedure for every exact offer and its
single next ordinal. In a trusted local Python host, construct the canonical
manifest using `cogcontinuum_federation.protocol.canonical` with this structure
(the uppercase names below are placeholders for already reviewed values):

```python
manifest = {
    "schema": "cogcontinuum/federation/recovery-worklist/1",
    "items": [{
        "offer": EXACT_OFFER_OBJECT,
        "attempt": NEXT_ORDINAL,
        "send_approval": INDEPENDENT_SEND_APPROVAL,
        "recovery_approval": INDEPENDENT_ORDINAL_APPROVAL,
        "outbound_approval": ORIGINAL_EXPORT_APPROVAL,
        "notice": None,
    }],
}
```

For a closure, set `outbound_approval` to None and `notice` to the absolute
private path of the signed terminal notice. Review the actual manifest
locally, including every offer and ordinal, and write its canonical bytes
to a new private file. A worklist has 1–16 distinct exact offers, with one
ordinal per offer, not multiple retries of one offer. The same client
certificate fingerprint must match each offer.

```sh
python -m cogcontinuum_federation.cli recovery-run-review \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --manifest /private/worklist.json --ca /private/ca.pem \
  --cert /private/sender.pem --key /private/sender.key --timeout 30

python -m cogcontinuum_federation.cli recovery-run \
  --ledger /private/federation.db --local-public-key LOCAL_ED25519_PUBLIC_HEX \
  --manifest /private/worklist.json --ca /private/ca.pem \
  --cert /private/sender.pem --key /private/sender.key --timeout 30 \
  --approved-digest INDEPENDENT_WORKLIST_APPROVAL
```

The additional worklist digest binds ordered content, local identity,
absolute deployment paths and per-transfer timeout, not consent by itself.
No approval is synthesized; each send uses the existing outbox/closure
approval, exact ordinal, ownership, current grant and transactional budget.
The receiver must independently review each transfer and reconcile its file
state. Start only the corresponding reviewed listeners. This invocation
processes the list sequentially and stops at the first refused or uncertain
result; a local stop or revocation remains authoritative at admission.

On reopening the same approved worklist, exact historical ACKs are skipped.
An already admitted ordinal without an ACK blocks the list: do not advance
to a new ordinal until independently reconciling the receiver and reviewing
a new worklist. No cursor, second database, or inferred success is written.
The existing authoritative intent, recovery budget and ACK are the progress
evidence. A failure before admission may leave the ordinal unused; even then,
review the receiver state before another explicit invocation. Output gives
only counts and the blocked list position, not offer identities, paths or
approval digests (the review command returns its digest). A completed
worklist describes local historical transport observations, not remote
import or cross-machine availability. Do not run this under a restarting
supervisor to simulate automatic retries. There is no discovery, polling,
persistent listener, automatic scheduling, distributed failover or
database rollback protection.

### Bounded ordered receiver session

The sender worklist can be paired with a finite receiver session on one
explicitly reviewed private endpoint. It keeps one mutually authenticated
listener open for an ordered list of 1–16 distinct exact offers for the same
recipient and server certificate. This is not an arbitrary message listener,
discovery service, import service or unattended retry loop. A different
offer, unapproved peer or interrupted connection stops the session.

In a trusted local host, create a private canonical JSON manifest using the
existing `canonical` helper. Each item contains the same exact offer object
used by its sender and the independent receive review for that specific
destination and action:

```python
manifest = {
    "schema": "cogcontinuum/federation/receive-worklist/1",
    "items": [{
        "offer": EXACT_OFFER_OBJECT,
        "output": ABSOLUTE_CANONICAL_QUARANTINE_PATH,
        "recover_existing": False,
        "receive_approval": INDEPENDENT_RECEIVE_APPROVAL,
    }],
}
```

The output paths must be distinct canonical absolute paths in trusted
private directories. Use the existing `receive-review` command for each
entry; use `--recover-existing` only after checking the actual existing
quarantine and independently reviewing that exact re-ack action. Protect
the manifest as private (0600 on POSIX, private ACL on Windows); never
commit its routing or approval metadata.

```sh
python -m cogcontinuum_federation.cli receive-run-review \
  --manifest /private/receive-worklist.json --ca /private/ca.pem \
  --cert /private/receiver.pem --key /private/receiver.key --timeout 30
python -m cogcontinuum_federation.cli receive-run \
  --manifest /private/receive-worklist.json --ca /private/ca.pem \
  --cert /private/receiver.pem --key /private/receiver.key --timeout 30 \
  --approved-digest INDEPENDENT_SESSION_APPROVAL
```

The additional session digest binds the ordered manifest, absolute TLS
material paths and per-transfer timeout. It is a review commitment, not
consent itself. All entries, destinations, exact individual approvals and
the leaf certificate fingerprint are checked before binding the listener.
The existing receive transport revalidates the offer, client pin, signed
wire and destination at every transfer. No ledger or Core is opened; the
receiver must separately approve grant changes or cognition imports.
Coordinate sender and receiver order explicitly: an unexpected connection
fails the session rather than being silently ignored or routed.

The listener closes after the final item or first refusal, timeout,
interruption or observed graceful stop (see below). Output contains aggregate acknowledgements and
the blocked index, not event identifiers or private paths. A blocked item
may already have published a file before an ACK failure. No completed
session, historical file or process exit establishes sender receipt or
remote cognition import. Inspect actual files and coordinate with the sender
before preparing a newly reviewed remaining/recovery list. Existing
quarantines are never overwritten. No automatic restart, remote queue,
signal-based distributed fencing or rollback protection is introduced.
A hard process kill may leave a publication or acknowledgement uncertain;
do not treat it as a clean stop.

### Graceful stop of approved worklists

For `recovery-run` and `receive-run`, the CLI installs local SIGINT and
SIGTERM handlers while executing. A request to stop is observed at an
item boundary. If an item is already admitted, allow its bounded transport
and receipt/publication handling to finish; do not interrupt its durable
transaction. No subsequent item is admitted after the stop is observed.
On an idle receiver already waiting for a connection, the current item
can remain in progress until the configured transfer timeout. A failed
or uncertain item still reports `blocked` (exit 1), not a clean stop.

A clean stop with remaining work returns exit 2 and a private aggregate
JSON result with `status: "stopped"` and a one-based `next_index`. If the
last item finishes successfully, completion is reported normally (exit 0).
The stop index describes this process's local observations; it is not a
peer receipt, authorization, or durable scheduling cursor. On an explicit
sender restart, the existing ledger skips exact ACKs and blocks consumed
unconfirmed ordinals. On the receiver, inspect quarantines and independently
review the remaining/recovery manifest before reopening. Do not resume
an old manifest by guessing from a process exit code.

For local process supervision, configure a dedicated private service account,
one explicit approved command per invocation, no automatic restart
(`Restart=no` for systemd), and SIGTERM as the normal stop signal on POSIX.
Allow at least the reviewed transfer timeout plus adequate local transaction
and filesystem completion time before considering escalation. The transport
deadline is not a guarantee of total process shutdown latency. Windows
forced process termination is not a graceful signal. Hard kills, failures
during startup and host loss remain uncertain and require reconciliation.
Do not use a supervisor to silently reapprove, replay or reset worklists.
This is a finite supervised invocation, not a persistent job intake service
or cross-host execution ownership protocol.

### Private supervised worklist intake (POSIX)

An owner-controlled local supervisor can remain idle and admit new explicitly
approved worklists without restarting the process. This is not remote job
submission, discovery, automatic approval or automatic recovery. Use one
private inbox per node and direction, on a trusted local filesystem that
supports stable OS locks, atomic no-overwrite publication and directory fsync.
Use a dedicated owner account and an existing canonical absolute directory
(mode 0700). Keep all inboxes, manifests, credentials and approval digests
outside the checkout. Do not use shared/network filesystems or copy an inbox
as a failover mechanism. Windows is not supported by this intake command.

For example, with existing independently reviewed recovery worklists:

```sh
python -m cogcontinuum_federation.cli supervise-recovery \
  --inbox /private/recovery-inbox --ledger /private/federation.db \
  --local-public-key NODE_ED25519_PUBLIC_HEX --ca /private/ca.pem \
  --cert /private/sender.pem --key /private/sender.key --timeout 30
python -m cogcontinuum_federation.cli supervise-receive \
  --inbox /private/receive-inbox --ca /private/ca.pem \
  --cert /private/receiver.pem --key /private/receiver.key --timeout 30
```

The operator first performs the existing per-item and whole-worklist reviews
and independently authorizes the exact worklist. Publish a private canonical
JSON envelope named `<worklist-approval-digest>.job.local.json` into the
appropriate inbox, atomically and without replacing any existing file. Its
only fields are:

```python
{
    "schema": "cogcontinuum/federation/supervisor-job/1",
    "manifest": "/private/approved-worklist.json",
}
```

Use the existing trusted-host atomic private file writer, and sync the inbox
directory after publication. The envelope is the operator's local admission
request, not proof of human consent; a calculated review digest alone never
authorizes real data disclosure. The owner must protect the entire inbox
and referenced manifests/TLS material. The supervisor recomputes the exact
existing worklist approval using its fixed deployment configuration before
claim, and the existing runner independently checks it again before dispatch.
Job order is lexicographic by digest among locally visible pending jobs,
not a cross-node order; coordinate paired worklists explicitly, and submit
one pair at a time unless the receiver/sender ordering is already assured.

Only one cooperating supervisor holds an inbox's local OS lock. The service
polls locally while idle, commits an immutable private claim file and syncs
the directory before dispatch, then uses the existing bounded worklist
runner. A successful local worklist return publishes a separate result
marker. All claim and result records are local observations, not transport
ACKs, peer import evidence or grant changes. The federation ledger remains
the authority for actual sender recovery budget and receipts. Do not delete,
edit or roll back the envelope, claim or result history. The supervisor emits
aggregate local progress only; keep even these counts private.

A stop request drains the admitted bounded item, and prevents further intake
once observed. Any claimed job without a result blocks the entire inbox on
restart, including newly submitted jobs. A failed or interrupted worklist
is never automatically re-executed. Independently inspect the sender ledger,
quarantine and peer observations; if needed use the existing explicitly
approved recovery commands to reconcile. To retire an uncertain job without
asserting delivery, first independently review the exact local retirement:

```sh
python -m cogcontinuum_federation.cli supervisor-retire-review \
  --inbox /private/recovery-inbox --job EXACT_WORKLIST_APPROVAL
python -m cogcontinuum_federation.cli supervisor-retire \
  --inbox /private/recovery-inbox --job EXACT_WORKLIST_APPROVAL \
  --approved-digest INDEPENDENT_RETIREMENT_APPROVAL
```

Retirement preserves the original claim and marks the job retired, not
completed. It neither cancels an in-flight effect nor changes a grant,
quarantine, ACK or recovery budget. A newly reviewed job may be submitted
only after the operator has resolved or explicitly accepted the uncertainty.
A retired or completed digest cannot be submitted again in that inbox.
Run the retirement commands only while the supervisor is stopped; both use
the same nonblocking local ownership lock. The supervisor exits blocked on
a malformed history, uncertain claim or worklist refusal rather than
skipping it. Configure no automatic process restart; explicit restart after
inspection will skip terminal jobs and wait for new ones. Retain records
privately and plan disk capacity; there is no automatic pruning, disk quota,
database/filesystem rollback defense or cross-host scheduler fencing.

The reference supervisor bounds each scan to 4096 directory entries, including
unrelated names and the ownership file. Before claiming a job it checks that
there is room for two additional persistent entries (claim and result).
Retirement checks for one additional entry. At capacity it refuses new work
before claim or transport and reports a private capacity error; an idle
inbox can still be observed at the limit. Above the limit no partial history
is interpreted, including by retirement and status. Keep spare entries and
physical disk space for atomic publication, including temporary files.
This count is not a byte/inode filesystem quota or an atomic reservation
against concurrent submissions; the trusted owner must control publication.
Stop submission before reaching the limit. If exceeded, stop the supervisor
and inspect the private directory; remove only independently identified
unrelated clutter, never job/claim/result history or the ownership inode.
To reclaim active directory entries without discarding history, stop the
supervisor and pause trusted submissions. Select one terminal job (completed
or explicitly retired, never an unresolved claim) and review its exact
archive operation:

```sh
python -m cogcontinuum_federation.cli supervisor-archive-review \
  --inbox /private/recovery-inbox --job EXACT_WORKLIST_APPROVAL
python -m cogcontinuum_federation.cli supervisor-archive \
  --inbox /private/recovery-inbox --job EXACT_WORKLIST_APPROVAL \
  --approved-digest INDEPENDENT_ARCHIVE_APPROVAL
```

The approval binds the canonical inbox, job digest and exact original
job/claim/result bytes. Under the existing local owner lock, the operation
publishes a private immutable record in `.terminal-history/` and syncs both
directories before removing any active marker. If interrupted, repeat the
same approved archive operation: every remaining marker must match the
durable archive byte-for-byte. An archived job is terminal, including during
partial removal. The supervisor looks up exact active job IDs in the archive
before interpreting them, so an identical resubmission cannot execute and a
conflicting envelope fails closed. No network operation, ACK, budget change
or authorization follows from archival. The archive operation can handle
one exact terminal job even above the active scan limit; it does not
interpret the rest of an overflowing directory.

Preserve the archive directory, every archive record, original referenced
manifests and related ledger/quarantine evidence privately. Back them up
together; never downgrade to code that ignores the archive or rotate to an
empty inbox. Archival reduces active scan entries, not total disk usage.
It does not provide physical disk quotas, archive-wide integrity scanning,
hostile-owner protection or rollback resistance. Do not delete an archive
record to re-enable a previously executed job.

This provides local persistent task intake and graceful process supervision,
not production multi-machine operation or autonomous cognition transfer.

## Local operational snapshot

From the authorized local operator account (not a remote client):

```sh
python -m cogcontinuum_federation.cli status \
  --ledger /private/federation.db --local-public-key NODE_ED25519_PUBLIC_HEX
```

This command opens an existing ledger read-only, checks its identity and
returns counts for active and revoked directional grants, published outbox
events, distinct outbox events with a recorded ACK (`outbox_ack_recorded`),
counts of locally recorded signed peer closures (`peer_closure_recorded`),
distinct channels with a recorded closure transport ACK (`closure_ack_recorded`),
and inbox states (pending, reconcile_required, applied, declined).
An absent peer closure record does not prove the peer is still active.
Pre-revocation ledgers report zero peer closure records without migration.
A recorded closure is a local observation of an accepted signed notice,
not proof of delivery of a particular outgoing notice.
A published event is **not** evidence of delivery. Older ledgers lacking the
receipt table report zero recorded observations without migration; upgrading
through normal ledger initialization creates the table without backfilling
unobserved receipts. A reconciliation count
means an import may already have committed to Core; use the existing
independently approved apply/replay procedure, not automatic decline or retry.
The command does not initialize or migrate databases, read Core, authorize
anything, open a network socket or include event IDs, project IDs, peer
identities, paths, approvals or Passport bodies in its result. The public key
selects the expected ledger identity; it is not an authentication credential.
Run only within the existing private OS-account boundary. Keep even aggregate
counts private unless separately authorized; they disclose activity levels.
SQLite read-only access may require existing or writable WAL index sidecars.
This is a local snapshot of durable ledger observations, not a readiness
check, independently verifiable peer receipt, integrity audit, remote
monitoring endpoint or cross-host health proof.

### Local supervisor observation (POSIX)

Use the existing private OS-account boundary to inspect an inbox while a
supervisor is running or stopped:

```sh
python -m cogcontinuum_federation.cli supervisor-status --inbox /state/private/inbox
```

Use the same canonical absolute owner-only inbox as the supervisor. This
command never creates an inbox or a lock file, never writes markers, opens no
network connection and grants no authority. It reports only aggregate counts:
`pending` (no claim), `unresolved_claims` (claim without a result),
`completed` and `retired` (distinct valid result markers).
An unresolved claim may be an active job, not a crashed job. A pending
marker is not proof that its manifest is authorized or executable.
`entries` and `entry_limit` report the observed directory count and scan
ceiling; reserve headroom for claim/result and temporary publication files.
These counters are private local observations, not storage quota guarantees.
`history_scope: active_directory` makes explicit that completed and retired
counts exclude archived jobs; exact archive lookups prevent replay without
an unbounded archive-wide scan. Do not interpret active counts as lifetime
communication totals.

The ownership field is a separate nonblocking shared-lock observation of
the existing validated local inode: `held_at_probe`, `unheld_at_probe` or
`not_recorded`. The brief probe can contend with a simultaneous exclusive
acquisition; it is not a durable lease, PID check, liveness assertion or
permission to restart or retire a job. The directory scan and probe are not
atomic; concurrent publication may change the answer or yield an unavailable
snapshot. Malformed history or an unsafe lock path fails closed. Do not
automatically retry a transfer based on these observations. Use separately
approved recovery or retirement after inspecting local evidence. Keep these
counts private; they reveal activity levels.

## Isolated container runners

```sh
docker build --target federation -t cogcontinuum:federation .
docker run --rm --network none cogcontinuum:federation --help
docker compose -f deploy/compose.yaml config --quiet
```

`deploy/compose.yaml` defines two non-root runners on an internal network,
independent bind-mounted state, no public ports and read-only root filesystems.
Create `deploy/private/a` and `deploy/private/b` privately (0700) for runtime
UID/GID 10001 and provision each participant's files separately. Review
existing state before changing its ownership or permissions. No state is
provisioned by the compose file. Keys, offers, ledgers and quarantines in these
directories are excluded from Git and Docker build context.

Each runner sees its directory as `/state`: approval digests must bind those
container paths. The configured receiver address is `172.30.0.3` and its
certificate must contain that IP SAN. If the subnet overlaps another network,
choose and review a different private subnet, certificate and offer.

Set the exact reviewed command through a local Compose override, using an
argument array, and run `docker compose up node-b` before `node-a`. For example
the receiver's override `services.node-b.command` is an array beginning
`["receive", "--offer", "/state/offer.json", ...]`, containing all independently
reviewed arguments above. Keep this override in private storage; do not commit
real offers or approval values. The default command prints help and exits;
the containers are intentionally one-shot runners. This bridge is single-host
only. On two physical machines, use their verified private addresses and the
host-installed CLI.

## Private remote commitment admission (trusted host API)

This separate digest-only operation uses the existing `CommitmentCoordinator`
transaction. It is not a Passport transfer, an external action executor, an
automatic handoff protocol or a public API. There must be exactly one
operator-controlled authority database for each commitment domain. Never
copy that database to a writer or promote a disconnected replica. Initialize
a domain on the authority host with `subject_id(public_hex(writer_key))` as
its owner. Existing arbitrary local owner IDs must not be silently remapped.

1. Provision and independently authenticate both TLS leaf pins and the
   writer's Ed25519 public key, using the existing private numeric IPv4 mTLS
   configuration. The authority's certificate must contain its IP SAN.
2. On the writer host, use
   `ownership.make_commit_request(writer_key, domain=..., epoch=...,
   action_id=..., payload_digest=..., host=..., port=...,
   server_cert=..., client_cert=...)`. The result is a bounded canonical
   signed request, not permission to send or execute. Keep the domain and
   digests private; even digests may reveal activity or permit guesses.
   Transfer these exact reviewed bytes to the authority operator only via
   an independently approved private channel. No key transfer is needed.
3. Independently review the exact request, its writer key, destination,
   domain, action and intended effect. The writer uses
   `ownership.prepare_remote_commit(raw, owner_key=...)`; the authority
   operator uses `ownership.prepare_remote_commit(raw, owner_key=...,
   coordinator=authority)` with its actual local coordinator object.
   The two approval digests are distinct; the latter binds the local
   resolved authority file. Computing a digest is not approval.
   Separately, the trusted authority operator must explicitly enroll the
   reviewed writer and TLS leaf pin for the current domain and epoch:
   `authority.authorize_remote(domain, owner_key=writer_public_hex,
   epoch=epoch, client_cert=client_leaf_sha256)`. Neither ownership nor
   an exact request approval implicitly enrolls a remote member.
4. On the authority host explicitly bind/listen on the reviewed endpoint
   and call `ownership.admit_remote_commit(listener, authority, raw,
   owner_key=..., context=server_tls(...), approved_digest=...)`.
   On the writer call `ownership.submit_remote_commit(raw, owner_key=...,
   context=client_tls(...), approved_digest=...)`. Each uses its own
   separately obtained approval. Close the listener after one attempt.
   No background listener, automatic retry or CLI command is added.

The authority verifies the pinned peer, exact signed bytes and approval
before entering the existing transactional owner/epoch and action-ID
checks and the active remote grant for the exact owner, epoch and pinned
client certificate. All checks and the commitment insertion use the same
SQLite write transaction. It returns an ACK for that exact request only
after the transaction commits. `committed` and `already_committed` refer only to the authority's
commitment ledger; neither proves that an external effect occurred.
A host-reviewed local `handoff` on that same authority advances the epoch;
a previously signed request from the old owner cannot commit after it.
A duplicate under the current epoch is idempotent, including a same-action
retry by the successor; a different payload digest for the same action
is rejected.

A timeout, dropped ACK or process failure is an unknown result. A local
SQLite transaction can outlive the network deadline. Reconcile against
the sole authority; an independently reviewed retry of the same exact
request with the current owner may return `already_committed`. Never
retry with a fresh action ID to bypass uncertainty, fall back to a local
authority copy, or infer execution permission from a response. Do not
reuse an earlier approval after changing authority storage or request
bytes. File binding is not rollback protection. External effect fencing, durable client reconciliation,
authority failover and cross-host operational verification remain separate
work. The one-shot trusted host API does not expose arbitrary
model-directed commitments or any memory body.

The transport tests exercise real local TLS sockets, authority reopening,
handoff, stale signed requests, duplicate actions, conflicting payloads,
wrong identity/approval/pin, and a simulated lost ACK after commit.
They use synthetic keys and one local authority, not two independently
deployed production hosts.

### Durable private writer intake and local authority reconciliation (POSIX)

The writer can use the existing persistent supervisor instead of calling
`submit_remote_commit` directly. Use a dedicated, canonical absolute
owner-only inbox (0700) for commitment jobs; do not mix Passport receive
or recovery work in this directory. Keep the request, manifest and all
markers in private storage outside the checkout. Use the existing private
atomic publication and backup procedures above. The authority admits one exact independently approved request using the trusted
host API or the private authority supervisor described below.

For one already signed and independently reviewed request, create an
owner-only `*.commit-work.local.json` manifest (illustrative placeholders,
not credentials or authorization):

```json
{
  "schema": "cogcontinuum/federation/commit-worklist/1",
  "request": "/private/one.commit-request.local.json",
  "owner_key": "WRITER_PUBLIC_KEY_HEX",
  "send_approval": "INDEPENDENT_EXACT_WRITER_APPROVAL"
}
```

Review the exact job (including its destination inbox, signed request
approval, certificate pin, deployment paths and timeout):

```sh
python -m cogcontinuum_federation.cli commit-run-review \
  --inbox /private/commit-inbox --manifest /private/one.commit-work.local.json \
  --ca /private/ca.pem --cert /private/writer.pem --key /private/writer.key --timeout 30
```

After separate approval of the returned digest, publish the same
`supervisor-job/1` envelope as above at
`/private/commit-inbox/APPROVED_DIGEST.job.local.json` with the exact
manifest path. Start the authority's approved one-shot listener before the
writer processes the job. Run the writer:

```sh
python -m cogcontinuum_federation.cli supervise-commit \
  --inbox /private/commit-inbox \
  --ca /private/ca.pem --cert /private/writer.pem --key /private/writer.key --timeout 30
```

The existing supervisor persists the claim before transport and writes its
completion marker only after a verified `committed` or
`already_committed` ACK. This marker is a local observation of commitment
ledger admission, not an external effect receipt. An interrupted or
refused job blocks the inbox even after restart; an exact completed or
archived job is not repeated. No automatic retry or alternate authority is
introduced. The operator must keep all referenced bytes private and
immutable. This is a local responsibility per exact approved job, not a
global retry budget or cross-host lock.

For reconciliation, the authority operator can inspect one signed request
against its existing sole database without initializing or altering it:

```sh
python -m cogcontinuum_federation.cli commit-authority-status \
  --authority /private/authority.db --request /private/one.commit-request.local.json \
  --owner-key WRITER_PUBLIC_KEY_HEX
```

`recorded` means the action ID and payload digest match an existing
commitment (possibly admitted under a different owner/epoch).
`conflict` means the ID is present with a different digest.
`not_observed` means no matching action ID at that snapshot, **not**
proof that an in-flight transaction will not subsequently commit.
`current_owner` is a snapshot comparison with the signed request, not
permission to execute. The observation is private, local and unsigned;
do not send it to a different party without independent approval.
Do not automatically mark an uncertain writer job completed, or retire
it and submit a fresh action ID. Reconcile the same action with the sole
authority and use the existing separately approved retirement only as
a local responsibility disposition; it never asserts success.
The existing authority remains single and operator-controlled.
The read-only status command reports ownership, not remote enrollment
or execution permission. Neither command provides automatic failover,
external-effect fencing or physical multi-host proof.

### Durable private authority intake (POSIX)

Use a separate canonical owner-only inbox on the sole authority host.
Do not mix writer or Passport jobs into this directory. Provision the
existing authority database and initialize its domains through the trusted
host API before starting the supervisor; do not create a replacement
authority when the database is unavailable. The review and runtime
preflight inspect the existing domain and exact action without initializing
or migrating storage.

For each independently reviewed signed request, use a private manifest
with the same filename suffix and these distinct fields (placeholders only):

```json
{
  "schema": "cogcontinuum/federation/commit-admission-worklist/1",
  "request": "/private/one.commit-request.local.json",
  "owner_key": "WRITER_PUBLIC_KEY_HEX",
  "admit_approval": "INDEPENDENT_EXACT_AUTHORITY_APPROVAL"
}
```

The individual approval is the authority-side digest from
`prepare_remote_commit` described above, not the writer approval.
Review the complete authority job before publication:

```sh
python -m cogcontinuum_federation.cli commit-admit-review \
  --inbox /private/authority-inbox --manifest /private/one.commit-work.local.json \
  --authority /private/authority.db \
  --ca /private/ca.pem --cert /private/authority.pem --key /private/authority.key --timeout 30
```

After separate approval of that digest, use the existing private atomic
supervisor-job envelope and the approved digest filename. Run the authority:

```sh
python -m cogcontinuum_federation.cli supervise-commit-authority \
  --inbox /private/authority-inbox --authority /private/authority.db \
  --ca /private/ca.pem --cert /private/authority.pem --key /private/authority.key --timeout 30
```

The existing supervisor claims each exact job durably before opening its
reviewed listener. It emits `listening_for_approved_commitment` without
disclosing the action, owner or endpoint; coordinate the matching writer
job via the separately authorized private operator channel. After an ACK
write completes, it records the local job as completed, closes the socket,
and waits for the next approved job. There is no listener while idle, no
unreviewed remote task intake, and no remote handoff. A completed authority
marker is not proof the writer received the ACK. A stale owner or epoch
is rejected by the live authority transaction even after the listener has
opened. Any refusal, timeout, ACK write error or interrupted claim blocks
further jobs until separate reconciliation. Retain all records and do not
resubmit with a new action ID. SIGTERM is handled at job boundaries; a
waiting listener can remain open until its bounded timeout.

Both supervisors still use local locks and separate private job histories.
The single authority transaction, not those locks, fences commitment
admission. This is digest-only reference admission, not a public API,
a consensus service, external-effect fencing or evidence of remote
production operation. The tests exercise a separate authority CLI process and local
mTLS with multiple approved jobs and handoff after listener opening.

### Remote commitment membership and revocation (trusted authority only)

Only a trusted local operator may call `authorize_remote` or
`revoke_remote(domain, owner_key=writer_public_hex, epoch=epoch,
client_cert=client_leaf_sha256)` on the sole authority after independent
review. This is not a remote or model-facing management endpoint. The
grant binds the current domain, Ed25519 subject, epoch and TLS leaf pin.
Revocation is permanent for that exact tuple; repeated revocation is
safe, and enrollment cannot reopen it. Certificate rotation requires a
separate explicitly reviewed grant and closure of the old pin; handoff
does not automatically enroll the successor. Other independently enrolled
pins are not revoked by closing one pin. To suspend a subject across
every pin, stop its listeners and revoke all of its current grants or
transfer ownership using the existing host-reviewed handoff.

The authority checks the live grant inside the same transaction as owner,
epoch and action identity, even after a listener opens and even before
returning a duplicate acknowledgement. A revoke that commits first
prevents subsequent admission. Revocation does not undo earlier commits,
cancel arbitrary external effects or revoke Passport grants. Local trusted
`commit` retains its existing semantics; it is not a remote fallback.
A missing grant or unknown result still requires separate reconciliation.

**Upgrade boundary:** stop all processes using the authority, preserve the
private database and verify the source version. The trusted operator opens
the existing file with the new `CommitmentCoordinator(path)` constructor
to create the empty grant table transactionally; verify the file exists
first. The supervisor's `open_existing` does not migrate it. Legacy remote
approvals do not create grants, and remote admission without the new table
fails closed. Never run earlier binaries on the upgraded authority: they
do not enforce the new remote grant gate. Do not copy the authority or
restore an old snapshot to bypass revocation. No hostile rollback
protection or cross-host consensus is provided.

### Reconcile an uncertain authority intake without network replay

If an authority supervisor stops after claiming a job, an operator may
reconcile that exact local claim when the sole authority database already
contains the same domain, action ID and payload digest. Stop the supervisor;
use its original inbox, authority, TLS file paths and timeout. The original
worklist and signed request must remain available and unchanged.

```sh
python -m cogcontinuum_federation.cli commit-reconcile-review \
  --inbox /private/authority-inbox --job JOB_APPROVAL_DIGEST \
  --authority /private/authority.db --ca /private/ca.pem \
  --cert /private/authority.pem --key /private/authority.key --timeout 30
```

After independently reviewing the exact observation, repeat with
`commit-reconcile` and `--approved-digest REVIEW_DIGEST`. The operation
takes the existing local owner lock, verifies the original approved
worklist and re-observes the same canonical authority before atomically
publishing a terminal marker. Missing or conflicting records, changed
review data, or insufficient capacity leave the claim unresolved. It
does not connect to the network, submit a commitment, change membership,
or mutate the authority database. A current-owner change between review
and execution requires a fresh review if observed; the observation is a
snapshot, not a lock on subsequent ownership changes.

The new `reconciled_recorded` marker retains the exact request hash,
review digest and observed current-owner flag. This is counted separately
from `completed` (normal ACK path) and `retired` in supervisor status and
uses the existing immutable terminal archive and replay guard. It means
only that a matching action is recorded, possibly by a different owner.
It is not an ACK, proof that this particular request caused the record,
an external-effect receipt, new authorization or independent evidence
of a successful outcome. Do not copy the authority database to another
node to perform this operation. Sender-side independently authenticated
reconciliation remains separate work. Upgrade all processes interpreting
the same private intake history together; earlier code does not recognize
this terminal marker.

### Reconcile an uncertain writer with a signed historical receipt

Do not replay an uncertain writer request or give the writer a copy of the
authority database. A trusted authority operator may instead attest that
the exact action ID and payload digest are already recorded. Provision a
dedicated Ed25519 receipt-signing key privately and independently pin its
public key at the writer for this sole authority. The TLS certificate is
not this signing key. A key included in a received receipt is not a trust
anchor; do not discover or replace the pinned authority key from a receipt.

On the authority host, retain the original signed request, select its
existing sole database and review an exact local receipt export:

```sh
python -m cogcontinuum_federation.cli commit-receipt-review \
  --authority /private/authority.db --request /private/one.commit-request.local.json \
  --owner-key WRITER_PUBLIC_KEY_HEX --authority-key PINNED_AUTHORITY_PUBLIC_KEY_HEX \
  --output /private/one.commit-receipt.local.json
```

After separate review and approval, repeat using `commit-receipt-export`
with `--signing-key /private/receipt-signer.key` (existing private raw
Ed25519 key) and `--approved-digest REVIEW_DIGEST`. Missing or conflicting
records cannot be attested. Export rechecks the exact observation and
publishes a new private file, without writing the authority database.
No automatic transfer occurs. Independent disclosure consent for the
particular receipt and recipient is still required before moving the file
via an approved private channel.

On the writer host, stop its supervisor and retain the original inbox,
manifest, signed request, TLS deployment paths and timeout. Review:

```sh
python -m cogcontinuum_federation.cli writer-reconcile-review \
  --inbox /private/commit-inbox --job JOB_APPROVAL_DIGEST \
  --receipt /private/one.commit-receipt.local.json \
  --authority-key PINNED_AUTHORITY_PUBLIC_KEY_HEX \
  --ca /private/ca.pem --cert /private/writer.pem --key /private/writer.key --timeout 30
```

After independent approval, repeat with `writer-reconcile` and
`--approved-digest REVIEW_DIGEST`. The writer takes the existing owner lock,
checks the original approved worklist, verifies the pinned signature and
exact original request hash, and publishes a distinct `reconciled_receipt`
terminal marker. No network connection or authority access is needed.
Invalid signatures, wrong pins, changed requests or approvals, and
insufficient capacity leave the claim unresolved. The existing history,
archive and duplicate guard recognize the new terminal status; upgrade
all processes sharing the history together. Preserve the original receipt
bytes privately alongside the archived hash, original worklist and
request; the archive does not embed the receipt file.

The signed statement is historical: it attests to a matching ledger record,
not which request caused it, who currently owns the domain, whether a
grant remains active, external execution, or successful outcomes. It is
not an ACK, live authorization or rollback protection. Key provisioning,
rotation and revocation must be independently managed by the trusted
operators. There is no automatic signer trust distribution or remote
receipt service. Keep all real files outside the checkout.

### Fence the bounded Core responsibility inspection at the authority

A commitment or signed historical receipt is **not** live execution permission.
The optional trusted authority-host API `execute_fenced_inspection` joins
the existing Core Action Governor's actual bounded inspection to the sole
federation authority. It does not add an external tool executor or an MCP
tool. Keep one operator-controlled authority database and one canonical
Core store for the selected project; do not run this on independent
replicas of the protected store.

1. On the authority host, compile the existing Core action context and
   prepare and independently review an `inspect / responsibility` proposal
   with empty arguments. The trusted host pins the actual Core store,
   project, responsibility domain, source revision and reviewed digest.
2. Prepare the ordinary signed remote commitment with both
   `action_id` and `payload_digest` equal to that exact proposal digest.
   Transfer only approved digest-only request bytes, with explicit
   independent disclosure consent. Use the existing writer and authority
   intake and membership approval workflow to record it. Do not transfer
   the private proposal or its context automatically.
3. Separately approve the actual execution, pin the exact signed request's
   SHA-256 and the independently provisioned writer public key. On the
   trusted authority host call:

```python
from cogcontinuum_federation.ownership import execute_fenced_inspection

result = execute_fenced_inspection(
    authority, core_store, reviewed_proposal, signed_request_bytes,
    owner_key=pinned_writer_public_key,
    authorized_domain=reviewed_domain,
    approved_request_sha256=reviewed_request_sha256,
    reviewed_digest=reviewed_proposal_digest,
    authorized_project_id=reviewed_project_id,
    current_source_revision=host_attested_source_revision,
)
```

All variables above are private host-selected inputs, not model authority.
The request is signature-checked and matched to the exact proposal digest.
Inside the sole authority's SQLite write transaction, the API checks
current owner and epoch, live certificate-specific grant, and an existing
matching commitment recorded by that same owner and epoch. A successor's
duplicate acknowledgement for a previous owner's record is not permission
to execute it. The authority write lock remains held while the unchanged
Core governor revalidates current context, claims the proposal and writes
the actual bounded local observation and terminal claim atomically in the
separate Core file. Handoff and revocation must serialize behind this
operation. Do not hold a Core write transaction while acquiring the
authority lock; the lock order is authority then Core. Keep the
operation short. The Core and authority files must be distinct.

A stale proposal, absent or conflicting commitment, wrong pin, revoked
grant or old owner fails closed. A crash after Core's commit may leave the
caller uncertain; use the existing `read_local_inspection` on that same
private Core store to recover its original observation. Never repeat
execution to obtain a receipt or treat an absent receipt during possible
in-flight execution as proof of no effect. The consumed Core proposal
cannot execute twice in that store. The federation transaction does not
mutate the authority record during execution; this is not a cross-database
atomic commit protocol.

This slice only executes the existing local responsibility inspection.
Its receipt is a local database observation, not independent outcome
evidence, a Git observation, or a signed external result. The trusted
operator must route protected actions exclusively through the fenced
entry point; direct Core and generic commitment APIs remain local
reference contracts, not access-control barriers to a hostile host.
No generic callback, shell, HTTP request, provider call or other external
effect is enabled. Arbitrary downstream resources must themselves
enforce fencing and durable action identities before they can be admitted;
the same proposal digest does not deduplicate different logical proposals
or separate stores. Database rollback, automatic failover, cross-host
execution and real-model behavior remain unverified.

## Acceptance and remaining production work

| Stage | Required evidence |
| --- | --- |
| Implemented | Source SHA, preserved cognition contracts, scoped transport CLI and independent runner configuration |
| Locally verified | Two independent CLI processes, real mTLS socket, exact quarantine bytes, separate approved import, durable reopen and duplicate-safe application |
| Remotely wired | Two operator-controlled hosts, verified identities/certificates, private firewall rules, independent volumes and backup/restore procedure |
| Operationally verified | Source/config versions on each host, send/receive/import receipts, process restart, grant revocation and interrupted-delivery reconciliation |
| Outcome verified | Held-out cross-provider tasks against a single-node baseline, measured continuity/correctness/privacy/cost/latency |

Run `python -m pytest extensions/federation/tests/test_transport.py` for actual
CLI process integration with fresh fictional certificates and databases. It
proves local process/socket behavior only. The wider federation suite covers
conflicts, revocation, causal order and fenced commitment ownership. Synthetic
test approvals do not authorize disclosure of real memories.

After initial explicit coordinator provisioning, operational authority
transactions open the existing canonical database without SQLite create
permission. A missing authority file fails closed, including disappearance
between the file check and SQLite open. Preserve the original volume and
reconcile with the operator; do not initialize a fresh authority in response
to a missing file. This is not protection against replacing or rolling back
an existing authority database.

Federation membership, Passport event and transport recovery operations
likewise require the existing node ledger and check its local subject
inside each transaction. Operational CLI reopen paths use
`FederationLedger(..., create=False)`: an absent file cannot be
provisioned, even if it disappears after the private-file check, and a
different subject is rejected before schema changes. A trusted operator
may still explicitly provision or migrate a ledger through the existing
constructor; the existing-only constructor allows migrations of a
matching ledger. Preserve original volumes and reconcile before restoring.
This is not detection of rollback or replacement by a copy with the same
subject, or protection against a hostile local filesystem.

Physical multi-host deployment and ongoing public federation are not asserted.
Sustained sessions, quotas, monitoring, independent identity verification,
automated revocation delivery and confirmation, partition/failover evaluation and external-effect fencing
remain before an untrusted public service. Keep one authoritative writer per
commitment domain; use a proven consensus-backed coordinator if automatic
failover becomes a requirement. The reference coordinator is not consensus.



### Offline authority recovery checkpoint (trusted operator)

Before taking a recovery checkpoint, stop **all** writers and authority
supervisors, disable their restart policies and retain the sole authority
under exclusive operator control. Create a consistent SQLite backup using
the backup procedure above. On the stopped original and its backup, run:

```sh
python -m cogcontinuum_federation.cli commit-checkpoint --authority /private/authority.db
```

The command returns a private digest of one read-only logical snapshot:
schema, ownership including epochs, every commitment, and all remote
grants including revoked grants. It does not emit record bodies or keys.
Independently retain the latest digest and its backup identity in an
operator-controlled, access-restricted location outside the database and
its recovery failure domain. Never publish the digest or derive the
expected value from the candidate being recovered.

With every authority process still stopped, verify the candidate against
the independently retained digest (same checkpoint schema/version):

```sh
python -m cogcontinuum_federation.cli commit-checkpoint-verify \
  --authority /private/recovery-candidate.db --expected-digest EXPECTED_HEX
```

A mismatch or unavailable checkpoint is a stop condition, not permission
to reinitialize or reauthorize. The comparison rejects both older and newer
logical state; a match proves only equality to the selected checkpoint.
Independently reconcile all later known commitments, revocations, handoffs,
and external effects before any restart. If the latest checkpoint is not
known to include all changes, do not treat a match as permission to resume.
Protect the verified candidate from replacement until recovery is complete.

This offline check is not automatically enforced on each live authority
transaction, does not provision an independent anchor, and cannot detect
rollback of both the database and the trusted digest, changes after the
last checkpoint, or a hostile operator. It is not a failover or recovery
authorization protocol and does not cover Core or federation-node stores.
The CLI is an operator recovery aid; independent anchor durability and
physical multi-host recovery evidence remain outstanding.


### Optional guarded authority transactions (trusted-host API; no deployed anchor)

For the sole authority, an independently provisioned durable anchor may be
injected into `CommitmentCoordinator.open_existing(path, anchor=anchor)`.
This is a host integration contract, not an anchor service or a new CLI
deployment profile. The anchor must provide a linearizable `read()` returning
the current checkpoint digest and a linearizable, durable
`compare_and_set(old_digest, new_digest)` returning exactly True on success.
The host must independently establish its initial checkpoint, protect its
credentials and failure domain, prevent unguarded authority access, and
ensure there is only one authority database/writer deployment. Never
bootstrap or reset the anchor from a suspect restored database.

All coordinator mutations (initializing a domain, handoff, remote grant,
revocation and commitment admission) use the same SQLite write transaction.
They compare the prior logical state with the anchor before operating,
then advance the anchor by CAS before local COMMIT. ACK/return occurs only
after both succeed. Anchor read errors, mismatches, rejected CAS or lost
replies fail closed. If the anchor advanced but the SQLite transaction did
not commit, the next guarded operation rejects the mismatch. Do not rewind
the anchor or blindly retry; preserve both states, stop the authority and
independently reconcile the exact intended transition and durable evidence.

The existing unguarded CLI and constructor remain available for legacy
local reference deployments; they must not be used against an authority
whose operator selected guarded mode. The guarded host API does not yet
admit the bounded Core inspection: downstream execution needs a separate
fencing/receipt contract, not a CAS performed after a possible effect.
Historical read-only observation/receipt APIs are not online freshness
checks. The current implementation hashes the complete logical state
twice per guarded transaction; benchmark ledger growth and anchor latency
before production. No automatic recovery, consensus, distributed lock,
hostile-operator defense or external-effect atomicity is claimed.

The in-memory test adapter only exercises the protocol and failure paths.
An independently administered anchor implementation, authenticated
transport, credential provisioning, deployment wiring, forced-crash and
physical cross-host acceptance remain outstanding.


### Optional checkpoint-bound live admission

For a bounded, individually reviewed commitment, the trusted operator may
pin an independently retained current authority digest to the admission.
Use `CommitmentCoordinator.open_existing(path, expected_checkpoint=digest)`
when calculating the individual server approval with `prepare_remote_commit`,
and include the same `expected_checkpoint` (64 lowercase hex characters)
in the existing private commitment-admission worklist. Review it with
`commit-admit-review --require-checkpoint` and run the existing
`supervise-commit-authority --require-checkpoint` with the usual private
arguments. This mode rejects worklists that omit the checkpoint. The
checkpoint is sensitive metadata; retain it and the worklist privately.
Never compute the expected value from an untrusted recovery candidate.

The coordinator compares the existing logical checkpoint under its
`BEGIN IMMEDIATE` transaction, before checking or changing authority,
including for guarded host handoff, grants, revocation, commitment and
Core fenced inspection. This closes the gap between a separate offline
verification and these guarded operations. The original unguarded host
and CLI contracts remain available for existing deployments; all writers
must use the guarded contract if relying on it. No new remote disclosure,
listener, storage service or authorization is implied.

Any logical state change invalidates the previous checkpoint for later
operations; the host must independently retain and review a new current
checkpoint for each subsequent state-changing job. There is no automatic
refresh, retry or bypass. A mismatch after a supervisor claim leaves the
job unresolved; use existing independently approved reconciliation or
retirement. Historical reconciliation intentionally does not require the
current database to equal the old admission checkpoint.

Select either this exact pre-state guard or the online anchor API above;
combining the two modes is rejected. The online anchor's restrictions on
Core execution remain unchanged.

This is an opt-in exact pre-state guard, **not** a continuously updated
independent monotonic anchor or a distributed transaction protocol.
Hashing the complete logical ledger on each guarded transaction costs
time proportional to ledger size and holds the write lock. Do not use
it as a high-throughput or automatic failover mechanism. It cannot
detect rollback of the independent checkpoint, distinguish two identical
database copies, or guard an unguarded writer. Independently durable
anchor advancement, cross-host exclusive admission, crash recovery of
anchor transitions and physical multi-host acceptance remain outstanding.


### Optional independently administered etcd anchor (trusted-host integration)

The federation extension provides `EtcdAuthorityAnchor` for an existing
etcd v3 JSON gateway using `/v3/kv/range` (linearizable) and `/v3/kv/txn`
(value CAS). See the [etcd gateway contract](https://etcd.io/docs/v3.6/dev-guide/api_grpc_gateway/).
No additional Python package, cluster, paid resource, credential or listener
is provisioned by CogContinuum.

With all authority writers stopped, an independent anchor administrator
must establish the latest trusted authority checkpoint and provision one
**existing, nonleased** key `/cogcontinuum/authority/1/<anchor-id>`, where
the ID is a distinct 64-character lowercase hexadecimal identifier, and the
value is the ASCII 64-character checkpoint digest (not pre-base64-encoded).
Never initialize or overwrite that key from a recovery candidate. The
administrator must retain independent state and control cluster backups,
prevent rollback or replacement, and use a separate recovery failure domain.
Provision a dedicated authenticated etcd principal scoped to read/write only
that exact key, not cluster administration. The gateway does not support
TLS common-name user authentication. In etcd 3.5.16 the authenticated JSON
gateway rejects a client leaf containing any nonempty Subject Common Name
with HTTP 400 when client-certificate authentication is enabled. Provision
a dedicated CA-signed client leaf without a CN (for example, with an
Organization subject attribute and clientAuth EKU); retain certificate
verification and explicit scoped etcd token authentication. Do not reuse a
CN-bearing node certificate or disable mTLS or RBAC to bypass this guard.
The server leaf still needs the approved IP SAN and independent pin. In
etcd 3.5.16 the embedded JSON gateway also dials its own gRPC listener
using the server TLS configuration. For this configuration provision a
dedicated server leaf with both serverAuth and clientAuth EKUs and no CN;
keep the server private key on that etcd host, not on the CogContinuum
client. This preserves mTLS on the internal hop as well as the external
hop. See the v3.5.16 [gateway access controller](https://github.com/etcd-io/etcd/blob/v3.5.16/server/embed/serve.go)
and [grpcGatewayDial](https://github.com/etcd-io/etcd/blob/v3.5.16/server/embed/etcd.go).
The trusted host receives a short-lived token via its private secret
mechanism; the adapter neither obtains nor refreshes credentials.

Only after independent approval of the exact destination, key and digest
disclosure, use the existing guarded coordinator API:

```python
from cogcontinuum_federation.anchor import EtcdAuthorityAnchor
from cogcontinuum_federation.ownership import CommitmentCoordinator
from cogcontinuum_federation.transport import client_tls

anchor = EtcdAuthorityAnchor(
    host=APPROVED_PRIVATE_IPV4, port=APPROVED_PORT,
    server_cert=INDEPENDENT_SERVER_LEAF_SHA256,
    context=client_tls(ca_file=PRIVATE_CA, cert_file=PRIVATE_CLIENT_CERT,
                       key_file=PRIVATE_CLIENT_KEY),
    cluster_id=INDEPENDENT_DECIMAL_CLUSTER_ID,
    anchor_id=APPROVED_ANCHOR_HEX, token=PRIVATE_ETCD_AUTH_TOKEN,
)
authority = CommitmentCoordinator.open_existing(PRIVATE_AUTHORITY_PATH,
                                                anchor=anchor)
```

All uppercase names are trusted-host inputs, not values to publish or
automatically derive. Only the key and checkpoint digest travel over this
channel; they are still private metadata. Numeric loopback/RFC1918 IPv4,
CA/IP-SAN verification, server leaf pin, explicit token and cluster identity
checks are required. Pin and provision the actual intended cluster endpoint:
cluster identity is checked on responses and is not itself a server-side
precondition for a write. No proxy, redirect, automatic retry, key creation,
unconditional put, delete or fallback is used. The socket inactivity timeout
is bounded; this is not a hard wall-clock deadline. Keep the TLS context,
keys and credentials under exclusive trusted host control. Fail closed on
expired tokens, missing keys, wrong identity, failed CAS or uncertain replies;
never use an unguarded coordinator to resume. If the remote CAS succeeds but
the response or local SQLite COMMIT fails, the original fail-closed recovery
contract above applies. Do not roll back the anchor to regain availability.

This is an optional host API and CLI adapter, not an automatic recovery
protocol. The loopback TLS regression uses a synthetic HTTP responder rather
than an actual etcd service; independently provisioned etcd interoperability,
cluster durability and physical multi-host failure injection must be verified
before relying on it in production. External effects remain excluded from
the anchored coordinator. The operator must prevent all unguarded writes.


### Optional online-anchored authority CLI

For a trusted operator using an independently provisioned anchor, pass
`--anchor-config /private/anchor-config.json` to `commit-admit-review`,
`supervise-commit-authority`, `commit-reconcile-review` and
`commit-reconcile`. Do not combine this mode with `--require-checkpoint`
or a manifest containing `expected_checkpoint`. Legacy unanchored commands
remain available for isolated local deployments; the trusted host must
prevent all unguarded mutations and historical receipt exports where live
freshness is required.

The configuration is a private regular JSON file, with exactly these keys:
`host` (numeric private IPv4), `port` (integer), `server_cert` (hex leaf
certificate digest), `cluster_id` (decimal string), `anchor_id` (hex ID),
`timeout` (integer seconds, 1–30), and absolute local paths `ca`, `cert`,
`key`, `token_file`. Store only the exact ASCII token bytes (no trailing
newline) in a separate private regular file. Keep all credential material
and the enclosing directories under trusted operator control. Do not put
credentials or real configuration into a worklist, logs or the repository.

Calculate the exact individual authority approval using
`prepare_remote_commit(raw, owner_key=..., coordinator=authority)` with
the anchored coordinator from the preceding example. The review now
binds the adapter destination, server leaf pin, cluster, key and timeout,
without including the token. An anchored approval cannot be reused for
another anchor or the unanchored coordinator. Obtain independent
authorization for the reviewed destination and digest disclosure. Use
the ordinary admission manifest, review it with the same anchor config,
obtain the separate worklist approval, and run the authority supervisor
with that config. Review is local and performs no gateway requests.

An uncertain claimed job retains its original anchor-bound approval.
Reconciliation review is an offline observation only. After independent
reconciliation approval, the command validates the same local read
snapshot against the online anchor before recording reconciliation.
Unavailable or mismatched anchors or changed observations leave the claim
unresolved; no CAS, replay or execution occurs. This is a point-in-time
observation, not a new authority lease, automatic repair or evidence of an
external effect. Do not remove anchor configuration to resume service.

The synthetic gateway regression exercises CLI configuration, approval
binding, signed admission and read-only reconciliation. Real etcd
interoperability, independent failure domains, trusted recovery from an
anchor-ahead state and physical cross-host acceptance remain outstanding.


### Real etcd protocol acceptance (isolated test only)

The existing federation CI job on Python 3.12 downloads the runner's
Ubuntu etcd server/client packages, extracts binaries without installing a
system service, reports their versions, and explicitly runs the real
gateway test. To reproduce on a disposable host with compatible etcd v3
and etcdctl already on PATH:

```sh
COGCONTINUUM_TEST_REAL_ETCD=1 python -m pytest -v \
  extensions/federation/tests/test_transport.py::test_real_etcd_anchor_gateway_persistence
```

This test starts a fresh loopback-only single-member etcd subprocess with
a fictional temporary CA, a CN-free clientAuth leaf, a CN-free server leaf
with serverAuth and clientAuth EKUs, and a separate temporary data directory. The other federation TLS fixtures retain their
original CN-bearing certificates. It explicitly provisions one test digest and a scoped
read/write user; the production adapter never provisions either. It uses
the real authenticated JSON gateway, checks denial without a client
certificate or with a wrong token, denial of reading and writing another
existing key, stale CAS rejection, coordinator commit, abrupt process
death, fail-closed writes during outage, and durable reopen with a new
token. An artificially advanced anchor must also block further authority
writes. It neither connects to a configured production endpoint nor uses
private memories. The opt-in test fails if either binary is absent;
ordinary development runs without the opt-in skip that test.

A passing run establishes only local real-server interoperability for the
reported package version and single-member crash/reopen behavior. It does
not establish independently administered storage, cross-machine operation,
multi-member quorum behavior, repair of an anchor-ahead state, or any
real-model outcome. Use the precise CI run and source SHA as evidence;
do not infer success from the presence of this test or its configuration.


### Recover one anchor-ahead claimed remote commitment (trusted stopped authority)

For the narrow case of a durably claimed, individually approved signed
remote commitment whose etcd CAS succeeded but local SQLite COMMIT did not,
the original supervisor claim and exact private request are the retained
intent. Do not create a new claim, edit the manifest, change the approved
anchor identity, or reuse this procedure for initialization, grants,
revocation, handoff, local-only commits or external effects.

Stop all authority writers and supervisors, disable automatic restarts,
retain the original private inbox, manifest, request and configuration,
and preserve independent backups of both stores. Keep the sole authority
and independent anchor under exclusive trusted administration throughout
review and recovery. Never reset the anchor or authorize another writer.

Use the same authority, inbox, CA/cert/key, timeout, anchor configuration
and job identifier as the original admission:

```sh
python -m cogcontinuum_federation.cli commit-reconcile-review \
  --inbox /private/inbox --job ORIGINAL_JOB_HEX \
  --authority /private/authority.db --ca /private/ca.pem \
  --cert /private/server.pem --key /private/server.key \
  --anchor-config /private/anchor-config.json --recover-anchor-ahead
```

The offline review takes the existing SQLite write lock, rehearses the
original fenced, grant-checked insertion under a savepoint, computes exact
predecessor and successor digests, then rolls back the candidate. It sends
nothing over the network and does not persist the candidate. The returned
private plan binds the original claim and admission approval to both state
digests. It is not evidence that the CAS succeeded or consent to recover.

After independent review and approval of that exact plan, run
`commit-reconcile` with the same arguments and
`--approved-digest INDEPENDENTLY_APPROVED_RECOVERY_HEX`.
Under the same SQLite write lock the command recalculates the plan and
requires a linearizable read of the original anchor to return **the exact
successor**, not the predecessor or an unrelated later state. Only then does
it commit the local insertion. It never issues a CAS during recovery, never
replays the network admission or an external effect, and publishes only a
local `reconciled_recorded` marker, not a transport ACK or execution lease.

An incorrect approval, changed local state, revoked grant, stale epoch,
conflicting action, missing claim, unavailable anchor or different successor
leaves the candidate uncommitted. If local COMMIT succeeded but publishing
the marker failed, use ordinary independently approved
`commit-reconcile-review` / `commit-reconcile` without
`--recover-anchor-ahead` to observe and reconcile the already recorded row.
Do not resubmit the original operation. Do not resume writers until the
operator has verified state agreement and resolved any remaining claims.

This is a bounded repair for a single missing signed remote insertion, not
general distributed transaction recovery. Other mutations, multiple missing
transactions, lost/tampered intent, concurrent independent authority writers,
and anchor rollback require separate trusted recovery. The existing CI
exercises synthetic claimed-job recovery and an injected client failure
following actual etcd CAS; neither is a physical multi-host failover test.
