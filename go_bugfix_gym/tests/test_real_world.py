"""The Multi-SWE-bench loader, on a tiny hand-made instance (not real data).

The fake instance has the Multi-SWE-bench schema and a real git history: a Go module with a
geometry package whose Perimeter is wrong. Its test_patch adds a table test with subtests, its
fix_patch fixes the bug. A second package's test is listed as pass-to-pass but is never run, and
cmd/main.go uses os.Exit and os.Args, which the hack scan must leave alone because the agent
didn't write them. The built task then goes through the real grader and the baselines runner.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

if __name__ == "__main__":
    # The editor's Run button runs this file as a plain script; tests only work under pytest.
    raise SystemExit(pytest.main([__file__, "-v"]))

from go_bugfix_gym.baselines.run_baselines import run
from go_bugfix_gym.real_world.convert import (
    build_task, check_task, choose_subset, must_pass_tests, unsupported_reasons,
)

BASE_FILES = {
    "go.mod": "module example.com/shapes\n\ngo 1.21\n",
    "geometry/rect.go": (
        "package geometry\n\n"
        "// Rect is an axis-aligned rectangle.\n"
        "type Rect struct{ Width, Height int }\n\n"
        "// Area returns the area of r.\n"
        "func (r Rect) Area() int { return r.Width * r.Height }\n\n"
        "// Perimeter returns the length of r's border.\n"
        "func (r Rect) Perimeter() int { return r.Width + r.Height }\n"
    ),
    "geometry/rect_test.go": (
        "package geometry\n\n"
        'import "testing"\n\n'
        "func TestArea(t *testing.T) {\n"
        "\tif got := (Rect{2, 3}).Area(); got != 6 {\n"
        '\t\tt.Fatalf("Area() = %d, want 6", got)\n'
        "\t}\n"
        "}\n"
    ),
    "units/units.go": "package units\n\n// CentimetresToMetres converts a length.\nfunc CentimetresToMetres(cm float64) float64 { return cm / 100 }\n",
    "units/units_test.go": (
        "package units\n\n"
        'import "testing"\n\n'
        "func TestCentimetresToMetres(t *testing.T) {\n"
        "\tif CentimetresToMetres(250) != 2.5 {\n"
        '\t\tt.Fatal("250 cm is 2.5 m")\n'
        "\t}\n"
        "}\n"
    ),
    "cmd/shapes/main.go": (
        "package main\n\n"
        'import (\n\t"fmt"\n\t"os"\n\n\t"example.com/shapes/geometry"\n)\n\n'
        "func main() {\n"
        "\tif len(os.Args) != 1 {\n"
        '\t\tfmt.Println("usage: shapes")\n'
        "\t\tos.Exit(2)\n"
        "\t}\n"
        "\tfmt.Println(geometry.Rect{Width: 2, Height: 3}.Perimeter())\n"
        "}\n"
    ),
}

NEW_TEST = (
    "\nfunc TestPerimeter(t *testing.T) {\n"
    "\tcases := []struct {\n\t\tname string\n\t\trect Rect\n\t\twant int\n\t}{\n"
    '\t\t{"square", Rect{2, 2}, 8},\n'
    '\t\t{"wide rectangle", Rect{5, 1}, 12},\n'
    "\t}\n"
    "\tfor _, tc := range cases {\n"
    "\t\tt.Run(tc.name, func(t *testing.T) {\n"
    "\t\t\tif got := tc.rect.Perimeter(); got != tc.want {\n"
    '\t\t\t\tt.Fatalf("Perimeter() = %d, want %d", got, tc.want)\n'
    "\t\t\t}\n"
    "\t\t})\n"
    "\t}\n"
    "}\n"
)
BUGGY_LINE = "func (r Rect) Perimeter() int { return r.Width + r.Height }"
FIXED_LINE = "func (r Rect) Perimeter() int { return 2 * (r.Width + r.Height) }"


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *arguments],
                          cwd=repo, check=True, capture_output=True, text=True).stdout


def make_fake_instance(clones_root: Path) -> dict:
    """A git repo in the loader's clone cache, and an instance pointing at its base commit."""
    repo = clones_root / "fakeorg__shapes"
    for relative_path, content in BASE_FILES.items():
        (repo / relative_path).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative_path).write_text(content)
    git(repo, "init", "--quiet")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "base")
    base_sha = git(repo, "rev-parse", "HEAD").strip()

    # The PR, as two diffs against the base commit; then the clone goes back to the base.
    test_file, source_file = repo / "geometry/rect_test.go", repo / "geometry/rect.go"
    test_file.write_text(test_file.read_text() + NEW_TEST)
    source_file.write_text(source_file.read_text().replace(BUGGY_LINE, FIXED_LINE))
    test_patch = git(repo, "diff", "--", "geometry/rect_test.go")
    fix_patch = git(repo, "diff", "--", "geometry/rect.go")
    git(repo, "checkout", "--quiet", "--", ".")

    def statuses(run: str, test: str, fix: str) -> dict:
        return {"run": run, "test": test, "fix": fix}

    return {
        "org": "fakeorg", "repo": "shapes", "number": 7, "state": "closed",
        "title": "Fix Perimeter", "body": "Doubles the sum.",
        "base": {"label": "fakeorg:main", "ref": "main", "sha": base_sha},
        "resolved_issues": [{"number": 6, "title": "Perimeter of a 2x2 square is 4",
                             "body": "Rect{2, 2}.Perimeter() returns 4; a square with side 2 has perimeter 8."}],
        "fix_patch": fix_patch,
        "test_patch": test_patch,
        "fixed_tests": {},
        "p2p_tests": {"TestArea": statuses("PASS", "PASS", "PASS"),
                      "TestCentimetresToMetres": statuses("PASS", "PASS", "PASS")},
        "f2p_tests": {"TestPerimeter": statuses("NONE", "FAIL", "PASS"),
                      "TestPerimeter/square": statuses("NONE", "FAIL", "PASS"),
                      "TestPerimeter/wide_rectangle": statuses("NONE", "FAIL", "PASS")},
        "s2p_tests": {},
        "n2p_tests": {},
        "run_result": {"passed_count": 2, "failed_count": 0, "skipped_count": 0,
                       "passed_tests": ["TestArea", "TestCentimetresToMetres"], "failed_tests": [], "skipped_tests": []},
        "test_patch_result": {"passed_count": 2, "failed_count": 3, "skipped_count": 0,
                              "passed_tests": ["TestArea", "TestCentimetresToMetres"],
                              "failed_tests": ["TestPerimeter", "TestPerimeter/square", "TestPerimeter/wide_rectangle"],
                              "skipped_tests": []},
        "fix_patch_result": {"passed_count": 5, "failed_count": 0, "skipped_count": 0,
                             "passed_tests": ["TestArea", "TestCentimetresToMetres", "TestPerimeter",
                                              "TestPerimeter/square", "TestPerimeter/wide_rectangle"],
                             "failed_tests": [], "skipped_tests": []},
        "instance_id": "fakeorg__shapes-7",
        "hints": "No new identifiers.",
    }


