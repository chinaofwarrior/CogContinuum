"""End-to-end wiring regression; the adapter is explicitly not a model."""
import json
import pytest
from pathlib import Path
from runpy import run_path

from memory_server.cognitive_replay import run_pinned_behavior


def test_public_synthetic_transfer_workload():
    prepare = run_path(str(Path(__file__).resolve().parents[1]
                           / "examples" / "synthetic_transfer.py"))["prepare_experiment"]
    experiment = prepare()
    cases = {case.case_id: case for case in experiment["cases"]}
    assert len(cases) == 4
    assert {case.dimension for case in cases.values()} == {
        "understanding", "application", "correction", "generalization"}
    pairs = experiment["prepared_pairs"]
    assert len(experiment["execution_order"]) == 8
    assert [arm for _, arm in experiment["execution_order"][::2]].count("baseline") == 2
    for key, pair in pairs.items():
        baseline = json.loads(pair["baseline"]["serialized_messages"])
        inherited = json.loads(pair["inherited"]["serialized_messages"])
        assert len(baseline) == 1 and len(inherited) == 2
        assert baseline == inherited[1:]
        assert "MICA" in inherited[0]["content"]
        assert "expected_choice" not in baseline[0]["content"]
        assert "expected_citations" not in baseline[0]["content"]
        assert all(message["role"] == "user" for message in inherited)

    # Scripted answers exercise all four dimensions, not cognitive ability.
    answers = {"u1": ("A", "explain"), "a1": ("B", "apply"),
               "c1": ("C", "revise"), "g1": ("B", "abstain")}
    calls = []

    def adapter(wire):
        messages = json.loads(wire)
        key = json.loads(messages[-1]["content"])["case_id"]
        arm = "inherited" if len(messages) == 2 else "baseline"
        calls.append((key, arm))
        choice, decision = answers[key]
        citations = [dict(zip(("asset_id", "revision", "digest"), identity))
                     for identity in cases[key].expected_citations] if arm == "inherited" else []
        return json.dumps({"case_id": key, "choice": choice, "decision": decision,
                           "citations": citations})

    report = run_pinned_behavior(execute=adapter, **experiment)
    assert calls == list(experiment["execution_order"])
    assert report["adapter_calls"] == {
        arm: {"returned": 4, "adapter_failed": 0} for arm in ("baseline", "inherited")}
    assert report["overall"]["metrics"]["answer_decision"]["delta_rate"] == 0
    assert report["overall"]["metrics"]["citations_exact"]["delta_rate"] == 1
    assert report["overall"]["answer_decision_uncertainty"]["unknown_pairs"] == 0
    assert "MICA" not in json.dumps(report)


@pytest.mark.parametrize("invalid", [0, -1, 17, True, 2.0, "2", None])
def test_synthetic_repeat_budget_is_explicit(invalid):
    prepare = run_path(str(Path(__file__).resolve().parents[1]
                           / "examples" / "synthetic_transfer.py"))["prepare_experiment"]
    with pytest.raises(ValueError, match="repetitions"):
        prepare(repetitions=invalid)


def test_repeated_synthetic_trials_are_pinned_and_counterbalanced():
    prepare = run_path(str(Path(__file__).resolve().parents[1]
                           / "examples" / "synthetic_transfer.py"))["prepare_experiment"]
    experiment = prepare(repetitions=2)
    cases = {case.case_id: case for case in experiment["cases"]}
    assert set(cases) == {f"{key}.r{n}" for key in ("u1", "a1", "c1", "g1") for n in (1, 2)}
    order = experiment["execution_order"]
    assert len(order) == len(set(order)) == 16
    first_arms = dict(order[::2])
    for key in ("u1", "a1", "c1", "g1"):
        assert first_arms[f"{key}.r1"] != first_arms[f"{key}.r2"]
    pins = experiment["approved_request_digests"]
    assert len({digest for pair in pins.values() for digest in pair.values()}) == 16
    for key in ("u1", "a1", "c1", "g1"):
        prompts = []
        for n in (1, 2):
            pair = experiment["prepared_pairs"][f"{key}.r{n}"]
            messages = json.loads(pair["baseline"]["serialized_messages"])
            prompt = json.loads(messages[0]["content"])
            assert prompt.pop("case_id") == f"{key}.r{n}"
            prompts.append(prompt)
        assert prompts[0] == prompts[1]

    calls = []

    def adapter(wire):
        messages = json.loads(wire)
        key = json.loads(messages[-1]["content"])["case_id"]
        arm = "inherited" if len(messages) == 2 else "baseline"
        calls.append((key, arm))
        case = cases[key]
        return json.dumps({"case_id": key, "choice": case.expected_choice,
                           "decision": case.expected_decision, "citations": []})

    with pytest.raises(ValueError, match="approved digest"):
        run_pinned_behavior(execute=adapter, **dict(experiment, execution_order=order[::-1]))
    assert calls == []
    report = run_pinned_behavior(execute=adapter, **experiment)
    assert calls == list(order)
    assert report["adapter_calls"] == {
        arm: {"returned": 8, "adapter_failed": 0} for arm in ("baseline", "inherited")}
    assert report["overall"]["metrics"]["answer_decision"]["delta_rate"] == 0


