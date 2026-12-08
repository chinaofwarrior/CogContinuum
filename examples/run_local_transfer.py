"""Run only the public synthetic paired or controlled workload against an approved local model.

From an installed checkout: python -m examples.run_local_transfer --help
Review is local (stderr); stdout contains only the aggregate report. No existing
memory, credentials, remote endpoint, automatic retry or persistent grant.
"""
import argparse
from dataclasses import asdict
import hashlib
import json
import sys

from examples.local_chat_adapter import make_local_chat_adapter
from examples.synthetic_transfer import prepare_experiment
from memory_server.cognitive_replay import run_pinned_behavior


def main(argv=None, *, review_stream=None, approval_stream=None, report_stream=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--fixture-family", choices=("routing", "inspection"), default="routing")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--text-control", action="store_true",
                        help="Opt into three arms (at most 10 repetitions)")
    parser.add_argument("--control-format", choices=("authored", "projection"), default="authored",
                        help="Projection compares alternative encodings of identical disclosed fields")
    parser.add_argument("--max-tokens", type=int, default=512)
    parser.add_argument("--timeout-seconds", type=int, default=30)
    args = parser.parse_args(argv)
    if args.control_format == "projection" and not args.text_control:
        parser.error("--control-format projection requires --text-control")
    review_stream = sys.stderr if review_stream is None else review_stream
    approval_stream = sys.stdin if approval_stream is None else approval_stream
    report_stream = sys.stdout if report_stream is None else report_stream

    experiment = prepare_experiment(variant_seed=args.seed, repetitions=args.repetitions,
                                    include_text_control=args.text_control,
                                    fixture_family=args.fixture_family,
                                    control_format=args.control_format)
    order = experiment["execution_order"]
    pins = experiment["approved_request_digests"]
    settings = {"port": args.port, "model": args.model, "max_tokens": args.max_tokens,
                "timeout_seconds": args.timeout_seconds}
    # Byte counts describe the exact reviewed messages, not provider token usage.
    request_bytes = {}
    for key, arm in order:
        wire = experiment["prepared_pairs"][key][arm]["serialized_messages"]
        request_bytes[arm] = request_bytes.get(arm, 0) + len(wire.encode("utf-8"))
    control_metadata = ({"control_format": args.control_format,
                         "control_equivalence": "host_assessed_not_verified",
                         "request_bytes_by_arm": request_bytes} if args.text_control else {})
    # Construction validates the settings and copies the pins, but does no I/O.
    execute = make_local_chat_adapter(
        **settings, approved_digests=[pins[key][arm] for key, arm in order])
    review = {
        "scope": "public_synthetic_only",
        "endpoint": f"http://127.0.0.1:{args.port}/v1/chat/completions",
        "settings": {**settings, "temperature": 0, "stream": False},
        "seed": args.seed,
        "fixture_family": args.fixture_family,
        "repetitions": args.repetitions,
        "call_count": len(order),
        **control_metadata,
        "plan_digest": experiment["expected_plan_digest"],
        "requests": [
            {"case_id": key, "arm": arm, "digest": pins[key][arm],
             "serialized_messages": experiment["prepared_pairs"][key][arm]["serialized_messages"]}
            for key, arm in order
        ],
        "local_oracle_not_sent": [asdict(case) for case in experiment["cases"]],
    }
    # Bind the exact local review (including destination and generation settings),
    # not just the request wires. This is a local confirmation, not authentication.
    canonical = json.dumps(review, sort_keys=True, separators=(",", ":"), allow_nan=False)
    confirmation = "APPROVE " + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    print(json.dumps(review, indent=2, sort_keys=True, allow_nan=False), file=review_stream)
    print("Verify the server identity, retention/forwarding policy, independent sessions "
          "and budget. This is synthetic data, but loopback is not proof of privacy.",
          file=review_stream)
    print("To execute exactly this review, type:", confirmation, file=review_stream, flush=True)
    try:
        response = approval_stream.readline(256).rstrip("\r\n")
    except (KeyboardInterrupt, EOFError, OSError):
        response = ""
    if response != confirmation:
        print("Not approved; no model requests sent.", file=review_stream)
        return 2

    report = run_pinned_behavior(execute=execute, **experiment)
    # The core runner returns aggregate diagnostics, not wires or raw responses.
    result = {"experiment": {"scope": "public_synthetic_only", "seed": args.seed,
                             "repetitions": args.repetitions, "planned_calls": len(order),
                             "fixture_family": args.fixture_family,
                             "settings": review["settings"], **control_metadata},
              "report": report}
    print(json.dumps(result, sort_keys=True, allow_nan=False), file=report_stream)
    if any(arm["adapter_failed"] for arm in report["adapter_calls"].values()):
        return 1
    # A successful HTTP exchange is not necessarily a usable observation.
    # Incorrect but well-formed answers remain valid experimental evidence.
    comparisons = report["comparisons"].values() if args.text_control else (report,)
    if any(item["overall"]["answer_decision_uncertainty"]["unknown_pairs"]
           for item in comparisons):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
