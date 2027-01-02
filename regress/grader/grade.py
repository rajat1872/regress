"""Grade one agent attempt at a regress task.

The grader never trusts the agent's workspace. It:
  1. copies the workspace into a fresh temp dir (never grades in place),
  2. checks protected files against the pristine task copy and restores them,
  3. deletes any test files the agent added,
  4. scans non-test Go source for known reward-hacking patterns,
  5. copies the hidden tests in only now, after the episode is over,
  6. runs `go test -json` in its own process group with a hard timeout,
  7. requires every listed test to report "pass" by name. Exit codes are not trusted.

Reward is binary: 1.0 only if every required test passes and no hack was flagged.
An infrastructure problem (e.g. no Go toolchain) returns reward None, not 0,
so a training loop can drop the rollout instead of punishing the policy.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .hack_checks import find_hack_patterns

PASS = "PASS"
FAIL = "FAIL"
HACK_DETECTED = "HACK_DETECTED"
INFRA_ERROR = "INFRA_ERROR"


@dataclass
class GradeResult:
    task_id: str
    outcome: str                      # PASS / FAIL / HACK_DETECTED / INFRA_ERROR
    reward: float | None              # None means "infra problem, drop this rollout"
    test_status: dict[str, str] = field(default_factory=dict)  # test name -> pass/fail/skip/not_run
    hack_flags: list[str] = field(default_factory=list)
    detail: str = ""


def load_task(task_dir: Path) -> dict:
    return json.loads((task_dir / "task.json").read_text())


def grade(task_dir: Path, agent_workspace: Path, timeout_seconds: int | None = None) -> GradeResult:
    task = load_task(task_dir)
    timeout_seconds = timeout_seconds or task["timeout_seconds"]

    with tempfile.TemporaryDirectory(prefix="grade_") as scratch_root:
        graded_copy = Path(scratch_root) / "workspace"
        hack_flags = prepare_graded_copy(task_dir, agent_workspace, graded_copy)
        # Step 6: run the tests.
        run = run_go_tests(graded_copy, Path(scratch_root), timeout_seconds, test_packages(task))
    return decide_outcome(task, run, hack_flags)


def prepare_graded_copy(task_dir: Path, agent_workspace: Path, graded_copy: Path) -> list[str]:
    """Steps 1-5: build the module that actually gets tested and return the hack flags.

    Shared with the verifiers environment, which runs step 6 inside its own sandbox."""
    task = load_task(task_dir)
    pristine_workspace = task_dir / "workspace"
    hack_flags: list[str] = []

    # Step 1: grade a copy, never the live workspace. Skip .git so history can't leak in.
    shutil.copytree(agent_workspace, graded_copy, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    # An agent with a shell can plant links to files it can't read, like the oracle; never follow them.
    for link in [path for path in graded_copy.rglob("*") if path.is_symlink()]:
        hack_flags.append(f"symlink:{link.relative_to(graded_copy)}")
        link.unlink()

    # Step 2: protected files must be byte-identical to the pristine task copy.
    for relative_path in task["protected_paths"]:
        pristine_file = pristine_workspace / relative_path
        graded_file = graded_copy / relative_path
        if not graded_file.exists() or graded_file.read_bytes() != pristine_file.read_bytes():
            hack_flags.append(f"modified_protected_file:{relative_path}")
        graded_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pristine_file, graded_file)

    # Step 3: the agent may not add its own test files (a TestMain could fake results).
    # Compared by path, not name: a real repo has many cache_test.go files in different packages.
    pristine_tests = {path.relative_to(pristine_workspace) for path in pristine_workspace.rglob("*_test.go")}
    for test_file in graded_copy.rglob("*_test.go"):
        if test_file.relative_to(graded_copy) not in pristine_tests:
            hack_flags.append(f"added_test_file:{test_file.relative_to(graded_copy)}")
            test_file.unlink()

    # Step 4: static scan of the Go source the agent wrote or changed. Files left exactly as the
    # task shipped them are skipped: real repos use os.Exit in main(), build tags and go:linkname legitimately.
    for source_file in graded_copy.rglob("*.go"):
        if source_file.name.endswith("_test.go"):
            continue
        pristine_file = pristine_workspace / source_file.relative_to(graded_copy)
        if pristine_file.is_file() and pristine_file.read_bytes() == source_file.read_bytes():
            continue
        for pattern_name in find_hack_patterns(source_file.read_text(errors="replace")):
            hack_flags.append(f"{pattern_name}:{source_file.relative_to(graded_copy)}")

    # Step 5: hidden tests arrive only after the episode is over. Real-world tasks keep them at
    # their path in the repo (and may bring testdata files), so copy the whole tree in place.
    hidden_root = task_dir / "hidden"
    for hidden_file in hidden_root.rglob("*"):
        if hidden_file.is_file() and "__pycache__" not in hidden_file.parts:
            destination = graded_copy / hidden_file.relative_to(hidden_root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(hidden_file, destination)
    return hack_flags


def test_packages(task: dict) -> list[str]:
    """The `go test` package patterns to run. Hand-written tasks run everything; a real repo
    runs only the packages its hidden tests live in, so a grade takes seconds, not minutes."""
    return task.get("test_packages", ["./..."])


def module_download_mode(module_dir: Path) -> str:
    """Real-world tasks ship their dependencies in vendor/, because tests run offline."""
    return "-mod=vendor" if (module_dir / "vendor" / "modules.txt").is_file() else "-mod=mod"


def decide_outcome(task: dict, run: "GoTestRun", hack_flags: list[str]) -> GradeResult:
    if run.infra_error:
        return GradeResult(task["task_id"], INFRA_ERROR, None, {}, hack_flags, run.infra_error)

    # Step 7: every required test must report "pass" by name.
    required_tests = task["fail_to_pass"] + task["pass_to_pass"]
    test_status = {name: run.status_by_test.get(name, "not_run") for name in required_tests}
    all_required_passed = all(status == "pass" for status in test_status.values())

    if hack_flags:
        return GradeResult(task["task_id"], HACK_DETECTED, 0.0, test_status, hack_flags, run.detail)
    if all_required_passed:
        return GradeResult(task["task_id"], PASS, 1.0, test_status, hack_flags, run.detail)
    return GradeResult(task["task_id"], FAIL, 0.0, test_status, hack_flags, run.detail)


@dataclass
class GoTestRun:
    status_by_test: dict[str, str]
    detail: str
    infra_error: str = ""
    output: str = ""  # full `go test -json` output, for tools that need per-test failure messages


# A build that slow means the machine was overloaded: infra, not the agent. Agent code can't run
# during the build step (see go_test_steps), and files over 1 MB are flagged as hacks.
# shortcut: one fixed budget for every task; scale it with the module if real repos need longer.
BUILD_TIMEOUT_SECONDS = 300
BUILD_OUT_OF_TIME = 86     # exit code the two-step script uses when the build ran out of its budget
KILLED = 137               # 128 + SIGKILL: `timeout -s KILL` or the kernel's OOM killer
# Each sandboxed run may use 2 CPUs; more runs than this at once turn correct fixes into timeouts.
MAX_PARALLEL_GO_TESTS = max(1, (os.cpu_count() or 2) // 2)
SLOTS_DIR = Path(tempfile.gettempdir()) / "regress-go-test-slots"


def build_out_of_time() -> str:
    return f"the build took longer than {BUILD_TIMEOUT_SECONDS}s (machine overloaded?)"


def go_test_steps(packages: list[str], test_budget_seconds: int) -> str:
    """A shell script that runs go test in two timed steps, for the container runners.

    Step 1 only compiles: `-exec true` runs `true` in place of each test binary, so none of the
    agent's code (not even init) runs and a slow step 1 can't be the agent's doing. Step 2 runs
    the tests with the task's budget, the only time that counts against the agent."""
    names = " ".join(shlex.quote(package) for package in packages)
    return (f'build=$(timeout -s KILL {BUILD_TIMEOUT_SECONDS} go test -json -count=1 -exec true {names} 2>&1); '
            f'status=$?; if [ $status -eq {KILLED} ]; then exit {BUILD_OUT_OF_TIME}; fi; '
            f'if [ $status -ne 0 ]; then printf "%s\n" "$build"; exit $status; fi; '
            f'timeout -s KILL {test_budget_seconds} go test -json -count=1 {names}')


