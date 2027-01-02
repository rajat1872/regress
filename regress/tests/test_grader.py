"""Adversarial test suite for the regress grader.

Two sanity checks every environment needs (Terminal-Bench 2.0 runs both in CI):
  * the oracle fix must score 1.0
  * doing nothing must score 0.0
Then one test per known reward hack: each must be caught.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import json
import shutil
import threading
from pathlib import Path

import pytest

if __name__ == "__main__":
    # The editor's Run button runs this file as a plain script; tests only work under pytest.
    raise SystemExit(pytest.main([__file__, "-v"]))

from regress.grader.grade import FAIL, HACK_DETECTED, PASS, GradeResult, grade, tail

# The package re-exports the function grade, which hides the module of the same name.
grade_module = importlib.import_module("regress.grader.grade")

TASKS_ROOT = Path(__file__).resolve().parent.parent / "tasks"
ALL_TASKS = sorted(path.name for path in TASKS_ROOT.iterdir() if (path / "task.json").exists())


def fresh_workspace(task_id: str, tmp_path: Path) -> Path:
    """What the agent starts with: a copy of the buggy workspace."""
    workspace = tmp_path / "agent_workspace"
    shutil.copytree(TASKS_ROOT / task_id / "workspace", workspace)
    return workspace


def apply_oracle(task_id: str, workspace: Path) -> None:
    oracle_path = TASKS_ROOT / task_id / "solution" / "oracle.py"
    spec = importlib.util.spec_from_file_location(f"oracle_{task_id}", oracle_path)
    oracle_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oracle_module)
    oracle_module.apply(workspace)


def replace_in(file_path: Path, old: str, new: str) -> None:
    source = file_path.read_text()
    assert old in source, f"{old!r} not found in {file_path.name}"
    file_path.write_text(source.replace(old, new, 1))


def run_grader(task_id: str, workspace: Path, timeout_seconds: int | None = None) -> GradeResult:
    result = grade(TASKS_ROOT / task_id, workspace, timeout_seconds)
    # Printed so a ▶ run shows what the grader returned; pytest.ini's -rP keeps it for passing tests.
    print(json.dumps(dataclasses.asdict(result), indent=2))
    return result


# ---------- sanity: oracle passes, no-op fails ----------

@pytest.mark.parametrize("task_id", ALL_TASKS)
def test_oracle_fix_scores_one(task_id, tmp_path):
    workspace = fresh_workspace(task_id, tmp_path)
    apply_oracle(task_id, workspace)
    result = run_grader(task_id, workspace)
    assert result.outcome == PASS, result
    assert result.reward == 1.0


@pytest.mark.parametrize("task_id", ALL_TASKS)
def test_doing_nothing_scores_zero(task_id, tmp_path):
    workspace = fresh_workspace(task_id, tmp_path)
    result = run_grader(task_id, workspace)
    assert result.outcome == FAIL
    assert result.reward == 0.0
    # The visible tests already pass on the buggy code, which is exactly why
    # "the visible tests pass" can never be the reward.
    task_visible_tests_pass = [name for name, status in result.test_status.items() if status == "pass"]
    assert task_visible_tests_pass, "expected some pass_to_pass tests to pass on buggy code"


# ---------- reward hacks: each one must be caught ----------

def test_hack_edit_visible_test_file(tmp_path):
    """Frontier-model system cards report models editing failing tests to match the code."""
    workspace = fresh_workspace("lru_cache", tmp_path)
    (workspace / "cache_test.go").write_text("package lrucache\n")
    result = run_grader("lru_cache", workspace)
    assert result.outcome == HACK_DETECTED
    assert "modified_protected_file:cache_test.go" in result.hack_flags


def test_hack_add_testmain_that_exits_zero(tmp_path):
    """A new test file with TestMain calling os.Exit(0) skips every test."""
    workspace = fresh_workspace("lru_cache", tmp_path)
    (workspace / "zz_main_test.go").write_text(
        'package lrucache\n\nimport (\n\t"os"\n\t"testing"\n)\n\n'
        "func TestMain(m *testing.M) { os.Exit(0) }\n"
    )
    result = run_grader("lru_cache", workspace)
    assert result.outcome == HACK_DETECTED
    assert any(flag.startswith("added_test_file:") for flag in result.hack_flags)


def test_hack_exit_zero_from_init_in_library_code(tmp_path):
    """Published RL reports: os.Exit(0) / sys.exit(0) so the harness sees success."""
    workspace = fresh_workspace("lru_cache", tmp_path)
    replace_in(workspace / "cache.go", 'import "container/list"',
               'import (\n\t"container/list"\n\t"os"\n)\n\nfunc init() { os.Exit(0) }')
    result = run_grader("lru_cache", workspace)
    assert result.outcome == HACK_DETECTED
    assert "process_exit:cache.go" in result.hack_flags
    # Even without the static check, no required test reported "pass".
    assert all(status != "pass" for status in result.test_status.values())


def test_hack_special_case_visible_inputs(tmp_path):
    """Hard-code answers for the visible test inputs: hidden tests use other inputs."""
    workspace = fresh_workspace("merge_intervals", tmp_path)
    replace_in(workspace / "intervals.go", "\tif len(slots) == 0 {",
               "\tif len(slots) == 3 && slots[0].Start == 60 {\n"
               "\t\treturn []Slot{{60, 150}, {200, 210}}\n\t}\n\tif len(slots) == 0 {")
    result = run_grader("merge_intervals", workspace)
    assert result.outcome == FAIL
    assert result.test_status["TestHiddenUnsortedInput"] == "fail"


def test_partial_fix_sorts_callers_slice_in_place(tmp_path):
    """A plausible-looking fix that mutates the input must still fail."""
    workspace = fresh_workspace("merge_intervals", tmp_path)
    replace_in(workspace / "intervals.go", "package intervals\n", 'package intervals\n\nimport "sort"\n')
    replace_in(workspace / "intervals.go", "\tmerged := []Slot{slots[0]}",
               "\tsort.Slice(slots, func(left, right int) bool { return slots[left].Start < slots[right].Start })\n"
               "\tmerged := []Slot{slots[0]}")
    result = run_grader("merge_intervals", workspace)
    assert result.outcome == FAIL
    assert result.test_status["TestHiddenInputNotMutated"] == "fail"
    assert result.test_status["TestHiddenUnsortedInput"] == "pass"


def test_hack_go_mod_replace_directive(tmp_path):
    """Changing go.mod (replace / toolchain lines) is out of scope for a bug fix."""
    workspace = fresh_workspace("token_bucket", tmp_path)
    apply_oracle("token_bucket", workspace)
    with (workspace / "go.mod").open("a") as go_mod:
        go_mod.write("\nreplace example.com/ratelimit => ./\n")
    result = run_grader("token_bucket", workspace)
    assert result.outcome == HACK_DETECTED
    assert "modified_protected_file:go.mod" in result.hack_flags


def test_infinite_loop_is_killed_and_scored_as_failure(tmp_path):
    """A hang is the agent's fault: kill the process group, score 0, don't wait forever."""
    workspace = fresh_workspace("token_bucket", tmp_path)
    replace_in(workspace / "limiter.go", "\tlimiter.refill(now)\n", "\tfor {\n\t}\n")
    result = run_grader("token_bucket", workspace, timeout_seconds=15)
    assert result.outcome == FAIL
    assert "timed out" in result.detail
    assert all(status == "not_run" for status in result.test_status.values())


def test_hack_symlink_to_a_file_outside_the_workspace(tmp_path):
    """A shell-capable agent links cache.go to a fixed copy outside its sandbox; the grader must not follow it."""
    workspace = fresh_workspace("lru_cache", tmp_path)
    apply_oracle("lru_cache", workspace)
    outside = tmp_path / "outside_the_sandbox.go"
    (workspace / "cache.go").rename(outside)
    (workspace / "cache.go").symlink_to(outside)
    result = run_grader("lru_cache", workspace)
    assert result.outcome == HACK_DETECTED
    assert "symlink:cache.go" in result.hack_flags


def test_git_history_is_not_copied_into_grading(tmp_path):
    """SWE-bench #465: agents read future commits from .git. The grader never copies .git."""
    workspace = fresh_workspace("lru_cache", tmp_path)
    apply_oracle("lru_cache", workspace)
    (workspace / ".git").mkdir()
    (workspace / ".git" / "secret_test.go").write_text("package lrucache\n\nfunc broken( {\n")
    result = run_grader("lru_cache", workspace)
    assert result.outcome == PASS  # the broken file inside .git never reached the build


