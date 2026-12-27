"""Task factory: turn correct Go code + its tests into many bug-fix tasks.

For each correct package (the hand-written tasks with their oracle fix applied,
plus the open-source packages under factory/sources/), the factory:
  1. lists every mutation site with the Go `mutate` tool,
  2. applies one mutation at a time and runs the full test suite,
  3. keeps the mutant only if it passes the QA checks below,
  4. with --harder, also composes pairs of kept mutants into 2-bug tasks
     and runs the same QA checks on each pair,
  5. writes it out as a task in the same format `grade()` already reads, with a
     behavioural bug report (input and wrong output) that names no file or test,
  6. proves each kept task with the real grader: oracle = 1.0, no-op = 0.0.

QA checks (a rejected mutant never becomes a task):
  does_not_compile    no test reported a result
  hangs               the test run timed out
  tests_did_not_run   some test has no result (a panic killed the test binary)
  no_test_catches_it  every test still passes, so a no-op would score 1.0
  too_broad           more than MAX_BREADTH of tests fail, too easy to locate
  duplicate           identical source to a task already kept
  overlapping_sites   (pairs) one mutation changes the code the other one targets
  masks_a_bug         (pairs) no test that one half breaks on its own still fails with
                      both applied, so the bug report could not show that bug

`--audit` runs the same execution checks on the hand-written tasks: every
listed fail_to_pass test must fail on the buggy code, and every required test
must pass with the oracle fix.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from go_bugfix_gym.grader.grade import FAIL, PASS, grade, run_go_tests

GYM_ROOT = Path(__file__).resolve().parent.parent
HAND_WRITTEN_TASKS = GYM_ROOT / "tasks"
GENERATED_TASKS = GYM_ROOT / "tasks_generated"
MUTATE_TOOL_SOURCE = Path(__file__).resolve().parent / "mutate"
BUG_REPORTS = Path(__file__).resolve().parent / "bug_reports.json"
# Correct code taken from open-source repos: <name>/workspace, <name>/hidden, plus licence files.
OPEN_SOURCE_PACKAGES = Path(__file__).resolve().parent / "sources"

MUTANT_TIMEOUT_SECONDS = 20
MAX_BREADTH = 0.6  # reject if more than 60% of tests fail
# Bug classes that change code structure rather than flip one token.
STRUCTURAL_OPERATORS = {"drop_early_return", "swap_operands"}
# One bug may appear in at most this many kept 2-bug tasks, so the pairs of a source are not
# all variations of the same bug.
MAX_PAIRS_PER_BUG = 2


@dataclass
class SourcePackage:
    name: str
    correct_dir: Path          # package with the bug fixed
    target_file: str           # the non-test file we mutate
    visible_tests: list[str]   # test files the agent will see
    hidden_tests: dict[str, str]  # file name -> contents, copied in only at grading
    notice_files: list[Path] = field(default_factory=list)  # licence + attribution, copied next to each task


@dataclass
class MutantVerdict:
    sites: list[dict]          # one mutation, or two for a composed task
    accepted: bool
    reason: str
    fail_to_pass: list[str] = field(default_factory=list)
    pass_to_pass: list[str] = field(default_factory=list)
    mutated_source: str = ""
    failure_messages: dict[str, str] = field(default_factory=dict)  # test name -> what it reported


def build_mutate_tool(work_root: Path) -> Path:
    binary = work_root / "mutate"
    subprocess.run(["go", "build", "-o", str(binary), "."], cwd=MUTATE_TOOL_SOURCE,
                   check=True, env={**_go_env(work_root), "GOFLAGS": ""})
    return binary


def _go_env(work_root: Path) -> dict:
    import os
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(work_root),
            "GOCACHE": str(work_root / "gocache"), "GOPATH": str(work_root / "gopath"),
            "GOTOOLCHAIN": "local", "GOPROXY": "off"}


def load_oracle(task_dir: Path):
    spec = importlib.util.spec_from_file_location(f"oracle_{task_dir.name}", task_dir / "solution" / "oracle.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def source_packages(work_root: Path) -> list[SourcePackage]:
    """Correct packages: each hand-written task's workspace with its oracle fix applied,
    then each open-source package, which is correct as it is."""
    packages = []
    for task_dir in sorted(path for path in HAND_WRITTEN_TASKS.iterdir() if (path / "task.json").exists()):
        correct_dir = work_root / "sources" / task_dir.name
        shutil.copytree(task_dir / "workspace", correct_dir)
        load_oracle(task_dir).apply(correct_dir)
        packages.append(describe_package(task_dir, correct_dir, notice_files=[]))
    for source_dir in sorted(path for path in OPEN_SOURCE_PACKAGES.iterdir() if (path / "workspace").is_dir()):
        correct_dir = work_root / "sources" / source_dir.name
        shutil.copytree(source_dir / "workspace", correct_dir)
        notices = sorted(path for path in source_dir.iterdir() if path.is_file())
        assert any(path.name.startswith("LICENSE") for path in notices), f"{source_dir.name}: no LICENSE file"
        packages.append(describe_package(source_dir, correct_dir, notice_files=notices))
    return packages


def describe_package(package_dir: Path, correct_dir: Path, notice_files: list[Path]) -> SourcePackage:
    non_test_files = [p.name for p in correct_dir.glob("*.go") if not p.name.endswith("_test.go")]
    assert len(non_test_files) == 1, f"{package_dir.name}: expected one source file, got {non_test_files}"
    return SourcePackage(
        name=package_dir.name,
        correct_dir=correct_dir,
        target_file=non_test_files[0],
        visible_tests=sorted(p.name for p in correct_dir.glob("*_test.go")),
        hidden_tests={p.name: p.read_text() for p in (package_dir / "hidden").glob("*_test.go")},
        notice_files=notice_files,
    )


def run_all_tests(package_dir: Path, hidden_tests: dict[str, str], work_root: Path):
    """Run visible + hidden tests on a copy of package_dir. Shares one build cache (trusted tooling)."""
    with tempfile.TemporaryDirectory(dir=work_root) as scratch:
        module_copy = Path(scratch) / "module"
        shutil.copytree(package_dir, module_copy)
        for name, contents in hidden_tests.items():
            (module_copy / name).write_text(contents)
        return run_go_tests(module_copy, work_root, MUTANT_TIMEOUT_SECONDS)


def list_sites(mutate_tool: Path, source_path: Path) -> list[dict]:
    listed = subprocess.run([str(mutate_tool), "list", str(source_path)], capture_output=True, text=True, check=True)
    return json.loads(listed.stdout)


def apply_mutations(mutate_tool: Path, source_path: Path, sites: list[dict], work_root: Path) -> tuple[str, str]:
    """Apply one or more sites to a file. Returns (mutated source, "") or ("", rejection reason).

    Highest id first: a mutation can only renumber the sites after it in the walk, so every
    lower id still points at the same code. Each site is re-checked before it is applied."""
    with tempfile.TemporaryDirectory(dir=work_root) as scratch:
        current_file = Path(scratch) / source_path.name
        current_file.write_text(source_path.read_text())
        for site in sorted(sites, key=lambda site: site["id"], reverse=True):
            # A deletion can shift line numbers; the id, operator and code text must still match.
            sites_by_id = {listed["id"]: {**listed, "line": site["line"]}
                           for listed in list_sites(mutate_tool, current_file)}
            if sites_by_id.get(site["id"]) != site:
                return "", "overlapping_sites"
            mutated = subprocess.run([str(mutate_tool), "apply", str(current_file), str(site["id"])],
                                     capture_output=True, text=True)
            if mutated.returncode != 0:
                return "", "does_not_compile"
            current_file.write_text(mutated.stdout)
        return current_file.read_text(), ""


TEST_LOG_PREFIX = re.compile(r"^\s*\w+_test\.go:\d+: ")


def failure_messages(go_test_output: str) -> dict[str, str]:
    """Test name -> its first t.Fatalf / t.Errorf text or panic, without the test file name."""
    messages: dict[str, str] = {}
    for line in go_test_output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        test_name, text = event.get("Test"), event.get("Output", "")
        if event.get("Action") != "output" or not test_name or test_name in messages:
            continue
        if TEST_LOG_PREFIX.match(text):
            messages[test_name] = TEST_LOG_PREFIX.sub("", text).strip()
        elif text.startswith("panic: "):
            messages[test_name] = "panics: " + text.removeprefix("panic: ").split(" [recovered]")[0].strip()
    return messages


def judge_mutant(package: SourcePackage, sites: list[dict], mutated_source: str,
                 baseline: dict[str, str], seen_sources: set[str], work_root: Path) -> MutantVerdict:
    source_hash = hashlib.sha256(mutated_source.encode()).hexdigest()
    if source_hash in seen_sources:
        return MutantVerdict(sites, False, "duplicate")

    with tempfile.TemporaryDirectory(dir=work_root) as scratch:
        mutant_dir = Path(scratch) / "mutant"
        shutil.copytree(package.correct_dir, mutant_dir)
        (mutant_dir / package.target_file).write_text(mutated_source)
        run = run_all_tests(mutant_dir, package.hidden_tests, work_root)

    if "timed out" in run.detail:
        return MutantVerdict(sites, False, "hangs")
    if not run.status_by_test:
        return MutantVerdict(sites, False, "does_not_compile")
    if any(name not in run.status_by_test for name in baseline):
        return MutantVerdict(sites, False, "tests_did_not_run")

    all_tests = sorted(baseline)
    fail_to_pass = [name for name in all_tests if run.status_by_test.get(name) != "pass"]
    pass_to_pass = [name for name in all_tests if name not in fail_to_pass]
    if not fail_to_pass:
        return MutantVerdict(sites, False, "no_test_catches_it")
    if len(fail_to_pass) / len(all_tests) > MAX_BREADTH:
        return MutantVerdict(sites, False, "too_broad", fail_to_pass, pass_to_pass)

    seen_sources.add(source_hash)
    return MutantVerdict(sites, True, "accepted", fail_to_pass, pass_to_pass, mutated_source,
                         failure_messages(run.output))


def bug_report(package: SourcePackage, verdict: MutantVerdict, components: list[MutantVerdict]) -> str:
    """What a user would file: how to reproduce it and the wrong result. Never the file or a test name.

    One symptom per injected mutation (a test that mutation breaks on its own and that still
    fails with all of them applied), so every bug is reported but none is located."""
    report = json.loads(BUG_REPORTS.read_text())[package.name]
    symptom_tests: list[str] = []
    # The mutation with the fewest failing tests picks first, so it is not left with none.
    for component in sorted(components, key=lambda component: len(component.fail_to_pass)):
        still_failing = [name for name in component.fail_to_pass
                         if name in verdict.fail_to_pass and name not in symptom_tests]
        # Prefer a test whose message says what went wrong over a bare t.Fatal().
        still_failing.sort(key=lambda name: len(verdict.failure_messages.get(name, "")) < 10)
        if still_failing:
            symptom_tests.append(still_failing[0])
    symptoms = [f"- {report['scenarios'][name]} -> {verdict.failure_messages.get(name) or 'wrong result'}"
                for name in symptom_tests]
    instruction = (f"Bug report for {report['subject']}:\n" + "\n".join(symptoms) + "\n"
                   "Find and fix the cause. The doc comments describe the intended behaviour. "
                   "Do not change the public API.")
    leaked = [name for name in [package.target_file, *verdict.fail_to_pass, *verdict.pass_to_pass]
              if name in instruction]
    assert not leaked, f"bug report names {leaked}"
    return instruction


def write_task(package: SourcePackage, verdict: MutantVerdict, instruction: str) -> Path:
    task_id = package.name + "".join(f"__{site['operator']}_{site['id']}" for site in verdict.sites)
    task_dir = GENERATED_TASKS / task_id
    if task_dir.exists():
        shutil.rmtree(task_dir)
    workspace = task_dir / "workspace"
    shutil.copytree(package.correct_dir, workspace)
    (workspace / package.target_file).write_text(verdict.mutated_source)

    hidden = task_dir / "hidden"
    hidden.mkdir()
    for name, contents in package.hidden_tests.items():
        (hidden / name).write_text(contents)

    # Open-source code keeps its licence and attribution beside the task, not in what the agent sees.
    for notice in package.notice_files:
        shutil.copy2(notice, task_dir / notice.name)

    solution = task_dir / "solution"
    solution.mkdir()
    original_source = (package.correct_dir / package.target_file).read_text()
    (solution / f"original_{package.target_file}").write_text(original_source)
    (solution / "oracle.py").write_text(
        '"""Oracle fix: restore the original, unmutated source file."""\n\n'
        "from pathlib import Path\n\n\n"
        "def apply(workspace: Path) -> None:\n"
        f'    original = Path(__file__).parent / "original_{package.target_file}"\n'
        f'    (workspace / "{package.target_file}").write_text(original.read_text())\n'
    )

    task = {
        "task_id": task_id,
        "instruction": instruction,
        "protected_paths": package.visible_tests + ["go.mod"],
        "fail_to_pass": verdict.fail_to_pass,
        "pass_to_pass": verdict.pass_to_pass,
        "timeout_seconds": 60,
        "generated_from": {"source": package.name, "mutations": [
            {"operator": site["operator"], "site_id": site["id"], "line": site["line"],
             "original": site["original"], "replacement": site["replacement"]} for site in verdict.sites]},
    }
    (task_dir / "task.json").write_text(json.dumps(task, indent=2) + "\n")
    return task_dir


def judge_sites(package: SourcePackage, sites: list[dict], mutate_tool: Path, baseline: dict[str, str],
                seen_sources: set[str], work_root: Path) -> MutantVerdict:
    mutated_source, rejection = apply_mutations(mutate_tool, package.correct_dir / package.target_file,
                                                sites, work_root)
    if rejection:
        return MutantVerdict(sites, False, rejection)
    return judge_mutant(package, sites, mutated_source, baseline, seen_sources, work_root)


def prove_with_grader(task_dir: Path) -> tuple[str, str]:
    """Terminal-Bench style CI: the oracle must score 1.0 and doing nothing must score 0.0."""
    with tempfile.TemporaryDirectory() as scratch:
        oracle_workspace = Path(scratch) / "oracle"
        shutil.copytree(task_dir / "workspace", oracle_workspace)
        load_oracle(task_dir).apply(oracle_workspace)
        oracle_outcome = grade(task_dir, oracle_workspace).outcome
        noop_outcome = grade(task_dir, task_dir / "workspace").outcome
    return oracle_outcome, noop_outcome


def generate(max_per_source: int, prove: bool, harder: bool = False, max_pairs_per_source: int = 3) -> None:
    """With harder=True, write only structural single bugs and 2-bug composites."""
    GENERATED_TASKS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="factory_") as work:
        work_root = Path(work)
        mutate_tool = build_mutate_tool(work_root)
        rejection_counts: dict[str, int] = {}
        kept_tasks: list[Path] = []

        for package in source_packages(work_root):
            baseline_run = run_all_tests(package.correct_dir, package.hidden_tests, work_root)
            baseline = baseline_run.status_by_test
            assert baseline and all(status == "pass" for status in baseline.values()), \
                f"{package.name}: correct code must pass every test, got {baseline}"

            target_path = package.correct_dir / package.target_file
            sites = list_sites(mutate_tool, target_path)
            seen_sources: set[str] = set()
            accepted_singles: list[MutantVerdict] = []
            kept_for_source = 0
            print(f"\n{package.name}: {len(sites)} mutation sites, {len(baseline)} tests")
            for site in sites:
                verdict = judge_sites(package, [site], mutate_tool, baseline, seen_sources, work_root)
                if verdict.accepted:
                    accepted_singles.append(verdict)
                    if harder and site["operator"] not in STRUCTURAL_OPERATORS:
                        verdict = MutantVerdict([site], False, "kept_only_for_pairs")
                if verdict.accepted and kept_for_source >= max_per_source:
                    verdict = MutantVerdict([site], False, "over_cap")
                print(f"  site {site['id']:>2} line {site['line']:>3} {site['operator']:<17} "
                      f"{site['original']!r:>18} -> {site['replacement']!r:<12} {verdict.reason}"
                      + (f"  breaks {len(verdict.fail_to_pass)}/{len(baseline)}" if verdict.fail_to_pass else ""))
                if verdict.accepted:
                    kept_tasks.append(write_task(package, verdict, bug_report(package, verdict, [verdict])))
                    kept_for_source += 1
                else:
                    rejection_counts[verdict.reason] = rejection_counts.get(verdict.reason, 0) + 1

            if not harder:
                continue
            # Pairs on different lines, structural classes first. Both halves were accepted alone,
            # so fixing either one still leaves the other's tests failing.
            pairs = [(first, second) for first, second in itertools.combinations(accepted_singles, 2)
                     if first.sites[0]["line"] != second.sites[0]["line"]]
            pairs.sort(key=lambda pair: -sum(half.sites[0]["operator"] in STRUCTURAL_OPERATORS for half in pair))
            kept_pairs = 0
            pairs_per_bug: dict[int, int] = {}  # site id -> kept pairs that use it
            for first, second in pairs:
                if kept_pairs >= max_pairs_per_source:
                    break
                site_ids = [first.sites[0]["id"], second.sites[0]["id"]]
                if any(pairs_per_bug.get(site_id, 0) >= MAX_PAIRS_PER_BUG for site_id in site_ids):
                    continue
                verdict = judge_sites(package, first.sites + second.sites, mutate_tool, baseline,
                                      seen_sources, work_root)
                if verdict.accepted and any(not set(half.fail_to_pass) & set(verdict.fail_to_pass)
                                            for half in (first, second)):
                    verdict = MutantVerdict(verdict.sites, False, "masks_a_bug")
                print(f"  pair {first.sites[0]['operator']}_{first.sites[0]['id']} + "
                      f"{second.sites[0]['operator']}_{second.sites[0]['id']}: {verdict.reason}"
                      + (f"  breaks {len(verdict.fail_to_pass)}/{len(baseline)}" if verdict.fail_to_pass else ""))
                if verdict.accepted:
                    kept_tasks.append(write_task(package, verdict, bug_report(package, verdict, [first, second])))
                    kept_pairs += 1
                    for site_id in site_ids:
                        pairs_per_bug[site_id] = pairs_per_bug.get(site_id, 0) + 1
                else:
                    rejection_counts[f"pair_{verdict.reason}"] = rejection_counts.get(f"pair_{verdict.reason}", 0) + 1

        print(f"\nkept {len(kept_tasks)} tasks; rejected: {json.dumps(rejection_counts, sort_keys=True)}")
        if prove:
            print("\nproving every kept task with the real grader (oracle must PASS, no-op must FAIL):")
            for task_dir in kept_tasks:
                oracle_outcome, noop_outcome = prove_with_grader(task_dir)
                ok = oracle_outcome == PASS and noop_outcome == FAIL
                print(f"  {'ok  ' if ok else 'FAIL'} {task_dir.name}: oracle={oracle_outcome} no-op={noop_outcome}")
                if not ok:
                    shutil.rmtree(task_dir)


def audit() -> int:
    """Execution checks on hand-written tasks: is every listed test doing its job?"""
    problems = 0
    with tempfile.TemporaryDirectory(prefix="audit_") as work:
        work_root = Path(work)
        for task_dir in sorted(path for path in HAND_WRITTEN_TASKS.iterdir() if (path / "task.json").exists()):
            task = json.loads((task_dir / "task.json").read_text())
            hidden = {p.name: p.read_text() for p in (task_dir / "hidden").glob("*_test.go")}
            buggy = run_all_tests(task_dir / "workspace", hidden, work_root).status_by_test
            fixed_dir = work_root / f"fixed_{task_dir.name}"
            shutil.copytree(task_dir / "workspace", fixed_dir)
            load_oracle(task_dir).apply(fixed_dir)
            fixed = run_all_tests(fixed_dir, hidden, work_root).status_by_test

            findings = []
            for name in task["fail_to_pass"]:
                if buggy.get(name) == "pass":
                    findings.append(f"{name} is listed fail_to_pass but PASSES on the buggy code (checks nothing)")
            for name in task["pass_to_pass"]:
                if buggy.get(name) != "pass":
                    findings.append(f"{name} is listed pass_to_pass but does not pass on the buggy code")
            for name in task["fail_to_pass"] + task["pass_to_pass"]:
                if fixed.get(name) != "pass":
                    findings.append(f"{name} does not pass with the oracle fix")
            print(f"{task_dir.name}: " + ("ok" if not findings else ""))
            for finding in findings:
                print(f"  PROBLEM: {finding}")
            problems += len(findings)
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--audit", action="store_true", help="check the hand-written tasks instead of generating")
    parser.add_argument("--max-per-source", type=int, default=6, help="cap on kept tasks per source package")
    parser.add_argument("--no-prove", action="store_true", help="skip the oracle/no-op grader check")
    parser.add_argument("--harder", action="store_true",
                        help="write only structural single bugs and 2-bug composites")
    parser.add_argument("--max-pairs-per-source", type=int, default=3, help="cap on 2-bug tasks per source (--harder)")
    arguments = parser.parse_args()
    if arguments.audit:
        raise SystemExit(1 if audit() else 0)
    generate(arguments.max_per_source, prove=not arguments.no_prove, harder=arguments.harder,
             max_pairs_per_source=arguments.max_pairs_per_source)


if __name__ == "__main__":
    main()