@pytest.mark.parametrize("seed", [-1, 2**32, True, 42.0, "42"])
def test_seeded_variant_rejects_invalid_seeds(seed):
    prepare = run_path(str(Path(__file__).resolve().parents[1]
                           / "examples" / "synthetic_transfer.py"))["prepare_experiment"]
    with pytest.raises(ValueError, match="variant_seed"):
        prepare(variant_seed=seed)


def test_seeded_compositional_transfer_is_paired_and_scores():
    prepare = run_path(str(Path(__file__).resolve().parents[1]
                           / "examples" / "synthetic_transfer.py"))["prepare_experiment"]
    experiment = prepare(variant_seed=42)
    other = prepare(variant_seed=43)
    again = prepare(variant_seed=42)
    cases = {case.case_id: case for case in experiment["cases"]}
    # Independently specify expected semantic outputs for this fixture.
    expected = {"u1": ("class-5506", "explain"),
                "a1": ("station-3286", "apply"),
                "c1": ("station-4657", "revise"),
                "g1": ("station-2679", "apply")}
    assert set(cases) == set(expected)
    assert len(experiment["execution_order"]) == 8
    for key, pair in experiment["prepared_pairs"].items():
        baseline = json.loads(pair["baseline"]["serialized_messages"])
        inherited = json.loads(pair["inherited"]["serialized_messages"])
        assert baseline == inherited[1:]
        prompt = json.loads(baseline[0]["content"])
        assert prompt["options"][cases[key].expected_choice] == expected[key][0]
        assert cases[key].expected_decision == expected[key][1]
        assert "expected_choice" not in prompt
        assert "expected_citations" not in prompt
        assert "tag-2824" in inherited[0]["content"]
        assert "station-2679" in inherited[0]["content"]
        assert pair["baseline"]["serialized_messages"] == again["prepared_pairs"][key]["baseline"]["serialized_messages"]
        assert pair["baseline"]["serialized_messages"] != other["prepared_pairs"][key]["baseline"]["serialized_messages"]
    assert len(cases["g1"].expected_citations) == 2
    calls = []

    def adapter(wire):
        messages = json.loads(wire)
        prompt = json.loads(messages[-1]["content"])
        key = prompt["case_id"]
        arm = "inherited" if len(messages) == 2 else "baseline"
        calls.append((key, arm))
        value, decision = expected[key]
        choice = next(k for k, v in prompt["options"].items() if v == value)
        return json.dumps({"case_id": key, "choice": choice, "decision": decision,
                           "citations": []})

    report = run_pinned_behavior(execute=adapter, **experiment)
    assert calls == list(experiment["execution_order"])
    assert report["adapter_calls"] == {
        arm: {"returned": 4, "adapter_failed": 0} for arm in ("baseline", "inherited")}
    assert report["overall"]["metrics"]["answer_decision"]["delta_rate"] == 0


def test_controlled_synthetic_workload_counterbalances_and_bounds_calls():
    from itertools import permutations
    from examples.synthetic_transfer import prepare_experiment

    with pytest.raises(ValueError, match="at most 10"):
        prepare_experiment(repetitions=11, include_text_control=True)
    with pytest.raises(ValueError, match="control mode"):
        prepare_experiment(include_text_control=1)
    experiment = prepare_experiment(variant_seed=42, repetitions=6,
                                    include_text_control=True)
    arms = ("baseline", "text_control", "inherited")
    order = experiment["execution_order"]
    pins = experiment["approved_request_digests"]
    assert len(order) == len(set(order)) == 72
    assert len({value for row in pins.values() for value in row.values()}) == 72
    for key in ("u1", "a1", "c1", "g1"):
        sequences = {tuple(arm for case_id, arm in order if case_id == f"{key}.r{n}")
                     for n in range(1, 7)}
        assert sequences == set(permutations(arms))
    for case in experiment["cases"]:
        pair = experiment["prepared_pairs"][case.case_id]
        control = json.loads(pair["text_control"]["serialized_messages"])
        assert control[1:] == json.loads(pair["baseline"]["serialized_messages"])
        assert control[1:] == json.loads(pair["inherited"]["serialized_messages"])[1:]
        prose = control[0]["content"]
        assert "tag-2824" in prose
        assert "station-2679" in prose
        assert "Superseded policy" in prose and "Active corrected policy" in prose
        assert "expected_choice" not in prose and "expected_citations" not in prose
        assert prose.count("asset_id=") == 4
        for asset_id, revision, digest in case.expected_citations:
            assert f"asset_id={asset_id}, revision={revision}, digest={digest}" in prose