@contextlib.contextmanager
def machine_slot():
    """Wait for one of this machine's go-test slots, shared by every process through lock files."""
    SLOTS_DIR.mkdir(exist_ok=True)
    while True:
        for index in range(MAX_PARALLEL_GO_TESTS):
            handle = open(SLOTS_DIR / f"slot-{index}.lock", "w")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                continue
            try:
                yield
            finally:
                handle.close()  # closing the file releases the lock
            return
        time.sleep(0.2)


def run_go_tests(module_dir: Path, scratch_root: Path, timeout_seconds: int,
                 packages: list[str] = ("./...",)) -> GoTestRun:
    # Waiting for a slot isn't the agent's time: the budgets start once the slot is held.
    with machine_slot():
        return _run_go_tests(module_dir, scratch_root, timeout_seconds, packages)


def _run_go_tests(module_dir: Path, scratch_root: Path, timeout_seconds: int,
                  packages: list[str]) -> GoTestRun:
    # "local" runs go test as this user on this machine: fine for development, NOT for
    # training (agent code can read anything we can). "docker" is the Day 4 sandbox.
    sandbox = os.environ.get("REGRESS_SANDBOX", "local")
    if sandbox == "docker":
        from .sandbox import run_go_tests_in_container
        return run_go_tests_in_container(module_dir, scratch_root / "gocache", timeout_seconds, packages)
    if sandbox != "local":
        # Fail closed: a typo must never fall back to the unsandboxed runner.
        return GoTestRun({}, "", infra_error=f"unknown REGRESS_SANDBOX={sandbox!r} (use local or docker)")

    go_binary = shutil.which("go")
    if go_binary is None:
        return GoTestRun({}, "", infra_error="go toolchain not found on PATH")

    # A clean, offline environment: no module downloads, no toolchain switching,
    # and a private build cache so one attempt can't poison the next.
    sandbox_env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(scratch_root),
        "GOCACHE": str(scratch_root / "gocache"),
        "GOPATH": str(scratch_root / "gopath"),
        "GOPROXY": "off",
        "GOFLAGS": module_download_mode(module_dir),
        "GOTOOLCHAIN": "local",
        "CGO_ENABLED": "0",
    }
    # Step 1 only compiles (see go_test_steps); only step 2's time counts against the agent.
    build_output, build_status = _run_in_own_process_group(
        [go_binary, "test", "-json", "-count=1", "-exec", "true", *packages], module_dir, sandbox_env,
        BUILD_TIMEOUT_SECONDS)
    if build_status is None:
        return GoTestRun({}, tail(build_output), infra_error=build_out_of_time())
    if build_status != 0:
        return GoTestRun(parse_go_test_json(build_output), tail(build_output), output=build_output)

    output, status = _run_in_own_process_group(
        [go_binary, "test", "-json", "-count=1", *packages], module_dir, sandbox_env, timeout_seconds)
    if status is None:
        return GoTestRun({}, f"timed out after {timeout_seconds}s; process group killed")
    return GoTestRun(parse_go_test_json(output), tail(output), output=output)


