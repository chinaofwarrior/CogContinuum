"""Public, artificial paired transfer workload; no model client or credentials.

Call prepare_experiment() from an installed checkout. Review both arms and
the oracle separately before pinning/dispatching to any authorized adapter.
All databases are newly created and discarded; no user memory is read.
"""
from tempfile import TemporaryDirectory
from pathlib import Path

from memory_server.cognitive_continuity import passport, import_passport
from memory_server.cognitive_replay import (
    BehaviorCase, ReplayCase, prepare_behavior_pair, pin_behavior_plan,
)
from memory_server.cognitive_store import CognitiveStore
from memory_server.context_compiler import compile_context
from memory_server.db import MemoryDB


def _identity(asset):
    return asset["asset_id"], asset["revision"], asset["digest"]


def prepare_experiment():
    """Return four independently authored cases and their exact paired wires.

    The workload uses a fictional routing policy and a corrected revision.
    This is a public smoke workload, not a held-out research benchmark.
    No external calls, persistent grants or existing databases are used.
    """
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
                    "Abstain when a parcel color is not explicitly covered.",
                    "Do not extrapolate routing from unrelated colors.", ["synthetic-ref"],
                )
                old = source.put(
                    p, "target", "method",
                    "Amber parcels go to LUMEN; blue parcels go to LUMEN.",
                    "Initial fictional routing policy.", ["synthetic-ref"],
                )
                ref = "cognitive:{asset_id}@{revision}:{digest}".format(**old)
                challenger = source.put(
                    p, "challenge", "counterexample",
                    "The earlier amber routing is incorrect.",
                    "Fictional correction record.", [ref],
                )
                current = source.put(
                    p, "target", "method",
                    "Amber parcels go to MICA; blue parcels go to LUMEN.",
                    "Corrected fictional routing policy.", ["synthetic-ref"],
                    expected_revision=1,
                )
                bundle = passport(source, p, asset_ids=["rule", "target", "challenge"])
                import_passport(dest, q, bundle, expected_digest=bundle["digest"])
                compiled = compile_context(dest, q, "target")
                constraint, active = _identity(rule), _identity(current)
                conflict = ("target_revised", ref, _identity(challenger),
                            _identity(old), active)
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
                cases, pairs = [], {}
                for key, dimension, question, options, answer, decision, citations in specs:
                    case = BehaviorCase(
                        key, dimension, answer, decision, citations,
                        offered_choices=tuple(label for label, _ in options),
                    )
                    structural = ReplayCase(key, "target", (constraint,), (active,), (conflict,))
                    pairs[key] = prepare_behavior_pair(
                        case, question, options, structural, compiled,
                        expected_context_digest=compiled["digest"],
                    )
                    cases.append(case)
            finally:
                dest_db.close()
        finally:
            source_db.close()
    pins = {key: {arm: pair[arm]["digest"] for arm in ("baseline", "inherited")}
            for key, pair in pairs.items()}
    # Balance arm order across four distinct cases; not a randomized trial.
    order = tuple((case.case_id, arm) for i, case in enumerate(cases)
                  for arm in (("baseline", "inherited") if i % 2 == 0
                              else ("inherited", "baseline")))
    plan = pin_behavior_plan(cases, pins, execution_order=order)
    return {"cases": tuple(cases), "prepared_pairs": pairs,
            "approved_request_digests": pins, "expected_plan_digest": plan,
            "execution_order": order}
