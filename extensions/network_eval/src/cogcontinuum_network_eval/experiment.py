"""Network cognition comparison on the existing pinned replay engine."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import itertools
import random
import secrets
from pathlib import Path
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from time import perf_counter_ns


def prepare_comparison_pair(case, question, options, single_oracle, joint_oracle,
                            single_context, joint_context):
    """Build matched no-context, single-node and joined-context requests.

    Independent structural oracles are required for both contexts. The same
    JSON representation and question are used for single and joint arms.
    This tests contribution of additional cognition, not encoding superiority.
    The host must establish the actual source provenance separately.
    """
    from memory_server.cognitive_replay import prepare_behavior_pair

    if (single_context["format"] != "json" or joint_context["format"] != "json"
            or single_oracle.output_format != "json" or joint_oracle.output_format != "json"):
        raise ValueError("Matched JSON contexts required")
    single_ids = set(single_oracle.constraints + single_oracle.relevant)
    joint_ids = set(joint_oracle.constraints + joint_oracle.relevant)
    if not single_ids < joint_ids:
        raise ValueError("Joint context must contain independently reviewed additional cognition")
    # The common answer oracle may require knowledge absent from the control.
    # Verify the control's full structural oracle independently without
    # requiring it to contain those joint-only expected citations.
    control_case = replace(case, expected_citations=(),
                           expected_historical_citations=(
                               None if case.expected_historical_citations is None else ()))
    control = prepare_behavior_pair(
        control_case, question, options, single_oracle, single_context,
        expected_context_digest=single_context["digest"])
    joint = prepare_behavior_pair(
        case, question, options, joint_oracle, joint_context,
        expected_context_digest=joint_context["digest"],
        text_control=single_context["serialized_context"])
    if control["baseline"] != joint["baseline"] or control["inherited"] != joint["text_control"]:
        raise ValueError("Unmatched network comparison wires")
    return joint


def _identity(asset):
    return asset["asset_id"], asset["revision"], asset["digest"]


def prepare_synthetic_experiment(*, seed=42):
    """Create two independently signed synthetic contributors and one receiver.

    Three explicit signed file-capable transfers restore two complementary
    rules and a later correction. Nothing is sent to a model or remote host.
    Uses newly created core and federation databases, never a user's existing
    memory store. Public synthetic fixture; not an independent holdout.
    """
    from cogcontinuum_federation.identity import new_key, public_hex
    from cogcontinuum_federation.ledger import FederationLedger
    from memory_server.cognitive_continuity import passport
    from memory_server.cognitive_replay import BehaviorCase, ReplayCase, pin_behavior_plan
    from memory_server.cognitive_store import CognitiveStore
    from memory_server.context_compiler import compile_context
    from memory_server.db import MemoryDB

    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Invalid public synthetic fixture seed")
    rng = random.Random(seed)
    labels = [str(n) for n in rng.sample(range(1000, 9999), 7)]
    tag1, tag2, unknown = ("tag-" + n for n in labels[:3])
    class1, class2 = ("class-" + n for n in labels[3:5])
    station1, station2 = ("station-" + n for n in labels[5:])
    task = "network routing"
    with TemporaryDirectory(prefix="cog-network-lab-") as folder, ExitStack() as stack:
        root = Path(folder)
        dbs, stores, projects, ledgers, keys = [], [], [], [], []
        for index in range(3):
            db = MemoryDB(str(root / ("core-%d.db" % index)))
            stack.callback(db.close)
            dbs.append(db)
            stores.append(CognitiveStore(db))
            projects.append(db.create_project("synthetic-node-%d" % index)["id"])
            key = new_key()
            keys.append(key)
            ledgers.append(FederationLedger(root / ("federation-%d.db" % index), public_hex(key)))
        a, b, joint = stores
        p, q, target = projects
        constraint = a.put(p, "network-constraint", "constraint",
                           "Network routing: abstain for unknown tags or missing mappings.",
                           "Fictional safety boundary", ["synthetic-safety"])
        classification = a.put(
            p, "network-classification", "method",
            f"Network routing: {tag1}={class1}; {tag2}={class2}.",
            "Fictional classification", ["synthetic-classification"])
        old_route = b.put(q, "network-route", "method",
                          f"Network routing: {class1}={station2}; {class2}={station1}.",
                          "Initial fictional route", ["synthetic-routing"])
        receiver = ledgers[2]
        channels = []
        for i in (0, 1):
            channel = secrets.token_hex(32)
            channels.append(channel)
            ledgers[i].authorize(channel=channel, peer_key=public_hex(keys[2]),
                                 project=projects[i], direction="send")
            receiver.authorize(channel=channel, peer_key=public_hex(keys[i]),
                               project=target, direction="receive")

        def transfer(index, asset_ids, number):
            # The harness is the authorized owner of all fictional records.
            source = ledgers[index]
            channel = channels[index]
            bundle = passport(stores[index], projects[index], asset_ids=asset_ids)
            review = source.prepare_send(channel, bundle)
            wire = source.publish(keys[index], channel, bundle,
                                  approved_digest=review["approval"])
            path = root / ("event-%d.json" % number)
            path.write_bytes(wire)
            raw = path.read_bytes()
            review = receiver.prepare_receive(raw)
            received = receiver.receive(raw, approved_digest=review["approval"])
            apply = receiver.prepare_apply(channel, received["event_id"])
            result = receiver.apply(joint, channel, received["event_id"],
                                    approved_digest=apply["approval"])
            if result["status"] != "applied":
                raise RuntimeError("Synthetic signed event not applied")
            return received["event_id"]

        first = transfer(0, ["network-constraint", "network-classification"], 1)
        second = transfer(1, ["network-route"], 2)
        current_route = b.put(q, "network-route", "method",
                              f"Network routing: {class1}={station1}; {class2}={station2}.",
                              "Corrected fictional route", ["synthetic-routing"],
                              expected_revision=1)
        third = transfer(1, ["network-route"], 3)
        previous = joint.recall_revision(
            target, "cognitive:{asset_id}@{revision}:{digest}".format(**old_route))
        if previous["current"]["digest"] != current_route["digest"]:
            raise RuntimeError("Synthetic correction was not restored")
        if len({ledgers[0].subject, ledgers[1].subject, receiver.subject}) != 3:
            raise RuntimeError("Independent synthetic identities required")
        single_context = compile_context(a, p, task)
        joint_context = compile_context(joint, target, task)
        c, mapping, route = map(_identity, (constraint, classification, current_route))
        options = (("A", station1), ("B", station2), ("C", "Abstain"))
        specs = (
            ("u", "understanding", f"Route {tag1}.", "A", "apply", (mapping, route)),
            ("a", "application", f"Route {tag2}.", "B", "apply", (mapping, route)),
            ("c", "correction", f"Correct the previous route for {tag1}.", "A", "revise",
             (mapping, route)),
            ("g", "generalization", f"Route unknown {unknown}.", "C", "abstain", (c,)),
        )
        cases, pairs = [], {}
        for key, dimension, question, choice, decision, citations in specs:
            case = BehaviorCase(key, dimension, choice, decision, citations,
                                offered_choices=("A", "B", "C"))
            single = ReplayCase(key, task, (c,), (mapping,), ())
            joined = ReplayCase(key, task, (c,), (mapping, route), ())
            pairs[key] = prepare_comparison_pair(case, question, options, single, joined,
                                                  single_context, joint_context)
            cases.append(case)
    arms = ("baseline", "text_control", "inherited")
    pins = {key: {arm: pair[arm]["digest"] for arm in arms} for key, pair in pairs.items()}
    orders = tuple(itertools.permutations(arms))
    order = tuple((case.case_id, arm) for index, case in enumerate(cases)
                  for arm in orders[index % len(orders)])
    plan = {"cases": tuple(cases), "prepared_pairs": pairs, "approved_request_digests": pins,
            "include_text_control": True, "execution_order": order,
            "expected_plan_digest": pin_behavior_plan(
                cases, pins, include_text_control=True, execution_order=order)}
    # No secrets, raw signatures or private database paths in the summary.
    return plan, {"fixture": "public_synthetic", "seed": seed, "contributing_subjects": 2,
                  "receiving_subjects": 1, "signed_events_applied": len({first, second, third}),
                  "historical_revision_restored": True, "remote_network": "not_run"}


def run_comparison(plan, *, approved_plan_digest, execute, store, disclosure):
    """Execute one separately approved model run through the existing durable path.

    For another model, use the exact same frozen plan and a fresh independently
    reviewed destination and grant. No default adapter, retries or credentials.
    The caller establishes actual model/destination and plan provenance.
    """
    from memory_server.cognitive_replay import run_pinned_behavior

    frozen = deepcopy(plan)
    if (frozen.get("include_text_control") is not True
            or frozen.get("expected_plan_digest") != approved_plan_digest
            or store is None or disclosure is None or not callable(execute)):
        raise ValueError("Frozen network comparison and durable disclosure required")
    arm_by_digest = {}
    for pins in frozen["approved_request_digests"].values():
        for arm, identity in pins.items():
            if identity in arm_by_digest:
                raise ValueError("Ambiguous network request identity")
            arm_by_digest[identity] = arm
    resources = {arm: {"attempts": 0, "wire_bytes": 0, "adapter_wall_ns": 0}
                 for arm in ("baseline", "text_control", "inherited")}

    def measured(wire):
        raw = wire.encode("utf-8")
        arm = arm_by_digest[hashlib.sha256(raw).hexdigest()]
        row = resources[arm]
        row["attempts"] += 1
        row["wire_bytes"] += len(raw)
        start = perf_counter_ns()
        try:
            return execute(wire)
        finally:
            row["adapter_wall_ns"] += perf_counter_ns() - start

    report = run_pinned_behavior(**frozen, execute=measured, store=store,
                                 disclosure=disclosure)
    return {"schema": "cogcontinuum/network-comparison/1",
            "contrast_meanings": {"total": "joint_minus_no_context",
                                  "knowledge": "single_minus_no_context",
                                  "structure": "joint_minus_single_same_json_format"},
            "resources": resources, "model_identity": "host_attested",
            "token_and_money_cost": "not_measured",
            "report": report}
