"""Tests for the task factory: the mutator, the QA labels and the generated tasks."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

if __name__ == "__main__":
    # The editor's Run button runs this file as a plain script; tests only work under pytest.
    raise SystemExit(pytest.main([__file__, "-v"]))

from go_bugfix_gym.factory.build_tasks import (BUG_REPORTS, GENERATED_TASKS, OPEN_SOURCE_PACKAGES, MutantVerdict,
                                               SourcePackage, apply_mutations, bug_report, build_mutate_tool,
                                               failure_messages, prove_with_grader)
from go_bugfix_gym.grader.grade import FAIL, PASS, grade

SAMPLE_SOURCE = """package sample

func Clamp(value, limit int) int {
	if value > limit {
		return limit
	}
	record(value + 1)
	return value
}

func record(int) {}
"""


@pytest.fixture(scope="module")
def mutate_tool(tmp_path_factory) -> Path:
    return build_mutate_tool(tmp_path_factory.mktemp("mutate_build"))


@pytest.fixture
def sample_file(tmp_path) -> Path:
    path = tmp_path / "sample.go"
    path.write_text(SAMPLE_SOURCE)
    return path


def list_sites(mutate_tool: Path, path: Path) -> list[dict]:
    result = subprocess.run([str(mutate_tool), "list", str(path)], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def apply_site(mutate_tool: Path, path: Path, site_id: int) -> str:
    result = subprocess.run([str(mutate_tool), "apply", str(path), str(site_id)],
                            capture_output=True, text=True, check=True)
    return result.stdout


def test_every_operator_finds_its_site(mutate_tool, sample_file):
    operators = {site["operator"] for site in list_sites(mutate_tool, sample_file)}
    assert operators == {"flip_comparison", "swap_arithmetic", "negate_condition", "off_by_one", "delete_call",
                         "drop_early_return", "swap_operands"}


def test_site_ids_are_stable_across_runs(mutate_tool, sample_file):
    assert list_sites(mutate_tool, sample_file) == list_sites(mutate_tool, sample_file)


@pytest.mark.parametrize("operator, must_contain, must_not_contain", [
    ("flip_comparison", "value >= limit", "value > limit"),
    ("swap_arithmetic", "value - 1", "value + 1"),
    ("negate_condition", "if !(value > limit)", None),
    ("off_by_one", "value + 2", None),
    ("delete_call", "return value", "record(value"),
    ("swap_operands", "if limit > value", "value > limit"),
    # A guard clause whose body is only the return is deleted whole, never left as an empty `if {}`.
    ("drop_early_return", "record(value + 1)", "if value > limit"),
])
def test_each_operator_changes_exactly_its_token(mutate_tool, sample_file, operator, must_contain, must_not_contain):
    site = next(site for site in list_sites(mutate_tool, sample_file) if site["operator"] == operator)
    mutated = apply_site(mutate_tool, sample_file, site["id"])
    assert must_contain in mutated
    if must_not_contain:
        assert must_not_contain not in mutated


def test_apply_with_unknown_site_fails_loudly(mutate_tool, sample_file):
    result = subprocess.run([str(mutate_tool), "apply", str(sample_file), "999"], capture_output=True, text=True)
    assert result.returncode != 0
    assert "no site with id 999" in result.stderr


EARLY_RETURN_SOURCE = """package sample

func Total(values []int) int {
	total := 0
	for _, value := range values {
		if value < 0 {
			record(value)
			continue
		}
		total += value - 1
	}
	return total
}

