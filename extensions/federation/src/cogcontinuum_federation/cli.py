"""Explicit one-shot deployment entry point for the existing transport.

Review commands do not grant consent. Transfer commands require independently
approved digests and never import, authorize peers, or create signing keys.
"""
import argparse
from contextlib import contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import signal
import socket
import sqlite3
import stat
from time import sleep

from .anchor import EtcdAuthorityAnchor
from .identity import hex_value, load_private
from .ledger import FederationLedger
from .ownership import (CommitmentCoordinator, _verify_commit_request, admit_remote_commit,
                        observe_remote_commit, prepare_remote_commit, submit_remote_commit,
                        prepare_commit_receipt, issue_commit_receipt, verify_commit_receipt,
                        authority_checkpoint, verify_authority_checkpoint,
                        _recover_anchored_commit)
from .protocol import canonical, decode, digest
from .transport import (
    CLOSURE_SCHEMA, _OwnerBusy, _local_owner, _offer, _output, _read_private, certificate_digest, client_tls, prepare_receive, prepare_send, receive_once,
    prepare_recovery, prepare_recovery_attempt, send_once, server_tls,
)


def _read_offer(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Bounded transfer offer required")
    return _offer(decode(raw))


def _emit(value):
    print(canonical(value).decode("utf-8"), flush=True)


def parser():
    root = argparse.ArgumentParser(
        description="CogContinuum private-network transport. No automatic import.")
    commands = root.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="Local private-ledger counters only")
    status.add_argument("--ledger", required=True, help="Existing private ledger")
    status.add_argument("--local-public-key", required=True)
    offer_status = commands.add_parser("offer-status", help="Local observation for one exact private offer")
    offer_status.add_argument("--ledger", required=True)
    offer_status.add_argument("--local-public-key", required=True)
    offer_status.add_argument("--offer", required=True, help="Retained exact private offer JSON")
    for name in ("recovery-review", "recovery-create", "recovery-status", "recovery-stop"):
        cmd = commands.add_parser(name, help="Private exact-offer recovery plan; no network")
        cmd.add_argument("--ledger", required=True)
        cmd.add_argument("--local-public-key", required=True)
        cmd.add_argument("--offer", required=True)
        if name in ("recovery-review", "recovery-create"):
            cmd.add_argument("--max-attempts", type=int, choices=range(1, 6), required=True)
        if name == "recovery-create":
            cmd.add_argument("--approved-digest", required=True)
    for name in ("recovery-run-review", "recovery-run"):
        cmd = commands.add_parser(name, help="Bounded, individually approved recovery worklist")
        for arg in ("ledger", "local-public-key", "manifest", "ca", "cert", "key"):
            cmd.add_argument("--" + arg, required=True)
        cmd.add_argument("--timeout", type=int, choices=range(1, 121), default=30)
        if name == "recovery-run":
            cmd.add_argument("--approved-digest", required=True)
    for name in ("receive-run-review", "receive-run"):
        cmd = commands.add_parser(name, help="Bounded ordered private receive session")
        for arg in ("manifest", "ca", "cert", "key"):
            cmd.add_argument("--" + arg, required=True)
        cmd.add_argument("--timeout", type=int, choices=range(1, 121), default=30)
        if name == "receive-run":
            cmd.add_argument("--approved-digest", required=True)
    for name in ("supervise-recovery", "supervise-receive", "supervise-commit", "supervise-commit-authority"):
        cmd = commands.add_parser(name, help="Private local approved-worklist intake")
        for arg in ("inbox", "ca", "cert", "key"):
            cmd.add_argument("--" + arg, required=True)
        if name == "supervise-recovery":
            cmd.add_argument("--ledger", required=True)
            cmd.add_argument("--local-public-key", required=True)
        if name == "supervise-commit-authority":
            cmd.add_argument("--authority", required=True)
            guard = cmd.add_mutually_exclusive_group()
            guard.add_argument("--require-checkpoint", action="store_true",
                               help="Reject jobs without an independently retained authority checkpoint")
            guard.add_argument("--anchor-config", help="Require online anchor from private trusted configuration")
        cmd.add_argument("--timeout", type=int, choices=range(1, 121), default=30)
    commit_review = commands.add_parser("commit-run-review", help="Review one exact private commitment job; no network")
    for arg in ("inbox", "manifest", "ca", "cert", "key"):
        commit_review.add_argument("--" + arg, required=True)
    commit_review.add_argument("--timeout", type=int, choices=range(1, 121), default=30)
    authority_review = commands.add_parser("commit-admit-review", help="Review one exact private authority job; no network")
    for arg in ("inbox", "manifest", "authority", "ca", "cert", "key"):
        authority_review.add_argument("--" + arg, required=True)
    authority_review.add_argument("--timeout", type=int, choices=range(1, 121), default=30)
    guard = authority_review.add_mutually_exclusive_group()
    guard.add_argument("--require-checkpoint", action="store_true")
    guard.add_argument("--anchor-config", help="Review private online anchor configuration without connecting")
    commit_status = commands.add_parser("commit-authority-status", help="Read exact action at the local sole authority")
    for arg in ("authority", "request", "owner-key"):
        commit_status.add_argument("--" + arg, required=True)
    checkpoint = commands.add_parser("commit-checkpoint", help="Observe stopped authority digest; private metadata")
    checkpoint.add_argument("--authority", required=True)
    verify_checkpoint = commands.add_parser("commit-checkpoint-verify", help="Compare recovery candidate with independent digest")
    verify_checkpoint.add_argument("--authority", required=True)
    verify_checkpoint.add_argument("--expected-digest", required=True)
    for name in ("commit-reconcile-review", "commit-reconcile"):
        cmd = commands.add_parser(name, help="Reconcile one claimed authority job against its sole local ledger")
        for arg in ("inbox", "job", "authority", "ca", "cert", "key"):
            cmd.add_argument("--" + arg, required=True)
        cmd.add_argument("--timeout", type=int, choices=range(1, 121), default=30)
        cmd.add_argument("--anchor-config", help="Require original online anchor for reconciliation")
        cmd.add_argument("--recover-anchor-ahead", action="store_true",
                         help="Recover one exact missing claimed commitment; all authority writers must be stopped")
        if name == "commit-reconcile":
            cmd.add_argument("--approved-digest", required=True)
    for name in ("commit-receipt-review", "commit-receipt-export"):
        cmd = commands.add_parser(name, help="Local historical record attestation; no network")
        for arg in ("authority", "request", "owner-key", "authority-key", "output"):
            cmd.add_argument("--" + arg, required=True)
        if name == "commit-receipt-export":
            cmd.add_argument("--signing-key", required=True)
            cmd.add_argument("--approved-digest", required=True)
    for name in ("writer-reconcile-review", "writer-reconcile"):
        cmd = commands.add_parser(name, help="Resolve a claimed writer job from an authenticated record receipt")
        for arg in ("inbox", "job", "receipt", "authority-key", "ca", "cert", "key"):
            cmd.add_argument("--" + arg, required=True)
        cmd.add_argument("--timeout", type=int, choices=range(1, 121), default=30)
        if name == "writer-reconcile":
            cmd.add_argument("--approved-digest", required=True)
    supervisor_status = commands.add_parser("supervisor-status", help="Private local intake history observation; no network")
    supervisor_status.add_argument("--inbox", required=True)
    for name in ("supervisor-archive-review", "supervisor-archive"):
        cmd = commands.add_parser(name, help="Preserve one terminal job in private archive; no network")
        cmd.add_argument("--inbox", required=True)
        cmd.add_argument("--job", required=True)
        if name == "supervisor-archive":
            cmd.add_argument("--approved-digest", required=True)
    for name in ("supervisor-retire-review", "supervisor-retire"):
        cmd = commands.add_parser(name, help="Explicitly retire an uncertain local job; no network")
        cmd.add_argument("--inbox", required=True)
        cmd.add_argument("--job", required=True, help="Exact worklist approval digest")
        if name == "supervisor-retire":
            cmd.add_argument("--approved-digest", required=True)
    for name in ("revocation-export-review", "revocation-export",
                 "revocation-accept-review", "revocation-accept"):
        cmd = commands.add_parser(name, help="Local signed closure notice; no network")
        cmd.add_argument("--ledger", required=True)
        cmd.add_argument("--local-public-key", required=True)
        if name.startswith("revocation-export"):
            cmd.add_argument("--channel", required=True)
            cmd.add_argument("--output", required=True, help="New private notice file")
            if not name.endswith("review"):
                cmd.add_argument("--signing-key", required=True, help="Existing private raw Ed25519 key file")
        else:
            cmd.add_argument("--notice", required=True, help="Existing private signed notice file")
        if not name.endswith("review"):
            cmd.add_argument("--approved-digest", required=True)
    for name in ("send-review", "receive-review", "send", "receive"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--offer", required=True, help="Local, independently reviewed offer JSON")
        if name.startswith("receive"):
            cmd.add_argument("--output", required=True, help="Private quarantine file")
            cmd.add_argument("--recover-existing", action="store_true",
                             help="Explicitly review/re-acknowledge exact existing bytes; no overwrite")
        if name in ("send-review", "send"):
            cmd.add_argument("--recovery-attempt", type=int, choices=range(1, 6))
        if name == "send":
            cmd.add_argument("--recovery-approval", help="Independently approved exact recovery ordinal")
        if name.endswith("review"):
            continue
        cmd.add_argument("--approved-digest", required=True,
                         help="Independently approved transport review digest")
        for material in ("ca", "cert", "key"):
            cmd.add_argument("--" + material, required=True, help="Provisioned TLS PEM file")
        cmd.add_argument("--timeout", type=int, choices=range(1, 121), default=30,
                         metavar="1..120")
        if name == "send":
            cmd.add_argument("--ledger", required=True, help="Existing private source ledger")
            cmd.add_argument("--local-public-key", required=True)
            source = cmd.add_mutually_exclusive_group(required=True)
            source.add_argument("--outbound-approval",
                                help="Original exact Passport outbox export approval")
            source.add_argument("--notice", help="Existing private signed terminal closure file")
    return root


def _revocation(args):
    # No implicit ledger creation or symlink following at the operator boundary.
    import stat
    if not stat.S_ISREG(Path(args.ledger).lstat().st_mode):
        raise ValueError("Existing regular ledger required")
    ledger = FederationLedger(args.ledger, args.local_public_key, create=False)
    if args.command.startswith("revocation-export"):
        output = _output(args.output)
        review = ledger.prepare_revocation_export(args.channel)
        approval = digest(["cogcontinuum/revocation-file-export/1",
                           review["approval"], str(output)])
        if args.command.endswith("review"):
            return {"status": "review_only", "payload": review["payload"],
                    "output": str(output), "approval": approval}
        if not hmac.compare_digest(args.approved_digest, approval):
            raise ValueError("Unapproved revocation file export")
        key = load_private(_read_private(Path(args.signing_key), 32))
        raw = ledger.export_revocation(key, args.channel, approved_digest=review["approval"])
        from memory_server.passport_cli import _write_new
        _write_new(output, raw)
        return {"status": "revocation_file_published"}
    raw = _read_private(Path(args.notice), 2048)
    review = ledger.prepare_remote_revocation(raw)
    if args.command.endswith("review"):
        return {"status": "review_only", **review}
    if not hmac.compare_digest(args.approved_digest, review["approval"]):
        raise ValueError("Unapproved remote revocation")
    ledger.accept_remote_revocation(raw, approved_digest=args.approved_digest)
    return {"status": "peer_closure_recorded"}


def _recovery(args):
    import stat
    if not stat.S_ISREG(Path(args.ledger).lstat().st_mode):
        raise ValueError("Existing regular ledger required")
    offer = _offer(decode(_read_private(Path(args.offer), 16384)))
    if args.command == "recovery-status":
        return FederationLedger.local_recovery_status(args.ledger, args.local_public_key, offer)
    if args.command == "recovery-review":
        observed = FederationLedger.local_offer_status(args.ledger, args.local_public_key, offer)
        return {"status": "review_only", "offer": offer, "observation": observed,
                "max_attempts": args.max_attempts,
                "approval": prepare_recovery(offer, args.max_attempts)}
    ledger = FederationLedger(args.ledger, args.local_public_key, create=False)
    if args.command == "recovery-stop":
        return ledger.stop_recovery(offer)
    return ledger.create_recovery(offer, max_attempts=args.max_attempts,
                                  approved_digest=args.approved_digest)


def _recovery_worklist(args):
    """A finite private worklist; the existing ledger is the only progress authority."""
    manifest = decode(_read_private(Path(args.manifest), 65536))
    if (type(manifest) is not dict or set(manifest) != {"schema", "items"}
            or manifest["schema"] != "cogcontinuum/federation/recovery-worklist/1"
            or type(manifest["items"]) is not list or not 1 <= len(manifest["items"]) <= 16):
        raise ValueError("Invalid bounded recovery worklist")
    fields = {"offer", "attempt", "send_approval", "recovery_approval",
              "outbound_approval", "notice"}
    seen = set()
    local_key = hex_value(args.local_public_key)
    for item in manifest["items"]:
        if type(item) is not dict or set(item) != fields:
            raise ValueError("Invalid recovery worklist entry")
        offer = _offer(item["offer"])
        commitment = prepare_send(offer)
        if commitment in seen or offer["origin_key"] != local_key:
            raise ValueError("Duplicate offer or wrong local origin")
        seen.add(commitment)
        if (item["send_approval"] != commitment
                or item["recovery_approval"] != prepare_recovery_attempt(offer, item["attempt"])):
            raise ValueError("Exact individual approvals required")
        if offer["schema"] == CLOSURE_SCHEMA:
            if (item["outbound_approval"] is not None or type(item["notice"]) is not str
                    or not Path(item["notice"]).is_absolute()):
                raise ValueError("Existing absolute closure path required")
        elif item["notice"] is not None:
            raise ValueError("Passport cannot carry a closure")
        else:
            hex_value(item["outbound_approval"])
    # Bind the exact ordered manifest, local identity, deployment paths and
    # timeout. Keep the original file private; reviews are not approvals.
    paths = {k: os.path.abspath(getattr(args, k)) for k in ("ledger", "ca", "cert", "key")}
    approval = digest(["cogcontinuum/recovery-worklist-approval/1",
                       manifest, local_key, paths, args.timeout])
    return manifest["items"], paths, approval


@contextmanager
def _worklist_stop():
    """Defer CLI termination to an item boundary; never interrupt an ACK write."""
    requested = False
    previous = {}

    def request_stop(signum, frame):
        nonlocal requested
        requested = True

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.signal(signum, request_stop)
        yield lambda: requested
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _stopped(result, index):
    result.update(status="stopped", next_index=index)
    return 2, result


def _run_recovery_worklist(args, stop_requested=lambda: False):
    items, paths, approval = _recovery_worklist(args)
    if args.command == "recovery-run-review":
        return 0, {"status": "review_only", "items": len(items), "approval": approval}
    if not hmac.compare_digest(hex_value(args.approved_digest), approval):
        raise ValueError("Unapproved recovery worklist")
    # Read-only identity/scope checks for the whole list before any dispatch.
    for item in items:
        FederationLedger.local_offer_status(paths["ledger"], args.local_public_key, item["offer"])
    pin = certificate_digest(paths["cert"])
    if any(item["offer"]["client_cert"] != pin for item in items):
        raise ValueError("Worklist client certificate differs from reviewed offer")
    context = client_tls(ca_file=paths["ca"], cert_file=paths["cert"], key_file=paths["key"])
    ledger = FederationLedger(paths["ledger"], args.local_public_key, create=False)
    result = {"status": "completed", "acknowledged": 0, "already_acknowledged": 0}
    for index, item in enumerate(items, 1):
        if stop_requested():
            return _stopped(result, index)
        try:
            state = ledger.local_recovery_status(ledger.path, args.local_public_key, item["offer"])
            if state.get("ack_recorded"):
                result["already_acknowledged"] += 1
                continue
            if state["status"] != "ready" or item["attempt"] != state["admitted"] + 1:
                raise ValueError("Recovery responsibility requires operator reconciliation")
            notice = (_read_private(Path(item["notice"]), 2048)
                      if item["notice"] is not None else None)
            if stop_requested():
                return _stopped(result, index)
            send_once(ledger, item["offer"], outbound_approval=item["outbound_approval"],
                      notice=notice, context=context, approved_digest=item["send_approval"],
                      timeout=args.timeout, recovery_attempt=item["attempt"],
                      recovery_approval=item["recovery_approval"])
            result["acknowledged"] += 1
        except (ValueError, OSError, RuntimeError, sqlite3.Error, KeyboardInterrupt):
            # Never advance after an unknown outcome, and never retry an
            # admitted ordinal. The same worklist can be reopened: exact ACKs
            # are skipped, but an unconfirmed consumed ordinal blocks it.
            result.update(status="blocked", blocked_index=index)
            return 1, result
    return 0, result


def _receive_worklist(args):
    manifest = decode(_read_private(Path(args.manifest), 65536))
    if (type(manifest) is not dict or set(manifest) != {"schema", "items"}
            or manifest["schema"] != "cogcontinuum/federation/receive-worklist/1"
            or type(manifest["items"]) is not list or not 1 <= len(manifest["items"]) <= 16):
        raise ValueError("Invalid bounded receive worklist")
    endpoint, seen, destinations = None, set(), set()
    for item in manifest["items"]:
        if (type(item) is not dict
                or set(item) != {"offer", "output", "recover_existing", "receive_approval"}
                or type(item["output"]) is not str or not Path(item["output"]).is_absolute()
                or type(item["recover_existing"]) is not bool):
            raise ValueError("Invalid receive worklist entry")
        offer = _offer(item["offer"])
        scope = (offer["host"], offer["port"], offer["server_cert"], offer["recipient"])
        if endpoint is None:
            endpoint = scope
        if endpoint != scope:
            raise ValueError("One exact endpoint and recipient required")
        output = _output(item["output"], recover_existing=item["recover_existing"])
        commitment = prepare_send(offer)
        if commitment in seen or str(output) in destinations or str(output) != item["output"]:
            raise ValueError("Duplicate offer, destination or noncanonical path")
        seen.add(commitment)
        destinations.add(str(output))
        if item["receive_approval"] != prepare_receive(
                offer, output, recover_existing=item["recover_existing"]):
            raise ValueError("Exact individual receive approval required")
    paths = {k: os.path.abspath(getattr(args, k)) for k in ("ca", "cert", "key")}
    if certificate_digest(paths["cert"]) != endpoint[2]:
        raise ValueError("Session certificate differs from reviewed endpoint")
    approval = digest(["cogcontinuum/receive-worklist-approval/1",
                       manifest, paths, args.timeout])
    return manifest["items"], endpoint, paths, approval


def _bind_listener(listener, host, port):
    # A restarted POSIX listener can reclaim its own port after TIME_WAIT,
    # not another active listener. Do not use Windows SO_REUSEADDR.
    if os.name == "posix":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    listener.listen(1)


def _run_receive_worklist(args, stop_requested=lambda: False):
    items, endpoint, paths, approval = _receive_worklist(args)
    if args.command == "receive-run-review":
        return 0, {"status": "review_only", "items": len(items), "approval": approval}
    if not hmac.compare_digest(hex_value(args.approved_digest), approval):
        raise ValueError("Unapproved receive worklist")
    context = server_tls(ca_file=paths["ca"], cert_file=paths["cert"], key_file=paths["key"])
    result = {"status": "completed", "acknowledged": 0}
    index = 1
    if stop_requested():
        return _stopped(result, index)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            _bind_listener(listener, endpoint[0], endpoint[1])
            _emit({"status": "listening_for_approved_worklist", "items": len(items)})
            for index, item in enumerate(items, 1):
                if stop_requested():
                    return _stopped(result, index)
                receive_once(listener, item["offer"], item["output"], context=context,
                             approved_digest=item["receive_approval"], timeout=args.timeout,
                             recover_existing=item["recover_existing"])
                result["acknowledged"] += 1
    except (ValueError, OSError, RuntimeError, KeyboardInterrupt):
        # Publication may have completed before an ACK failure. Never infer
        # success, overwrite a quarantine, or advance past an unknown result.
        result.update(status="blocked", blocked_index=index)
        return 1, result
    return 0, result


_JOB = ".job.local.json"
_CLAIM = ".claim.local.json"
_RESULT = ".result.local.json"
_ARCHIVE = ".terminal-history"
_ARCHIVE_LIMIT = 24576
# Bound a single history scan, including unrelated directory entries. This
# is an operational reference limit, not a filesystem storage quota.
_SUPERVISOR_ENTRY_LIMIT = 4096


class _SupervisorCapacity(ValueError):
    """Private intake needs operator capacity review; never prune history."""


def _supervisor_inbox(value):
    # Directory fsync and local lock semantics are deliberately POSIX-only.
    path = Path(value)
    if os.name != "posix" or not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("Canonical private POSIX inbox required")
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise ValueError("Owner-only inbox required")
    return path


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _supervisor_publish(inbox, path, value):
    # Reuse the existing atomic no-overwrite publication. Sync the containing
    # directory as well: no dispatch before the durable claim is committed.
    from memory_server.passport_cli import _write_new
    _write_new(path, canonical(value))
    _sync_directory(inbox)


def _job_envelope(raw):
    envelope = decode(raw)
    if (type(envelope) is not dict or set(envelope) != {"schema", "manifest"}
            or envelope["schema"] != "cogcontinuum/federation/supervisor-job/1"
            or type(envelope["manifest"]) is not str
            or not Path(envelope["manifest"]).is_absolute()):
        raise ValueError("Invalid private approved job")
    return envelope


def _archive_directory(inbox):
    path = inbox / _ARCHIVE
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    return _supervisor_inbox(str(path))


def _marker_bytes(inbox, job):
    markers = {}
    for suffix, limit in ((_JOB, 8192), (_CLAIM, 1024), (_RESULT, 1024)):
        try:
            markers[suffix] = _read_private(inbox / (job + suffix), limit).hex()
        except FileNotFoundError:
            pass
    return markers


def _terminal_status(value, job):
    if value == {"job": job, "status": "completed"}:
        return "completed"
    if value == {"job": job, "status": "retired"}:
        return "retired"
    if (type(value) is dict
            and set(value) == {"job", "status", "request_sha256", "approval", "current_owner"}
            and value["job"] == job and value["status"] == "reconciled_recorded"
            and type(value["current_owner"]) is bool):
        hex_value(value["request_sha256"])
        hex_value(value["approval"])
        return "reconciled_recorded"
    if (type(value) is dict
            and set(value) == {"job", "status", "request_sha256", "receipt_sha256",
                               "authority_key", "approval"}
            and value["job"] == job and value["status"] == "reconciled_receipt"):
        for field in ("request_sha256", "receipt_sha256", "authority_key", "approval"):
            hex_value(value[field])
        return "reconciled_receipt"
    raise ValueError("Invalid intake result")


def _validate_archive(record, job):
    if (type(record) is not dict or set(record) != {"schema", "job", "markers"}
            or record["schema"] != "cogcontinuum/federation/supervisor-archive/1"
            or record["job"] != job or type(record["markers"]) is not dict
            or set(record["markers"]) != {_JOB, _CLAIM, _RESULT}):
        raise ValueError("Invalid terminal archive")
    markers = record["markers"]
    decoded = {}
    for suffix, limit in ((_JOB, 8192), (_CLAIM, 1024), (_RESULT, 1024)):
        value = markers[suffix]
        if type(value) is not str or not 0 < len(value) <= 2 * limit:
            raise ValueError("Invalid archived marker")
        raw = bytes.fromhex(value)
        if raw.hex() != value:
            raise ValueError("Invalid archived marker")
        decoded[suffix] = raw
    _job_envelope(decoded[_JOB])
    if decode(decoded[_CLAIM]) != {"job": job}:
        raise ValueError("Terminal job history required")
    _terminal_status(decode(decoded[_RESULT]), job)
    return record


def _archived_record(directory, job):
    if directory is None:
        return None
    try:
        raw = _read_private(directory / (job + ".local.json"), _ARCHIVE_LIMIT)
    except FileNotFoundError:
        return None
    return _validate_archive(decode(raw), job)


def _match_archive(markers, record):
    if any(record["markers"].get(suffix) != raw for suffix, raw in markers.items()):
        raise ValueError("Active markers conflict with terminal archive")


def _supervisor_archive(args):
    inbox = _supervisor_inbox(args.inbox)
    job = hex_value(args.job)
    with _local_owner(inbox / ".supervisor.lock"):
        directory = _archive_directory(inbox)
        markers = _marker_bytes(inbox, job)
        record = _archived_record(directory, job)
        if record is None:
            record = _validate_archive({
                "schema": "cogcontinuum/federation/supervisor-archive/1",
                "job": job, "markers": markers,
            }, job)
        else:
            _match_archive(markers, record)
        approval = digest(["cogcontinuum/supervisor-archive/1", str(inbox), record])
        if args.command.endswith("review"):
            return {"status": "review_only", "approval": approval}
        if not hmac.compare_digest(hex_value(args.approved_digest), approval):
            raise ValueError("Independent archive approval required")
        if directory is None:
            (inbox / _ARCHIVE).mkdir(mode=0o700)
            directory = _archive_directory(inbox)
        # Persist both directory and exact archive bytes before removing ANY
        # active marker. Retrying after a crash verifies the immutable archive.
        _sync_directory(inbox)
        target = directory / (job + ".local.json")
        if _archived_record(directory, job) is None:
            _supervisor_publish(directory, target, record)
        if _archived_record(directory, job) != record:
            raise ValueError("Terminal archive changed")
        _sync_directory(directory)
        _match_archive(_marker_bytes(inbox, job), record)
        for suffix in (_RESULT, _CLAIM, _JOB):
            if suffix in markers:
                (inbox / (job + suffix)).unlink()
        _sync_directory(inbox)
        return {"status": "archived"}


def _supervisor_history(inbox):
    groups = {suffix: set() for suffix in (_JOB, _CLAIM, _RESULT)}
    entries = 0
    # Path.iterdir on supported Python versions may materialize os.listdir.
    # Stream instead, refusing an oversized directory before opening markers.
    with os.scandir(inbox) as scan:
        for entry in scan:
            entries += 1
            if entries > _SUPERVISOR_ENTRY_LIMIT:
                raise _SupervisorCapacity("Private intake history limit exceeded")
            for suffix, group in groups.items():
                if entry.name.endswith(suffix):
                    group.add(hex_value(entry.name[:-len(suffix)]))
    jobs, claims, results = (groups[suffix] for suffix in (_JOB, _CLAIM, _RESULT))
    # The archive is a permanent terminal tombstone. Check only exact active
    # IDs (not an unbounded archive scan); interrupted compaction and exact
    # duplicate submission must never be interpreted as fresh work.
    directory = _archive_directory(inbox)
    if directory is not None:
        for job in jobs | claims | results:
            record = _archived_record(directory, job)
            if record is not None:
                _match_archive(_marker_bytes(inbox, job), record)
                jobs.discard(job)
                claims.discard(job)
                results.discard(job)
    if not results <= claims <= jobs:
        raise ValueError("Incomplete private intake history")
    for job in claims:
        if decode(_read_private(inbox / (job + _CLAIM), 1024)) != {"job": job}:
            raise ValueError("Invalid intake claim")
    terminal = {"completed": set(), "retired": set(), "reconciled_recorded": set(),
                "reconciled_receipt": set()}
    for job in results:
        value = decode(_read_private(inbox / (job + _RESULT), 1024))
        terminal[_terminal_status(value, job)].add(job)
    return (jobs - claims, claims - results, terminal["completed"], terminal["retired"],
            terminal["reconciled_recorded"], terminal["reconciled_receipt"], entries)


def _supervisor_jobs(inbox):
    pending, uncertain, _, _, _, _, _ = _supervisor_history(inbox)
    return pending, uncertain


def _supervisor_status(args):
    """Observe existing local history without creating or changing any marker."""
    inbox = _supervisor_inbox(args.inbox)
    pending, unresolved, completed, retired, reconciled, receipts, entries = _supervisor_history(inbox)
    try:
        with _local_owner(inbox / ".supervisor.lock", probe=True):
            ownership = "unheld_at_probe"
    except _OwnerBusy:
        ownership = "held_at_probe"
    except FileNotFoundError:
        ownership = "not_recorded"
    # The scan and ownership probe are separate observations, not a
    # transaction or a liveness assertion. An unresolved claim can be active.
    return {"status": "local_snapshot", "pending": len(pending),
            "unresolved_claims": len(unresolved), "completed": len(completed),
            "retired": len(retired), "reconciled_recorded": len(reconciled),
            "reconciled_receipt": len(receipts), "ownership": ownership,
            "entries": entries, "entry_limit": _SUPERVISOR_ENTRY_LIMIT,
            "history_scope": "active_directory"}


def _supervisor_retire(args):
    inbox = _supervisor_inbox(args.inbox)
    job = hex_value(args.job)
    with _local_owner(inbox / ".supervisor.lock"):
        _, uncertain, _, _, _, _, entries = _supervisor_history(inbox)
        if job not in uncertain:
            raise ValueError("Uncertain claimed job required")
        approval = digest(["cogcontinuum/supervisor-retire/1", str(inbox), job])
        if args.command.endswith("review"):
            return {"status": "review_only", "approval": approval}
        if not hmac.compare_digest(hex_value(args.approved_digest), approval):
            raise ValueError("Independent retirement approval required")
        if entries >= _SUPERVISOR_ENTRY_LIMIT:
            raise _SupervisorCapacity("No space in history for retirement marker")
        # This is not a transfer ACK, cancellation, budget reset or import.
        _supervisor_publish(inbox, inbox / (job + _RESULT),
                            {"job": job, "status": "retired"})
        return {"status": "retired"}


def _commit_worklist(args):
    """Exactly one independently reviewed signed action in a private inbox."""
    inbox = _supervisor_inbox(args.inbox)
    manifest = decode(_read_private(Path(args.manifest), 8192))
    if (type(manifest) is not dict or set(manifest) != {"schema", "request", "owner_key", "send_approval"}
            or manifest["schema"] != "cogcontinuum/federation/commit-worklist/1"
            or type(manifest["request"]) is not str
            or not Path(manifest["request"]).is_absolute()):
        raise ValueError("Invalid private commitment worklist")
    raw = _read_private(Path(manifest["request"]), 4096)
    owner_key = hex_value(manifest["owner_key"])
    payload = _verify_commit_request(raw, owner_key)
    if manifest["send_approval"] != prepare_remote_commit(raw, owner_key=owner_key):
        raise ValueError("Exact individual commitment approval required")
    paths = {k: os.path.abspath(getattr(args, k)) for k in ("ca", "cert", "key")}
    if certificate_digest(paths["cert"]) != payload["client_cert"]:
        raise ValueError("Commitment client certificate differs from reviewed request")
    approval = digest(["cogcontinuum/commit-worklist-approval/1", str(inbox),
                       manifest, paths, args.timeout])
    return manifest, raw, paths, approval


def _run_commit_worklist(args, stop_requested):
    manifest, raw, paths, approval = _commit_worklist(args)
    if not hmac.compare_digest(hex_value(args.approved_digest), approval):
        raise ValueError("Unapproved commitment worklist")
    context = client_tls(ca_file=paths["ca"], cert_file=paths["cert"], key_file=paths["key"])
    if stop_requested():
        return 2, {"status": "stopped"}
    try:
        # The shared supervisor has durably claimed this exact job before
        # entering the transport. ACK loss or crash leaves an unresolved claim.
        status = submit_remote_commit(raw, owner_key=manifest["owner_key"],
                                      context=context, approved_digest=manifest["send_approval"],
                                      timeout=args.timeout)
        if status not in ("committed", "already_committed"):
            raise ValueError("Unrecognized commitment acknowledgement")
    except (ValueError, OSError, RuntimeError, sqlite3.Error, KeyboardInterrupt):
        return 1, {"status": "blocked"}
    return 0, {"status": status}


def _configured_authority_anchor(args):
    """Load only trusted host configuration; never contact the gateway in review."""
    config_path = getattr(args, "anchor_config", None)
    if config_path is None:
        return None
    if not Path(config_path).is_absolute():
        raise ValueError("Absolute private anchor configuration required")
    config = decode(_read_private(Path(config_path), 8192))
    fields = {"host", "port", "server_cert", "cluster_id", "anchor_id", "timeout",
              "ca", "cert", "key", "token_file"}
    if type(config) is not dict or set(config) != fields:
        raise ValueError("Invalid private anchor configuration")
    for name in ("ca", "cert", "key", "token_file"):
        if type(config[name]) is not str or not Path(config[name]).is_absolute():
            raise ValueError("Absolute anchor credential paths required")
    token = _read_private(Path(config["token_file"]), 8192).decode("ascii")
    context = client_tls(ca_file=config["ca"], cert_file=config["cert"], key_file=config["key"])
    return EtcdAuthorityAnchor(
        host=config["host"], port=config["port"], server_cert=config["server_cert"],
        context=context, cluster_id=config["cluster_id"], anchor_id=config["anchor_id"],
        token=token, timeout=config["timeout"])


def _authority_worklist(args):
    """Bind a separate receive approval to the existing sole authority."""
    inbox = _supervisor_inbox(args.inbox)
    manifest = decode(_read_private(Path(args.manifest), 8192))
    fields = {"schema", "request", "owner_key", "admit_approval"}
    if (type(manifest) is not dict or set(manifest) not in (fields, fields | {"expected_checkpoint"})
            or manifest["schema"] != "cogcontinuum/federation/commit-admission-worklist/1"
            or type(manifest["request"]) is not str
            or not Path(manifest["request"]).is_absolute()):
        raise ValueError("Invalid private authority worklist")
    raw = _read_private(Path(manifest["request"]), 4096)
    owner_key = hex_value(manifest["owner_key"])
    payload = _verify_commit_request(raw, owner_key)
    if getattr(args, "require_checkpoint", False) and "expected_checkpoint" not in manifest:
        raise ValueError("Independently retained authority checkpoint required")
    checkpoint = hex_value(manifest["expected_checkpoint"]) if "expected_checkpoint" in manifest else None
    anchor = _configured_authority_anchor(args)
    coordinator = CommitmentCoordinator.open_existing(
        args.authority, expected_checkpoint=checkpoint, anchor=anchor)
    # Verify an existing domain and schema without initialization, migration,
    # admission or a network connection. This is not the live fencing check.
    observe_remote_commit(coordinator.path, raw, owner_key=owner_key)
    if manifest["admit_approval"] != prepare_remote_commit(
            raw, owner_key=owner_key, coordinator=coordinator):
        raise ValueError("Exact individual authority approval required")
    paths = {k: os.path.abspath(getattr(args, k)) for k in ("ca", "cert", "key")}
    if certificate_digest(paths["cert"]) != payload["server_cert"]:
        raise ValueError("Authority certificate differs from reviewed request")
    approval = digest(["cogcontinuum/commit-admission-worklist-approval/1", str(inbox),
                       manifest, coordinator.path, paths, args.timeout])
    return manifest, raw, payload, coordinator, paths, approval


def _reconcile_authority_claim(args):
    """Resolve local intake responsibility only, never an external effect or ACK."""
    inbox = _supervisor_inbox(args.inbox)
    job = hex_value(args.job)
    with _local_owner(inbox / ".supervisor.lock"):
        _, uncertain, _, _, _, _, entries = _supervisor_history(inbox)
        if job not in uncertain:
            raise ValueError("Uncertain claimed job required")
        envelope = _job_envelope(_read_private(inbox / (job + _JOB), 8192))
        work = argparse.Namespace(**vars(args))
        work.manifest = envelope["manifest"]
        manifest, raw, _, coordinator, _, original = _authority_worklist(work)
        if not hmac.compare_digest(original, job):
            raise ValueError("Claim does not match the original authority worklist")
        if args.recover_anchor_ahead:
            # The retained claim and original anchored admission must match.
            # Never recover a different action or use a new admission approval.
            reviewing = args.command.endswith("review")
            if not reviewing and entries >= _SUPERVISOR_ENTRY_LIMIT:
                raise _SupervisorCapacity("No space in history for reconciliation marker")
            recovered = _recover_anchored_commit(
                coordinator, raw, owner_key=manifest["owner_key"],
                admission_approval=manifest["admit_approval"], claim=job,
                approved_digest=None if reviewing else args.approved_digest)
            if reviewing:
                return recovered
            # If publishing the marker fails after local COMMIT, the claim
            # remains uncertain; ordinary recorded reconciliation can finish it.
            _supervisor_publish(inbox, inbox / (job + _RESULT), {
                "job": job, "status": "reconciled_recorded",
                "request_sha256": hashlib.sha256(raw).hexdigest(),
                "approval": recovered["approval"], "current_owner": True,
            })
            return {"status": "reconciled_recorded"}
        observation = observe_remote_commit(coordinator.path, raw, owner_key=manifest["owner_key"])
        if observation["status"] != "recorded":
            raise ValueError("Exact commitment not observed; leave claim unresolved")
        request_sha256 = hashlib.sha256(raw).hexdigest()
        approval = digest(["cogcontinuum/authority-reconcile/1", str(inbox), job,
                           coordinator.path, request_sha256, observation])
        if args.command.endswith("review"):
            return {"status": "review_only", "approval": approval, "observation": observation}
        if not hmac.compare_digest(hex_value(args.approved_digest), approval):
            raise ValueError("Independent reconciliation approval required")
        if entries >= _SUPERVISOR_ENTRY_LIMIT:
            raise _SupervisorCapacity("No space in history for reconciliation marker")
        # Review is offline. Only the independently approved original job and
        # reconciliation authorize the online digest check; do not advance CAS.
        if coordinator._anchor is not None:
            verified = observe_remote_commit(
                coordinator.path, raw, owner_key=manifest["owner_key"], anchor=coordinator._anchor)
            if verified != observation:
                raise ValueError("Authority observation changed; review again")
        # A record with the same domain/action/payload may have been committed
        # by another owner. Preserve the distinction from an actual network ACK.
        _supervisor_publish(inbox, inbox / (job + _RESULT), {
            "job": job, "status": "reconciled_recorded", "request_sha256": request_sha256,
            "approval": approval, "current_owner": observation["current_owner"],
        })
        return {"status": "reconciled_recorded"}


def _commit_receipt(args):
    raw = _read_private(Path(args.request), 4096)
    output = _output(args.output)
    review = prepare_commit_receipt(args.authority, raw, owner_key=args.owner_key,
                                    authority_key=args.authority_key)
    approval = digest(["cogcontinuum/commit-receipt-export/1", review, str(output)])
    if args.command.endswith("review"):
        return {"status": "review_only", "approval": approval}
    if not hmac.compare_digest(hex_value(args.approved_digest), approval):
        raise ValueError("Independent receipt export approval required")
    key = load_private(_read_private(Path(args.signing_key), 32))
    receipt = issue_commit_receipt(args.authority, raw, owner_key=args.owner_key,
                                   authority_key=args.authority_key, key=key,
                                   approved_digest=review)
    from memory_server.passport_cli import _write_new
    _write_new(output, receipt)
    return {"status": "receipt_file_published"}


def _reconcile_writer_claim(args):
    """Resolve only a local claimed job; no authority mutation or network replay."""
    inbox = _supervisor_inbox(args.inbox)
    job = hex_value(args.job)
    with _local_owner(inbox / ".supervisor.lock"):
        _, uncertain, _, _, _, _, entries = _supervisor_history(inbox)
        if job not in uncertain:
            raise ValueError("Uncertain claimed writer job required")
        envelope = _job_envelope(_read_private(inbox / (job + _JOB), 8192))
        work = argparse.Namespace(**vars(args))
        work.manifest = envelope["manifest"]
        manifest, raw, _, original = _commit_worklist(work)
        if not hmac.compare_digest(original, job):
            raise ValueError("Claim does not match original writer worklist")
        receipt = _read_private(Path(args.receipt), 4096)
        verified = verify_commit_receipt(receipt, raw, owner_key=manifest["owner_key"],
                                         authority_key=args.authority_key)
        marker = {"job": job, "status": "reconciled_receipt",
                  "request_sha256": verified["request_sha256"],
                  "receipt_sha256": hashlib.sha256(receipt).hexdigest(),
                  "authority_key": verified["authority_key"]}
        approval = digest(["cogcontinuum/writer-reconcile/1", str(inbox), marker])
        if args.command.endswith("review"):
            return {"status": "review_only", "approval": approval}
        if not hmac.compare_digest(hex_value(args.approved_digest), approval):
            raise ValueError("Independent writer reconciliation approval required")
        if entries >= _SUPERVISOR_ENTRY_LIMIT:
            raise _SupervisorCapacity("No space in history for reconciliation marker")
        _supervisor_publish(inbox, inbox / (job + _RESULT), dict(marker, approval=approval))
        return {"status": "reconciled_receipt"}


def _run_authority_worklist(args, stop_requested):
    manifest, raw, payload, coordinator, paths, approval = _authority_worklist(args)
    if not hmac.compare_digest(hex_value(args.approved_digest), approval):
        raise ValueError("Unapproved authority worklist")
    context = server_tls(ca_file=paths["ca"], cert_file=paths["cert"], key_file=paths["key"])
    if stop_requested():
        return 2, {"status": "stopped"}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            _bind_listener(listener, payload["host"], payload["port"])
            _emit({"status": "listening_for_approved_commitment"})
            status = admit_remote_commit(listener, coordinator, raw, owner_key=manifest["owner_key"],
                                         context=context, approved_digest=manifest["admit_approval"],
                                         timeout=args.timeout)
            if status not in ("committed", "already_committed"):
                raise ValueError("Unrecognized authoritative commitment result")
    except (ValueError, OSError, RuntimeError, sqlite3.Error, KeyboardInterrupt):
        return 1, {"status": "blocked"}
    return 0, {"status": status}


def _supervise(args, stop_requested):
    inbox = _supervisor_inbox(args.inbox)
    mode = args.command.removeprefix("supervise-")
    review, run = {
        "recovery": (_recovery_worklist, _run_recovery_worklist),
        "receive": (_receive_worklist, _run_receive_worklist),
        "commit": (_commit_worklist, _run_commit_worklist),
        "commit-authority": (_authority_worklist, _run_authority_worklist),
    }[mode]
    completed = 0
    with _local_owner(inbox / ".supervisor.lock"):
        _emit({"status": "supervising_private_inbox"})
        while not stop_requested():
            pending, uncertain, _, _, _, _, entries = _supervisor_history(inbox)
            if uncertain:
                return 1, {"status": "blocked", "completed": completed}
            if not pending:
                sleep(0.25)
                continue
            # Reserve both durable marker slots before reviewing or claiming
            # work. This is not a disk-space guarantee: the owner must also
            # reserve physical storage and avoid concurrent overpublication.
            if entries + 2 > _SUPERVISOR_ENTRY_LIMIT:
                raise _SupervisorCapacity("No space in history for claim and result")
            job = min(pending)
            envelope = _job_envelope(_read_private(inbox / (job + _JOB), 8192))
            work = argparse.Namespace(**vars(args))
            work.command = mode + "-run"
            work.manifest = envelope["manifest"]
            work.approved_digest = job
            if not hmac.compare_digest(review(work)[-1], job):
                raise ValueError("Job does not match the independently reviewed worklist")
            if stop_requested():
                break
            _supervisor_publish(inbox, inbox / (job + _CLAIM), {"job": job})
            # A crash, refusal, or stop after claim leaves an uncertain local
            # responsibility. Never silently replay it on restart.
            code, _ = run(work, stop_requested)
            if code:
                return code, {"status": "stopped" if code == 2 else "blocked",
                              "completed": completed}
            _supervisor_publish(inbox, inbox / (job + _RESULT),
                                {"job": job, "status": "completed"})
            completed += 1
            _emit({"status": "job_completed", "completed": completed})
        return 2, {"status": "stopped", "completed": completed}


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "commit-run-review":
            _emit({"status": "review_only", "approval": _commit_worklist(args)[-1]})
            return 0
        if args.command == "commit-admit-review":
            _emit({"status": "review_only", "approval": _authority_worklist(args)[-1]})
            return 0
        if args.command == "commit-authority-status":
            _emit(observe_remote_commit(args.authority, _read_private(Path(args.request), 4096),
                                        owner_key=args.owner_key))
            return 0
        if args.command == "commit-checkpoint":
            _emit({"status": "observed_only", "checkpoint": authority_checkpoint(args.authority)})
            return 0
        if args.command == "commit-checkpoint-verify":
            verify_authority_checkpoint(args.authority, expected_digest=args.expected_digest)
            _emit({"status": "checkpoint_matches"})
            return 0
        if args.command.startswith("commit-receipt"):
            _emit(_commit_receipt(args))
            return 0
        if args.command.startswith("writer-reconcile"):
            _emit(_reconcile_writer_claim(args))
            return 0
        if args.command.startswith("commit-reconcile"):
            _emit(_reconcile_authority_claim(args))
            return 0
        if args.command == "supervisor-status":
            _emit(_supervisor_status(args))
            return 0
        if args.command.startswith("supervisor-archive"):
            _emit(_supervisor_archive(args))
            return 0
        if args.command.startswith("supervisor-retire"):
            _emit(_supervisor_retire(args))
            return 0
        if args.command.startswith("supervise-"):
            with _worklist_stop() as stop_requested:
                code, result = _supervise(args, stop_requested)
                _emit(result)
            return code
        if args.command == "status":
            _emit(FederationLedger.local_status(args.ledger, args.local_public_key))
            return 0
        if args.command == "offer-status":
            offer = _offer(decode(_read_private(Path(args.offer), 16384)))
            _emit(FederationLedger.local_offer_status(args.ledger, args.local_public_key, offer))
            return 0
        if args.command in ("recovery-run-review", "receive-run-review"):
            run = (_run_recovery_worklist if args.command.startswith("recovery-")
                   else _run_receive_worklist)
            code, result = run(args)
            _emit(result)
            return code
        if args.command in ("recovery-run", "receive-run"):
            run = (_run_recovery_worklist if args.command.startswith("recovery-")
                   else _run_receive_worklist)
            with _worklist_stop() as stop_requested:
                code, result = run(args, stop_requested)
                _emit(result)
            return code
        if args.command.startswith("recovery-"):
            _emit(_recovery(args))
            return 0
        if args.command.startswith("revocation-"):
            _emit(_revocation(args))
            return 0
        offer = _read_offer(args.offer)
        receiver = args.command.startswith("receive")
        approval = (prepare_receive(offer, args.output, recover_existing=args.recover_existing)
                    if receiver else prepare_send(offer))
        if args.command.endswith("review"):
            review = {"status": "review_only", "offer": offer, "approval": approval}
            if receiver:
                review["output"] = str(Path(args.output).resolve())
                if args.recover_existing:
                    review["recover_existing"] = True
            if not receiver and args.recovery_attempt is not None:
                review["recovery_attempt"] = args.recovery_attempt
                review["recovery_approval"] = prepare_recovery_attempt(offer, args.recovery_attempt)
            _emit(review)
            return 0
        if not hmac.compare_digest(args.approved_digest, approval):
            raise ValueError("Unapproved transfer")
        material = dict(ca_file=args.ca, cert_file=args.cert, key_file=args.key)
        if receiver:
            context = server_tls(**material)
            # Validate approval and TLS material before opening any listener.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                _bind_listener(listener, offer["host"], offer["port"])
                _emit({"status": "listening_for_approved_event", "event_id": offer["event_id"]})
                result = receive_once(listener, offer, args.output, context=context,
                                      approved_digest=args.approved_digest, timeout=args.timeout,
                                      recover_existing=args.recover_existing)
        else:
            # An operator typo must not create a new empty ledger.
            if (offer["schema"] == CLOSURE_SCHEMA) != (args.notice is not None):
                raise ValueError("Transfer source does not match offer schema")
            if not Path(args.ledger).is_file():
                raise ValueError("Existing source ledger required")
            ledger = FederationLedger(args.ledger, args.local_public_key, create=False)
            notice = _read_private(Path(args.notice), 2048) if args.notice is not None else None
            result = send_once(ledger, offer, outbound_approval=args.outbound_approval,
                               notice=notice, context=client_tls(**material),
                               approved_digest=args.approved_digest, timeout=args.timeout,
                               recovery_attempt=args.recovery_attempt, recovery_approval=args.recovery_approval)
        _emit(result)
        return 0
    except _SupervisorCapacity:
        _emit({"status": "failed", "reason": "Private supervisor capacity exceeded; review local history"})
        return 1
    except (ValueError, OSError, RuntimeError, sqlite3.Error):
        # TLS/filesystem exceptions may contain private paths. No traceback or
        # event body goes into routine process logs; the host can review locally.
        reason = ("Ledger status unavailable; review local configuration" if args.command in ("status", "offer-status")
                  else "Supervisor observation unavailable; review local configuration"
                  if args.command == "supervisor-status"
                  else "Commitment observation or review unavailable; review local configuration"
                  if args.command.startswith("commit-")
                  else "Recovery refused or unavailable; review local configuration"
                  if args.command.startswith("recovery-")
                  else "Revocation refused or unavailable; review local configuration"
                  if args.command.startswith("revocation-")
                  else "Transfer refused or unavailable; review local configuration")
        _emit({"status": "failed", "reason": reason})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
