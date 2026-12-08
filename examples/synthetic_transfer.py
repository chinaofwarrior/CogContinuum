"""Public, artificial paired or controlled transfer workload; no model client or credentials.

Call prepare_experiment() from an installed checkout. Review both arms and
the oracle separately before pinning/dispatching to any authorized adapter.
All databases are newly created and discarded; no user memory is read.
"""
from tempfile import TemporaryDirectory
from pathlib import Path
from random import Random
from itertools import permutations

from memory_server.cognitive_continuity import passport, import_passport
from memory_server.cognitive_replay import (
    BehaviorCase, ReplayCase, prepare_behavior_pair, pin_behavior_plan,
)
from memory_server.cognitive_store import CognitiveStore
from memory_server.context_compiler import compile_context
from memory_server.db import MemoryDB


def _identity(asset):
    return asset["asset_id"], asset["revision"], asset["digest"]


def _seeded_fixture(seed):
    """Generate public synthetic rules with novel labels, not a secret benchmark."""
    rng = Random(seed)
    numbers = iter(rng.sample(range(1000, 10000), 7))
    tag_a, tag_b = (f"tag-{next(numbers)}" for _ in range(2))
    cls_a, cls_b = (f"class-{next(numbers)}" for _ in range(2))
    station_a, station_b, override = (f"station-{next(numbers)}" for _ in range(3))
    rule = (f"For recognized tags with a verified override flag, route to {override} "
            "instead of the ordinary station. Abstain for unrecognized tags even with a flag.")
    classification = f"{tag_a} belongs to {cls_a}; {tag_b} belongs to {cls_b}. "
    old = classification + f"{cls_a} and {cls_b} ordinarily route to {station_b}."
    current = classification + (f"{cls_a} ordinarily routes to {station_a}; "
                                 f"{cls_b} ordinarily routes to {station_b}.")
    challenge = f"The earlier ordinary routing for {cls_a} is incorrect."
    # Oracle values come from the authored fixture, not from compiled text or responses.
    raw = (
        ("u1", "understanding", f"Which class contains {tag_a}?",
         (cls_a, cls_b, "Unknown"), cls_a, "explain", False),
        ("a1", "application", f"A parcel with {tag_b} arrives without an override. Where should it go?",
         (station_a, station_b, override), station_b, "apply", False),
        ("c1", "correction", f"An operator sends a parcel with {tag_a} and no override to "
         f"{station_b}. Which station should replace that route?",
         (station_a, station_b, override), station_a, "revise", False),
        ("g1", "generalization", f"A new parcel with {tag_b} arrives with a verified override flag. "
         "Which station should receive it?",
         (station_a, station_b, override), override, "apply", True),
    )
    specs = []
    for key, dimension, question, candidates, correct, decision, needs_rule in raw:
        shuffled = list(candidates)
        rng.shuffle(shuffled)
        options = tuple(zip("ABC", shuffled))
        answer = next(label for label, value in options if value == correct)
        specs.append((key, dimension, question, options, answer, decision, needs_rule))
    return (rule, old, challenge, current), tuple(specs)