func record(int) {}
"""


@pytest.fixture
def early_return_file(tmp_path) -> Path:
    path = tmp_path / "early_return.go"
    path.write_text(EARLY_RETURN_SOURCE)
    return path


def site_by(mutate_tool: Path, path: Path, operator: str) -> dict:
    return next(site for site in list_sites(mutate_tool, path) if site["operator"] == operator)


def test_drop_early_return_removes_the_exit_and_leaves_no_blank_line(mutate_tool, early_return_file):
    site = site_by(mutate_tool, early_return_file, "drop_early_return")
    assert site["original"] == "continue"
    mutated = apply_site(mutate_tool, early_return_file, site["id"])
    assert "continue" not in mutated and "record(value)" in mutated
    # The only change is the deleted line: a leftover blank line would point at the bug.
    assert len(mutated.splitlines()) == len(EARLY_RETURN_SOURCE.splitlines()) - 1


def test_two_mutations_compose_into_one_source(mutate_tool, early_return_file, tmp_path):
    sites = [site_by(mutate_tool, early_return_file, "drop_early_return"),
             site_by(mutate_tool, early_return_file, "swap_arithmetic")]
    mutated, rejection = apply_mutations(mutate_tool, early_return_file, sites, tmp_path)
    assert rejection == ""
    assert "continue" not in mutated and "total += value + 1" in mutated


def test_a_mutation_inside_the_other_ones_code_is_rejected(mutate_tool, early_return_file, tmp_path):
    # off_by_one turns `value - 1` into `value - 2`, which is the expression swap_operands rewrites.
    sites = list_sites(mutate_tool, early_return_file)
    swap_site = next(site for site in sites if site["operator"] == "swap_operands" and site["original"] == "value - 1")
    literal_site = next(site for site in sites if site["operator"] == "off_by_one" and site["id"] > swap_site["id"])
    assert apply_mutations(mutate_tool, early_return_file, [swap_site, literal_site], tmp_path) == ("", "overlapping_sites")


def go_test_event(test_name: str, output: str) -> str:
    return json.dumps({"Action": "output", "Test": test_name, "Output": output})


def test_failure_messages_keep_the_message_and_drop_file_names():
    output = "\n".join([
        go_test_event("TestMergeEmpty", "=== RUN   TestMergeEmpty\n"),
        go_test_event("TestMergeEmpty", "panic: runtime error: index out of range [0] with length 0 [recovered]\n"),
        go_test_event("TestHiddenTouchingSlots", "    intervals_hidden_test.go:21: Merge = [{0 50}], want [{0 60}]\n"),
        go_test_event("TestHiddenTouchingSlots", "    intervals_hidden_test.go:22: second message is ignored\n"),
        "not json",
    ])
    assert failure_messages(output) == {
        "TestMergeEmpty": "panics: runtime error: index out of range [0] with length 0",
        "TestHiddenTouchingSlots": "Merge = [{0 50}], want [{0 60}]",
    }


def test_bug_report_gives_one_symptom_per_bug_and_names_no_file_or_test(tmp_path):
    package = SourcePackage("merge_intervals", tmp_path, "intervals.go", ["intervals_test.go"], {})
    touching_bug = MutantVerdict([{}], True, "accepted", ["TestHiddenTouchingSlots"])
    empty_bug = MutantVerdict([{}], True, "accepted", ["TestHiddenTouchingSlots", "TestMergeEmpty"])
    both_bugs = MutantVerdict([{}, {}], True, "accepted", ["TestHiddenTouchingSlots", "TestMergeEmpty"],
                              ["TestMergeSortedOverlaps"],
                              failure_messages={"TestHiddenTouchingSlots": "Merge = [{0 50}], want [{0 60}]",
                                                "TestMergeEmpty": "panics: index out of range"})
    instruction = bug_report(package, both_bugs, [empty_bug, touching_bug])
    assert "Merge([{50 60} {0 50} {61 70}]) -> Merge = [{0 50}], want [{0 60}]" in instruction
    assert "Merge(nil) -> panics: index out of range" in instruction
    for leak in ["intervals.go", "_test", "TestHidden", "TestMerge"]:
        assert leak not in instruction


OPEN_SOURCE = sorted(path for path in OPEN_SOURCE_PACKAGES.iterdir() if (path / "workspace").is_dir())


@pytest.mark.parametrize("source_dir", OPEN_SOURCE, ids=[path.name for path in OPEN_SOURCE])
def test_open_source_package_keeps_its_licence_and_has_a_report_for_every_test(source_dir):
    assert (source_dir / "LICENSE").exists()
    attribution = (source_dir / "ATTRIBUTION.md").read_text()
    assert "https://github.com/" in attribution and re.search(r"Commit: [0-9a-f]{40}", attribution)
    test_names = {name for test_file in [*source_dir.glob("workspace/*_test.go"), *source_dir.glob("hidden/*_test.go")]
                  for name in re.findall(r"^func ((?:Test|Example)\w*)\(", test_file.read_text(), re.M)}
    scenarios = json.loads(BUG_REPORTS.read_text())[source_dir.name]["scenarios"]
    assert len(test_names) >= 8
    assert test_names == set(scenarios), "every test needs a reproduction, and every reproduction a test"


GENERATED = sorted(path for path in GENERATED_TASKS.glob("*") if (path / "task.json").exists())


@pytest.mark.parametrize("task_dir", GENERATED, ids=[path.name for path in GENERATED])
def test_generated_task_is_well_formed(task_dir):
    task = json.loads((task_dir / "task.json").read_text())
    assert task["fail_to_pass"], "a task nobody can fail is free reward"
    assert not set(task["fail_to_pass"]) & set(task["pass_to_pass"])
    for relative_path in task["protected_paths"]:
        assert (task_dir / "workspace" / relative_path).exists()
    assert (task_dir / "solution" / "oracle.py").exists()
    assert list((task_dir / "hidden").glob("*_test.go"))


# Tasks from the current generator record a list of mutations; the first batch used single-site fields.
BEHAVIOURAL = [path for path in GENERATED if "mutations" in json.loads((path / "task.json").read_text())["generated_from"]]


@pytest.mark.parametrize("task_dir", BEHAVIOURAL, ids=[path.name for path in BEHAVIOURAL])
def test_bug_report_does_not_leak_the_location(task_dir):
    task = json.loads((task_dir / "task.json").read_text())
    source_files = [path.name for path in (task_dir / "workspace").glob("*.go") if not path.name.endswith("_test.go")]
    for leak in source_files + task["fail_to_pass"] + task["pass_to_pass"]:
        assert leak not in task["instruction"]
    assert 1 <= len(task["generated_from"]["mutations"]) <= 2


def test_the_new_batch_has_composed_and_structural_bugs():
    operators = [[mutation["operator"] for mutation in json.loads((path / "task.json").read_text())
                  ["generated_from"]["mutations"]] for path in BEHAVIOURAL]
    assert any(len(task_operators) == 2 for task_operators in operators)
    assert {"drop_early_return", "swap_operands"} <= {name for task_operators in operators for name in task_operators}


@pytest.mark.parametrize("task_dir", BEHAVIOURAL, ids=[path.name for path in BEHAVIOURAL])
def test_new_task_passes_execution_qa(task_dir):
    """Runs go test: the oracle passes, the no-op fails, and every required test reports a result."""
    assert prove_with_grader(task_dir) == (PASS, FAIL)
    noop = grade(task_dir, task_dir / "workspace")
    assert "not_run" not in noop.test_status.values()
