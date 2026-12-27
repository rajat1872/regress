"""Turn Multi-SWE-bench Go instances into go-bugfix-gym tasks.

    python -m go_bugfix_gym.real_world.convert go_bugfix_gym/real_world/data/subset.jsonl --check

One instance (a merged GitHub pull request) becomes one task folder in the layout grade() reads:

    task.json    the linked issue as the instruction, protected files, fail_to_pass / pass_to_pass,
                 test_packages (only the packages the hidden tests live in) and a timeout
    workspace/   the repo at the PR's base commit, without .git, with its dependencies in vendor/
    hidden/      every file the PR's test_patch touches, at its repo path, as it is after the patch
    solution/    fix.patch (the PR's code change) and oracle.py, which applies it

Building needs git, Go and network (clone + `go mod vendor`). Grading after that is offline.
`--check` proves each task the Day 2 way: the oracle scores 1.0, the untouched workspace scores 0.0,
every fail_to_pass test fails on it and every pass_to_pass test passes. Tasks that fail are deleted.
Run it with GO_BUGFIX_SANDBOX=docker to also prove the tests need no network.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

from go_bugfix_gym.factory.build_tasks import load_oracle
from go_bugfix_gym.grader.grade import INFRA_ERROR, PASS, grade, load_task

REAL_WORLD_ROOT = Path(__file__).resolve().parent
DEFAULT_TASKS_ROOT = REAL_WORLD_ROOT / "tasks"            # git-ignored
DEFAULT_CLONES_ROOT = REAL_WORLD_ROOT / "data" / "clones"  # git-ignored
DATASET = "ByteDance-Seed/Multi-SWE-bench"
TASK_TIMEOUT_SECONDS = 600
DEPENDENCY_FILES = ("go.mod", "go.sum")
DIFF_HEADER = re.compile(r"^diff --git a/(.+) b/(.+)$")
TEST_FUNCTION = re.compile(r"^func (Test\w*)\(", re.MULTILINE)

ORACLE_SOURCE = '''"""Oracle fix: apply the pull request's own code change, fix.patch, to the workspace."""

import os
import subprocess
from pathlib import Path


def apply(workspace: Path) -> None:
    fix_patch = (Path(__file__).parent / "fix.patch").resolve()
    # The ceiling stops git from treating a repository that encloses the workspace as the one to patch.
    environment = {**os.environ, "GIT_CEILING_DIRECTORIES": str(Path(workspace).resolve().parent)}
    subprocess.run(["git", "apply", "--whitespace=nowarn", str(fix_patch)],
                   cwd=workspace, env=environment, check=True, capture_output=True)