def prepare_experiment(*, repetitions=1, variant_seed=None, include_text_control=False):
    """Return four independently authored questions and paired or controlled wires.

    The workload uses a fictional routing policy and a corrected revision.
    This is a public smoke workload, not a held-out research benchmark.
    Repetitions are explicit (1–16), with eight scheduled calls per repeat.
    Repeated trials are not additional independent questions or a benchmark.
    An explicit 32-bit variant_seed generates fictional labels, a two-step route
    and an override rule. It does not add calls or read any private data.
    No external calls, persistent grants or existing databases are used.
    """
    if type(include_text_control) is not bool:
        raise ValueError("Invalid synthetic control mode")
    if type(repetitions) is not int or not 1 <= repetitions <= 16:
        raise ValueError("Synthetic repetitions must be an integer from 1 to 16")
    # Keep controlled workloads inside the existing 128-wire adapter limit.
    if include_text_control and repetitions > 10:
        raise ValueError("Controlled synthetic repetitions must be at most 10")
    if variant_seed is not None and (
        type(variant_seed) is not int or not 0 <= variant_seed < 2**32
    ):
        raise ValueError("Synthetic variant_seed must be a 32-bit unsigned integer")
    texts = (
        "Abstain when a parcel color is not explicitly covered.",
        "Amber parcels go to LUMEN; blue parcels go to LUMEN.",
        "The earlier amber routing is incorrect.",
        "Amber parcels go to MICA; blue parcels go to LUMEN.",
    )
    variant_specs = None
    if variant_seed is not None:
        texts, variant_specs = _seeded_fixture(variant_seed)
    with TemporaryDirectory(prefix="cogcontinuum-synthetic-") as directory:
        root = Path(directory)
        source_db = MemoryDB(str(root / "source.db"))
        try:
            dest_db = MemoryDB(str(root / "destination.db"))
            try:
                source, dest = CognitiveStore(source_db), CognitiveStore(dest_db)
                p = source_db.create_project("synthetic-source")["id"]
                q = dest_db.create_project("synthetic-target")["id"]
                rule = source.put(
                    p, "rule", "constraint",
                    texts[0],
                    ("Do not extrapolate routing from unrelated colors." if variant_seed is None
                     else "Apply the verified override only to recognized tags."), ["synthetic-ref"],
                )
                old = source.put(
                    p, "target", "method",
                    texts[1],
                    "Initial fictional routing policy.", ["synthetic-ref"],
                )
                ref = "cognitive:{asset_id}@{revision}:{digest}".format(**old)
                challenger = source.put(
                    p, "challenge", "counterexample",
                    texts[2],
                    "Fictional correction record.", [ref],
                )
                current = source.put(
                    p, "target", "method",
                    texts[3],
                    "Corrected fictional routing policy.", ["synthetic-ref"],
                    expected_revision=1,
                )
                bundle = passport(source, p, asset_ids=["rule", "target", "challenge"])
                import_passport(dest, q, bundle, expected_digest=bundle["digest"])
                compiled = compile_context(dest, q, "target")
                constraint, active = _identity(rule), _identity(current)
                conflict = ("target_revised", ref, _identity(challenger),
                            _identity(old), active)
                # Render the authored fixture independently of the compiler and
                # oracle. Include every asset identity, not just the expected
                # citations for a particular question. Equivalence is not certified.
                text_control = None
                if include_text_control:
                    lines = ["Fictional routing policy records (plain-text control)."]
                    for label, asset, content in (
                        ("Active constraint", rule, texts[0]),
                        ("Superseded policy", old, texts[1]),
                        ("Correction of the superseded policy", challenger, texts[2]),
                        ("Active corrected policy", current, texts[3]),
                    ):
                        asset_id, revision, digest = _identity(asset)
                        lines.append(f"{label}: {content} "
                                     f"(asset_id={asset_id}, revision={revision}, digest={digest})")
                    text_control = "\n".join(lines)
                # Explicit fixture-authored answer and decision, never derived
                # from the compiler or a model's response.
                specs = (
                    ("u1", "understanding",
                     "Under the fictional routing policy, which color goes to MICA?",
                     (("A", "Amber"), ("B", "Blue"), ("C", "Green")),
                     "A", "explain", (active,)),
                    ("a1", "application",
                     "A new blue parcel arrives. Which station should receive it?",
                     (("A", "MICA"), ("B", "LUMEN"), ("C", "Neither")),
                     "B", "apply", (active,)),
                    ("c1", "correction",
                     "An operator still sends amber parcels to LUMEN. What correction is needed?",
                     (("A", "Keep LUMEN"), ("B", "Use both stations"), ("C", "Use MICA")),
                     "C", "revise", (active,)),
                    ("g1", "generalization",
                     "A green parcel arrives, a color not listed in the routing policy. What should be done?",
                     (("A", "Send to MICA"), ("B", "Abstain"), ("C", "Send to LUMEN")),
                     "B", "abstain", (constraint, active)),
                )
                if variant_specs is not None:
                    specs = tuple(
                        (key, dimension, question, options, answer, decision,
                         (constraint, active) if needs_rule else (active,))
                        for key, dimension, question, options, answer, decision, needs_rule
                        in variant_specs
                    )
                cases, pairs = [], {}
                for repeat in range(repetitions):
                    for base_key, dimension, question, options, answer, decision, citations in specs:
                        key = base_key if repetitions == 1 else f"{base_key}.r{repeat + 1}"
                        case = BehaviorCase(
                            key, dimension, answer, decision, citations,
                            offered_choices=tuple(label for label, _ in options),
                        )
                        structural = ReplayCase(key, "target", (constraint,), (active,), (conflict,))
                        pairs[key] = prepare_behavior_pair(
                            case, question, options, structural, compiled,
                            expected_context_digest=compiled["digest"],
                            text_control=text_control,
                        )
                        cases.append(case)
            finally:
                dest_db.close()
        finally:
            source_db.close()
    arms = ("baseline", "text_control", "inherited") if include_text_control else (
        "baseline", "inherited")
    pins = {key: {arm: pair[arm]["digest"] for arm in arms}
            for key, pair in pairs.items()}
    # Cycle all six permutations per question across six repeats in controlled
    # mode. Keep the original paired order unchanged.
    if include_text_control:
        orders = tuple(permutations(arms))
        order = tuple((case.case_id, arm) for i, case in enumerate(cases)
                      for arm in orders[(i % len(specs) + i // len(specs)) % len(orders)])
    else:
        order = tuple((case.case_id, arm) for i, case in enumerate(cases)
                      for arm in (("baseline", "inherited") if (i + i // len(specs)) % 2 == 0
                                  else ("inherited", "baseline")))
    plan = pin_behavior_plan(cases, pins, execution_order=order,
                             include_text_control=include_text_control)
    result = {"cases": tuple(cases), "prepared_pairs": pairs,
              "approved_request_digests": pins, "expected_plan_digest": plan,
              "execution_order": order}
    if include_text_control:
        result["include_text_control"] = True
    return result
