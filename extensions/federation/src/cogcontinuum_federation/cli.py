"""Explicit one-shot deployment entry point for the existing transport.

Review commands do not grant consent. Transfer commands require independently
approved digests and never import, authorize peers, or create signing keys.
"""
import argparse
import hmac
import os
from pathlib import Path
import socket
import sqlite3

from .identity import load_private
from .ledger import FederationLedger
from .protocol import canonical, decode, digest
from .transport import (
    CLOSURE_SCHEMA, _offer, _output, _read_private, client_tls, prepare_receive, prepare_send, receive_once,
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
        description="CogContinuum private-network one-shot transport. No automatic import.")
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
    ledger = FederationLedger(args.ledger, args.local_public_key)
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
    ledger = FederationLedger(args.ledger, args.local_public_key)
    if args.command == "recovery-stop":
        return ledger.stop_recovery(offer)
    return ledger.create_recovery(offer, max_attempts=args.max_attempts,
                                  approved_digest=args.approved_digest)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "status":
            _emit(FederationLedger.local_status(args.ledger, args.local_public_key))
            return 0
        if args.command == "offer-status":
            offer = _offer(decode(_read_private(Path(args.offer), 16384)))
            _emit(FederationLedger.local_offer_status(args.ledger, args.local_public_key, offer))
            return 0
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
                # Permit a restarted POSIX listener to reclaim its own port
                # after TIME_WAIT, not another active listener. Windows has
                # different SO_REUSEADDR ownership semantics; leave it off.
                if os.name == "posix":
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind((offer["host"], offer["port"]))
                listener.listen(1)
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
            ledger = FederationLedger(args.ledger, args.local_public_key)
            notice = _read_private(Path(args.notice), 2048) if args.notice is not None else None
            result = send_once(ledger, offer, outbound_approval=args.outbound_approval,
                               notice=notice, context=client_tls(**material),
                               approved_digest=args.approved_digest, timeout=args.timeout,
                               recovery_attempt=args.recovery_attempt, recovery_approval=args.recovery_approval)
        _emit(result)
        return 0
    except (ValueError, OSError, RuntimeError, sqlite3.Error):
        # TLS/filesystem exceptions may contain private paths. No traceback or
        # event body goes into routine process logs; the host can review locally.
        reason = ("Ledger status unavailable; review local configuration" if args.command in ("status", "offer-status")
                  else "Recovery refused or unavailable; review local configuration"
                  if args.command.startswith("recovery-")
                  else "Revocation refused or unavailable; review local configuration"
                  if args.command.startswith("revocation-")
                  else "Transfer refused or unavailable; review local configuration")
        _emit({"status": "failed", "reason": reason})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