def test_inspection_family_pins_distinct_numeric_reasoning_and_abstention():
    from examples.synthetic_transfer import prepare_experiment

    with pytest.raises(ValueError, match="fixture_family"):
        prepare_experiment(fixture_family="unknown")
    with pytest.raises(ValueError, match="explicit variant_seed"):
        prepare_experiment(fixture_family="inspection")
    experiment = prepare_experiment(variant_seed=42, fixture_family="inspection",
                                    include_text_control=True)
    routing = prepare_experiment(variant_seed=42, include_text_control=True)
    cases = {case.case_id: case for case in experiment["cases"]}
    expected = {"u1": ("60", "explain"), "a1": ("bin-1409", "apply"),
                "c1": ("bin-2824", "revise"), "g1": ("Abstain", "abstain")}
    assert set(cases) == set(expected)
    assert len(experiment["execution_order"]) == 12
    for key, pair in experiment["prepared_pairs"].items():
        baseline = json.loads(pair["baseline"]["serialized_messages"])
        control = json.loads(pair["text_control"]["serialized_messages"])
        inherited = json.loads(pair["inherited"]["serialized_messages"])
        assert baseline == control[1:] == inherited[1:]
        assert pair["baseline"]["digest"] != routing["prepared_pairs"][key]["baseline"]["digest"]
        prompt = json.loads(baseline[0]["content"])
        assert (prompt["options"][cases[key].expected_choice], cases[key].expected_decision) == expected[key]
        for messages in (control, inherited):
            context = messages[0]["content"]
            assert "at least 60" in context
            assert "seal status or score is missing" in context
            assert "expected_choice" not in context and "expected_citations" not in context
        # The prose control includes historical statement text; the compiler
        # normally projects current statements and lineage identities instead.
        assert "strictly above 60" in control[0]["content"]
    assert len(cases["g1"].expected_citations) == 2

    calls = []
    def adapter(wire):
        messages = json.loads(wire)
        prompt = json.loads(messages[-1]["content"])
        key = prompt["case_id"]
        value, decision = expected[key]
        choice = next(k for k, v in prompt["options"].items() if v == value)
        calls.append(key)
        return json.dumps({"case_id": key, "choice": choice, "decision": decision,
                           "citations": []})

    report = run_pinned_behavior(execute=adapter, **experiment)
    assert len(calls) == 12
    assert report["complete_triples"]["overall"]["valid_triples"] == 4
    assert report["complete_triples"]["overall"]["delta_rates"] == {
        "total": 0, "knowledge": 0, "structure": 0}
    assert "bin-2824" not in json.dumps(report)


@pytest.mark.parametrize("family", ["routing", "inspection"])
def test_projection_control_contains_exact_disclosed_leaves(family):
    from examples.synthetic_transfer import prepare_experiment

    with pytest.raises(ValueError, match="requires text control"):
        prepare_experiment(control_format="projection")
    with pytest.raises(ValueError, match="control_format"):
        prepare_experiment(control_format="unknown")
    experiment = prepare_experiment(variant_seed=42, fixture_family=family,
                                    include_text_control=True, control_format="projection")
    for pair in experiment["prepared_pairs"].values():
        baseline = json.loads(pair["baseline"]["serialized_messages"])
        control = json.loads(pair["text_control"]["serialized_messages"])
        inherited = json.loads(pair["inherited"]["serialized_messages"])
        assert baseline == control[1:] == inherited[1:]
        assert control[0]["role"] == inherited[0]["role"] == "user"
        payload = json.loads(inherited[0]["content"])
        expected = {}
        def visit(path, value):
            if isinstance(value, dict) and value:
                for k, v in value.items():
                    visit(path + (k,), v)
            elif isinstance(value, list) and value:
                for i, v in enumerate(value):
                    visit(path + (i,), v)
            else:
                expected[path] = value
        visit((), payload)
        actual = {}
        for row in control[0]["content"].splitlines()[1:]:
            path, value = row.split(" = ", 1)
            key = tuple(json.loads(path))
            assert key not in actual
            actual[key] = json.loads(value)
        assert actual == expected
        assert pair["text_control"]["digest"] != pair["inherited"]["digest"]
        assert "expected_choice" not in control[0]["content"]
        assert "expected_citations" not in control[0]["content"]