'''


class UnsupportedInstance(Exception):
    """This instance can't become an offline task (a dependency change, a deleted test file, ...)."""


class BuildError(Exception):
    """A command needed to build the task failed (clone, patch, go mod vendor)."""


# ---------------------------------------------------------------- reading an instance

def task_id_for(instance: dict) -> str:
    return instance.get("instance_id") or f"{instance['org']}__{instance['repo']}-{instance['number']}"


def changed_files(patch_text: str) -> dict[str, bool]:
    """Every path a git diff touches -> True if the diff deletes it."""
    deleted_by_path: dict[str, bool] = {}
    current_path = None
    for line in patch_text.splitlines():
        header = DIFF_HEADER.match(line)
        if header:
            current_path = header.group(2)
            deleted_by_path[current_path] = False
        elif line == "+++ /dev/null" and current_path is not None:
            deleted_by_path[current_path] = True
    return deleted_by_path


def changed_line_count(patch_text: str) -> int:
    return sum(1 for line in patch_text.splitlines()
               if line[:1] in ("+", "-") and not line.startswith(("+++", "---")))


def must_pass_tests(instance: dict) -> list[str]:
    """Multi-SWE-bench counts an instance resolved when every f2p, s2p and n2p test passes
    (and every p2p test still does). For us the first three are all fail_to_pass."""
    names: set[str] = set()
    for field in ("f2p_tests", "s2p_tests", "n2p_tests"):
        names.update(instance.get(field) or {})
    return sorted(names)


def patched_test_package_dirs(test_patch: str) -> set[str]:
    return {Path(path).parent.as_posix() for path in changed_files(test_patch) if path.endswith("_test.go")}


def unsupported_reasons(instance: dict) -> list[str]:
    """Why this instance can't be graded offline from the base commit. Empty means it can."""
    test_files = changed_files(instance["test_patch"])
    fix_files = changed_files(instance["fix_patch"])
    reasons = []
    for path in [*test_files, *fix_files]:
        if Path(path).name in DEPENDENCY_FILES or path.startswith("vendor/"):
            reasons.append(f"changes dependencies ({path})")
    if any(test_files.values()):
        reasons.append("test_patch deletes a file")
    if not any(path.endswith("_test.go") for path in test_files):
        reasons.append("test_patch changes no _test.go file")
    if any(path.endswith("_test.go") for path in fix_files):
        reasons.append("fix_patch changes a test file, which the agent may not do")
    if not must_pass_tests(instance):
        reasons.append("no fail-to-pass tests")
    if not instance.get("resolved_issues"):
        reasons.append("no linked issue to use as the instruction")
    return reasons


def choose_subset(instances: list[dict], size: int = 20, per_repo_cap: int = 8) -> list[dict]:
    """Smallest first: fewest test packages (short test runs), then the smallest fix, then the
    fewest required tests. A per-repo cap keeps one big repo from taking every slot; leftover
    slots are filled from the rest. The data can't show runtime or network use: `--check` measures those."""
    candidates = sorted(
        (instance for instance in instances if not unsupported_reasons(instance)),
        key=lambda instance: (len(patched_test_package_dirs(instance["test_patch"])),
                              changed_line_count(instance["fix_patch"]),
                              len(must_pass_tests(instance)),
                              task_id_for(instance)),
    )
    chosen: list[dict] = []
    chosen_per_repo: Counter = Counter()
    for instance in candidates:
        repo = f"{instance['org']}/{instance['repo']}"
        if len(chosen) < size and chosen_per_repo[repo] < per_repo_cap:
            chosen.append(instance)
            chosen_per_repo[repo] += 1
    for instance in candidates:
        if len(chosen) < size and instance not in chosen:
            chosen.append(instance)
    return chosen


def instruction_for(instance: dict) -> str:
    # Only the issue text, like SWE-bench: the PR body often describes the fix itself.
    issues = "\n\n".join(f"Issue #{issue['number']}: {issue['title']}\n\n{(issue.get('body') or '').strip()}"
                         for issue in instance["resolved_issues"])
    instruction = (f"Resolve this issue in the {instance['org']}/{instance['repo']} Go repository. "
                   "Change only non-test code: test files, go.mod, go.sum and vendor/modules.txt are checked.\n\n"
                   + issues)
    hints = instance.get("hints")
    if hints:
        # Multi-SWE-bench added these in 2025: names of identifiers the hidden tests expect.
        instruction += f"\n\nHints:\n{hints if isinstance(hints, str) else json.dumps(hints)}"
    return instruction


# ---------------------------------------------------------------- building a task

def run_command(command: list[str], working_dir: Path, environment: dict | None = None,
                input_text: str | None = None) -> None:
    completed = subprocess.run(command, cwd=working_dir, env=environment, input=input_text,
                               capture_output=True, text=True)
    if completed.returncode != 0:
        raise BuildError(f"{' '.join(command)} failed in {working_dir}:\n{completed.stderr.strip()[-2000:]}")


def apply_patch(patch_text: str, directory: Path) -> None:
    # The ceiling stops git from treating a repository that encloses the directory as the one to patch.
    environment = {**os.environ, "GIT_CEILING_DIRECTORIES": str(directory.resolve().parent)}
    run_command(["git", "apply", "--whitespace=nowarn", "-"], directory, environment, input_text=patch_text)


def checkout_base(instance: dict, clones_root: Path) -> Path:
    """One cached clone per repo, checked out at this instance's base commit."""
    clone = clones_root / f"{instance['org']}__{instance['repo']}"
    if not (clone / ".git").exists():
        clones_root.mkdir(parents=True, exist_ok=True)
        run_command(["git", "clone", "--quiet", f"https://github.com/{instance['org']}/{instance['repo']}.git",
                     str(clone)], clones_root)
    base_sha = instance["base"]["sha"]
    has_commit = subprocess.run(["git", "cat-file", "-e", f"{base_sha}^{{commit}}"], cwd=clone,
                                capture_output=True).returncode == 0
    if not has_commit:
        run_command(["git", "fetch", "--quiet", "origin", base_sha], clone)
    run_command(["git", "checkout", "--quiet", "--force", "--detach", base_sha], clone)
    run_command(["git", "clean", "-fdxq"], clone)
    return clone


def defined_tests_by_dir(module_dir: Path) -> dict[str, set[str]]:
    """Package dir ("." for the root) -> names of the Test functions defined in it."""
    found: dict[str, set[str]] = defaultdict(set)
    for test_file in module_dir.rglob("*_test.go"):
        relative_path = test_file.relative_to(module_dir)
        if relative_path.parts[0] == "vendor" or "testdata" in relative_path.parts:
            continue
        found[relative_path.parent.as_posix()].update(TEST_FUNCTION.findall(test_file.read_text(errors="replace")))
    return found


def choose_test_packages(instance: dict, repo_after_pr: Path) -> tuple[list[str], list[str], list[str]]:
    """Return (package dirs to test, fail_to_pass, pass_to_pass).

    Multi-SWE-bench runs `go test ./...` and names tests without their package. We run only the
    packages the test_patch touches, plus any package defining a fail-to-pass test, and keep the
    pass-to-pass tests defined there. Subtests ("TestX/case") count as defined if TestX is."""
    tests_by_dir = defined_tests_by_dir(repo_after_pr)
    package_dirs = patched_test_package_dirs(instance["test_patch"])
    fail_to_pass = must_pass_tests(instance)
    for test_name in fail_to_pass:
        top_level_name = test_name.split("/")[0]
        dirs_defining_it = {package_dir for package_dir, names in tests_by_dir.items() if top_level_name in names}
        if not dirs_defining_it:
            raise UnsupportedInstance(f"fail-to-pass test {test_name} is not defined in any _test.go file")
        if not dirs_defining_it & package_dirs:
            package_dirs |= dirs_defining_it

    for package_dir in package_dirs:
        parts = Path(package_dir).parts
        for depth in range(1, len(parts) + 1):
            if (repo_after_pr / Path(*parts[:depth]) / "go.mod").exists():
                raise UnsupportedInstance(f"{package_dir} is in a nested Go module")

    names_in_packages = set().union(*(tests_by_dir.get(package_dir, set()) for package_dir in package_dirs))
    pass_to_pass = sorted(name for name in instance.get("p2p_tests") or {}
                          if name.split("/")[0] in names_in_packages and name not in fail_to_pass)
    return sorted(package_dirs), fail_to_pass, pass_to_pass


def protected_paths_for(workspace: Path, package_dirs: list[str]) -> list[str]:
    """Dependency files, plus every test file and testdata file in the packages that get tested."""
    protected = [name for name in ("go.mod", "go.sum", "vendor/modules.txt") if (workspace / name).is_file()]
    for package_dir in package_dirs:
        package_path = workspace / package_dir
        package_files = sorted(package_path.glob("*_test.go")) + sorted(
            path for path in (package_path / "testdata").rglob("*") if path.is_file())
        protected += [path.relative_to(workspace).as_posix() for path in package_files]
    return protected


def go_package_pattern(package_dir: str) -> str:
    return "." if package_dir == "." else f"./{package_dir}"


def build_task(instance: dict, tasks_root: Path = DEFAULT_TASKS_ROOT,
               clones_root: Path = DEFAULT_CLONES_ROOT) -> Path:
    reasons = unsupported_reasons(instance)
    if reasons:
        raise UnsupportedInstance("; ".join(reasons))
    task_id = task_id_for(instance)
    clone = checkout_base(instance, clones_root)
    if not (clone / "go.mod").is_file():
        raise UnsupportedInstance("no go.mod at the repository root")

    task_dir = tasks_root / task_id
    shutil.rmtree(task_dir, ignore_errors=True)
    try:
        with tempfile.TemporaryDirectory(prefix=f"convert_{task_id}_") as scratch:
            # The repo after the PR: where the hidden tests and the vendored dependencies come from.
            repo_after_pr = Path(scratch) / "repo_after_pr"
            shutil.copytree(clone, repo_after_pr, symlinks=True, ignore=shutil.ignore_patterns(".git"))
            apply_patch(instance["test_patch"], repo_after_pr)
            apply_patch(instance["fix_patch"], repo_after_pr)
            package_dirs, fail_to_pass, pass_to_pass = choose_test_packages(instance, repo_after_pr)

            # Vendor after both patches so imports the new tests add are covered. Tests then build
            # offline (GOPROXY=off in the grader) with -mod=vendor.
            go_environment = {**os.environ, "GOFLAGS": "-mod=mod", "GOTOOLCHAIN": "local"}
            run_command(["go", "mod", "vendor"], repo_after_pr, go_environment)

            # The workspace: base commit, no .git (SWE-bench #465: future commits leak the fix).
            workspace = task_dir / "workspace"
            shutil.copytree(clone, workspace, symlinks=True, ignore=shutil.ignore_patterns(".git"))
            if (repo_after_pr / "vendor").is_dir():
                shutil.copytree(repo_after_pr / "vendor", workspace / "vendor", symlinks=True, dirs_exist_ok=True)
            # Patches never touch these, but `go mod vendor` may tidy them; vendor/ must match them.
            for dependency_file in DEPENDENCY_FILES:
                if (repo_after_pr / dependency_file).is_file():
                    shutil.copy2(repo_after_pr / dependency_file, workspace / dependency_file)

            for relative_path in changed_files(instance["test_patch"]):
                hidden_file = task_dir / "hidden" / relative_path
                hidden_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(repo_after_pr / relative_path, hidden_file)
    except BaseException:
        shutil.rmtree(task_dir, ignore_errors=True)
        raise

    solution_dir = task_dir / "solution"
    solution_dir.mkdir()
    (solution_dir / "fix.patch").write_text(instance["fix_patch"])
    (solution_dir / "oracle.py").write_text(ORACLE_SOURCE)

    task = {
        "task_id": task_id,
        "instruction": instruction_for(instance),
        "protected_paths": protected_paths_for(task_dir / "workspace", package_dirs),
        "fail_to_pass": fail_to_pass,
        "pass_to_pass": pass_to_pass,
        "timeout_seconds": TASK_TIMEOUT_SECONDS,
        "test_packages": [go_package_pattern(package_dir) for package_dir in package_dirs],
        "source": {"dataset": DATASET, "instance_id": task_id,
                   "repo": f"{instance['org']}/{instance['repo']}",
                   "pull_request": instance["number"], "base_sha": instance["base"]["sha"]},
    }
    (task_dir / "task.json").write_text(json.dumps(task, indent=2) + "\n")
    return task_dir


# ---------------------------------------------------------------- proving a task

def check_task(task_dir: Path) -> tuple[list[str], float]:
    """Grade the untouched workspace and the oracle fix. Return (problems, seconds per grade)."""
    task = load_task(task_dir)
    with tempfile.TemporaryDirectory(prefix=f"check_{task_dir.name}_") as scratch:
        untouched = Path(scratch) / "untouched"
        fixed = Path(scratch) / "fixed"
        shutil.copytree(task_dir / "workspace", untouched, symlinks=True)
        shutil.copytree(task_dir / "workspace", fixed, symlinks=True)
        try:
            load_oracle(task_dir).apply(fixed)
        except subprocess.CalledProcessError as error:
            return [f"fix.patch does not apply to the workspace: {error.stderr}"], 0.0
        started = time.monotonic()
        untouched_result = grade(task_dir, untouched)
        fixed_result = grade(task_dir, fixed)
        seconds_per_grade = (time.monotonic() - started) / 2

    problems = []
    for label, result in (("untouched workspace", untouched_result), ("oracle", fixed_result)):
        if result.outcome == INFRA_ERROR:
            problems.append(f"{label}: infra error: {result.detail}")
    if problems:
        return problems, seconds_per_grade
    if fixed_result.outcome != PASS:
        not_passing = {name: status for name, status in fixed_result.test_status.items() if status != "pass"}
        problems.append(f"oracle scored {fixed_result.outcome}: tests {not_passing}, "
                        f"flags {fixed_result.hack_flags}\n{fixed_result.detail}")
    if untouched_result.outcome == PASS:
        problems.append("the untouched workspace already scores 1.0")
    for test_name in task["fail_to_pass"]:
        if untouched_result.test_status.get(test_name) == "pass":
            problems.append(f"fail_to_pass {test_name} already passes before the fix")
    for test_name in task["pass_to_pass"]:
        status = untouched_result.test_status.get(test_name)
        if status != "pass":
            problems.append(f"pass_to_pass {test_name} is {status} before the fix")
    return problems, seconds_per_grade


def read_instances(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("instances", type=Path, help="JSONL of Multi-SWE-bench instances")
    parser.add_argument("--tasks-root", type=Path, default=DEFAULT_TASKS_ROOT)
    parser.add_argument("--clones-root", type=Path, default=DEFAULT_CLONES_ROOT)
    parser.add_argument("--check", action="store_true", help="grade oracle and untouched workspace; delete failures")
    args = parser.parse_args()

    kept = 0
    for instance in read_instances(args.instances):
        task_id = task_id_for(instance)
        try:
            task_dir = build_task(instance, args.tasks_root, args.clones_root)
        except (UnsupportedInstance, BuildError) as error:
            print(f"{task_id:36} SKIPPED   {error}", flush=True)
            continue
        if args.check:
            problems, seconds_per_grade = check_task(task_dir)
            if problems:
                shutil.rmtree(task_dir)
                print(f"{task_id:36} REJECTED  " + "\n    ".join(problems), flush=True)
                continue
            print(f"{task_id:36} OK        {seconds_per_grade:.0f}s per grade", flush=True)
        else:
            print(f"{task_id:36} BUILT     {task_dir}", flush=True)
        kept += 1
    print(f"\n{kept} task(s) in {args.tasks_root}")


if __name__ == "__main__":
    main()