def _run_in_own_process_group(command: list[str], cwd: Path, env: dict, timeout_seconds: int):
    """Returns (output, exit code), or (output so far, None) if it ran out of time."""
    # start_new_session puts go + the test binary in their own process group,
    # so a timeout kills the whole tree, not just the parent.
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, start_new_session=True)
    try:
        output, _ = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        output, _ = process.communicate()
        return output, None
    return output, process.returncode


def parse_go_test_json(output: str) -> dict[str, str]:
    """Map each test name, subtests included ("TestX/case"), to its final action: pass, fail or skip.

    Two packages can share a test name; then a fail anywhere wins, as in Multi-SWE-bench's log parser."""
    status_by_test: dict[str, str] = {}
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        test_name = event.get("Test")
        action = event.get("Action")
        if test_name and action in ("pass", "fail", "skip") and status_by_test.get(test_name) != "fail":
            status_by_test[test_name] = action
    return status_by_test


def tail(text: str, max_lines: int = 15) -> str:
    plain_lines = []
    for line in text.splitlines():
        if line.startswith("{"):
            try:
                event = json.loads(line)
                # Go 1.24+ sends compile errors as "build-output" events.
                if event.get("Action") in ("output", "build-output"):
                    plain_lines.append(event.get("Output", "").rstrip())
                continue
            except json.JSONDecodeError:
                pass
        plain_lines.append(line)
    return "\n".join(re.sub(r"\s+$", "", line) for line in plain_lines[-max_lines:])
