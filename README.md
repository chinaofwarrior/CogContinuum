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
Imports are transactional; existing export files are never overwritten.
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