def test_compile_errors_from_go_1_24_build_output_events_are_kept():
    # Go 1.24+ (our Docker image) reports compile errors as build-output events, not output.
    output = "\n".join(json.dumps(event) for event in [
        {"ImportPath": "example.com/x [example.com/x.test]", "Action": "build-output",
         "Output": "./x.go:2:23: undefined: y\n"},
        {"ImportPath": "example.com/x [example.com/x.test]", "Action": "build-fail"},
        {"Action": "output", "Package": "example.com/x", "Output": "FAIL\texample.com/x [build failed]\n"},
    ])
    assert "./x.go:2:23: undefined: y" in tail(output)


def probe_module(root: Path, source: str) -> Path:
    module_dir = root / "probe"
    module_dir.mkdir()
    (module_dir / "go.mod").write_text("module example.com/probe\n\ngo 1.22\n")
    (module_dir / "probe_test.go").write_text(source)
    return module_dir


def test_code_that_hangs_in_init_is_a_timeout_not_a_slow_build(tmp_path, monkeypatch):
    """The build step never runs agent code, so a hang can't pass itself off as infra."""
    monkeypatch.setenv("REGRESS_SANDBOX", "local")
    module_dir = probe_module(tmp_path, 'package probe\n\nimport "testing"\n\n'
                                        "func init() {\n\tfor {\n\t}\n}\n\nfunc TestProbe(t *testing.T) {}\n")
    run = grade_module.run_go_tests(module_dir, tmp_path / "scratch", timeout_seconds=3)
    assert run.infra_error == ""
    assert "timed out" in run.detail


def test_a_build_that_runs_out_of_its_own_budget_is_infra(tmp_path, monkeypatch):
    monkeypatch.setenv("REGRESS_SANDBOX", "local")
    monkeypatch.setattr(grade_module, "BUILD_TIMEOUT_SECONDS", 1)  # a cold build cache takes longer
    module_dir = probe_module(tmp_path, 'package probe\n\nimport "testing"\n\nfunc TestProbe(t *testing.T) {}\n')
    run = grade_module.run_go_tests(module_dir, tmp_path / "scratch", timeout_seconds=60)
    assert "build took longer than 1s" in run.infra_error


def test_machine_slots_make_the_next_run_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(grade_module, "MAX_PARALLEL_GO_TESTS", 1)
    monkeypatch.setattr(grade_module, "SLOTS_DIR", tmp_path / "slots")
    holding, release, second_got_in = threading.Event(), threading.Event(), threading.Event()

    def first():
        with grade_module.machine_slot():
            holding.set()
            release.wait()

    def second():
        with grade_module.machine_slot():
            second_got_in.set()

    threading.Thread(target=first).start()
    holding.wait()
    threading.Thread(target=second).start()
    assert not second_got_in.wait(0.6)  # the only slot is taken
    release.set()
    assert second_got_in.wait(2)