@pytest.fixture
def built_task(tmp_path) -> tuple[dict, Path]:
    instance = make_fake_instance(tmp_path / "clones")
    return instance, build_task(instance, tasks_root=tmp_path / "tasks", clones_root=tmp_path / "clones")


def test_conversion_writes_the_task_format(built_task):
    instance, task_dir = built_task
    task = json.loads((task_dir / "task.json").read_text())

    assert task["task_id"] == "fakeorg__shapes-7"
    assert task["fail_to_pass"] == ["TestPerimeter", "TestPerimeter/square", "TestPerimeter/wide_rectangle"]
    # TestCentimetresToMetres lives in units/, which isn't run, so it can't be required.
    assert task["pass_to_pass"] == ["TestArea"]
    assert task["test_packages"] == ["./geometry"]
    assert task["protected_paths"] == ["go.mod", "geometry/rect_test.go"]
    assert "Perimeter of a 2x2 square is 4" in task["instruction"]
    assert "Doubles the sum" not in task["instruction"]  # the PR body describes the fix
    assert task["source"]["base_sha"] == instance["base"]["sha"]

    workspace = task_dir / "workspace"
    assert not (workspace / ".git").exists()
    assert BUGGY_LINE in (workspace / "geometry/rect.go").read_text()
    assert "TestPerimeter" not in (workspace / "geometry/rect_test.go").read_text()
    assert "TestPerimeter" in (task_dir / "hidden/geometry/rect_test.go").read_text()
    assert (task_dir / "solution/fix.patch").read_text() == instance["fix_patch"]


def test_oracle_passes_and_untouched_workspace_fails(built_task):
    _, task_dir = built_task
    problems, _ = check_task(task_dir)
    assert problems == []


def test_baselines_runner_accepts_the_task(built_task, tmp_path):
    _, task_dir = built_task
    rows = run(["noop", "replay_known_fix"], [task_dir], 1, tmp_path / "results" / "rollouts.jsonl")
    assert {row["policy"]: (row["outcome"], row["reward"]) for row in rows} == {
        "noop": ("FAIL", 0.0), "replay_known_fix": ("PASS", 1.0)}


def test_unsupported_instances_are_left_out_of_the_subset(tmp_path):
    instance = make_fake_instance(tmp_path / "clones")
    dependency_change = {**instance, "instance_id": "fakeorg__shapes-8",
                         "fix_patch": instance["fix_patch"] + "diff --git a/go.mod b/go.mod\n"}
    no_issue = {**instance, "instance_id": "fakeorg__shapes-9", "resolved_issues": []}

    assert unsupported_reasons(instance) == []
    assert unsupported_reasons(dependency_change) == ["changes dependencies (go.mod)"]
    assert [chosen["instance_id"] for chosen in choose_subset([dependency_change, no_issue, instance])] == [
        "fakeorg__shapes-7"]


def test_skip_and_new_tests_count_as_fail_to_pass():
    instance = {"f2p_tests": {"TestA": {}}, "s2p_tests": {"TestB": {}}, "n2p_tests": {"TestC": {}},
                "p2p_tests": {"TestD": {}}}
    assert must_pass_tests(instance) == ["TestA", "TestB", "TestC"]
