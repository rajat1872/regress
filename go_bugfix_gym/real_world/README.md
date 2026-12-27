# Real-world Go split: Multi-SWE-bench

The hand-written and generated tasks are small Go modules with planted bugs. This split adds
real bugs: merged pull requests from real Go repositories, taken from
[Multi-SWE-bench](https://huggingface.co/datasets/ByteDance-Seed/Multi-SWE-bench) (ByteDance Seed,
[paper](https://arxiv.org/abs/2504.02605), [harness](https://github.com/multi-swe-bench/multi-swe-bench)).
Each instance is converted into our task format and graded by the same grader, harness and
baselines runner as every other task.

No instance is committed to this repo. The data is downloaded on your machine, and the tasks
built from it are git-ignored (see [License](#license)).

## What Multi-SWE-bench's Go split is

Checked on 2026-12-28 against the dataset card, the paper and the harness source.

**428 Go instances from 3 repositories** (paper, Table 1; the three rows add up to 428, the Go
total of Table 2's difficulty counts, 141 + 153 + 134):

| repo | license | instances | files | LoC | dataset file |
|---|---|---|---|---|---|
| [cli/cli](https://github.com/cli/cli) | MIT | 397 | 737 | 165.1k | `go/cli__cli_dataset.jsonl` (168 MB) |
| [grpc/grpc-go](https://github.com/grpc/grpc-go) | Apache-2.0 | 16 | 981 | 260.8k | `go/grpc__grpc-go_dataset.jsonl` (864 kB) |
| [zeromicro/go-zero](https://github.com/zeromicro/go-zero) | MIT | 15 | 960 | 117.6k | `go/zeromicro__go-zero_dataset.jsonl` (3.44 MB) |

File sizes are from the dataset's [`go/` folder](https://huggingface.co/datasets/ByteDance-Seed/Multi-SWE-bench/tree/main/go).
The harness's [`scripts/images_verified.txt`](https://github.com/multi-swe-bench/multi-swe-bench/blob/main/scripts/images_verified.txt)
agrees: one `pr-<number>` image per instance (397, 16, 15) plus one `base` image per repo.

### Fields of one instance

From the dataset card and the harness's [`pull_request.py`](https://github.com/multi-swe-bench/multi-swe-bench/blob/main/multi_swe_bench/harness/pull_request.py)
and [`dataset.py`](https://github.com/multi-swe-bench/multi-swe-bench/blob/main/multi_swe_bench/harness/dataset.py):

| field | type | what it is |
|---|---|---|
| `org`, `repo`, `number` | str, str, int | the GitHub repository and the pull request |
| `instance_id` | str | `org__repo-number`, e.g. `facebook__zstd-3942` in the card's preview |
| `state`, `title`, `body` | str | pull request metadata (the body often describes the fix) |
| `base` | `{label, ref, sha}` | the target branch; `sha` is the **base commit** |
| `resolved_issues` | list of `{number, title, body}` | the linked issues: the task statement |
| `fix_patch` | str | the PR's code change (the gold patch) |
| `test_patch` | str | the PR's test change |
| `f2p_tests`, `s2p_tests`, `n2p_tests`, `p2p_tests` | dict: test name -> `{run, test, fix}` | each test's status (`PASS` / `FAIL` / `SKIP` / `NONE`) with no patch, with `test_patch`, and with both patches |
| `fixed_tests` | dict, same shape | every test that is not `PASS` with `test_patch` and is `PASS` with both |
| `run_result`, `test_patch_result`, `fix_patch_result` | dict | counts and name sets for the three runs |
| `hints` | str | added 2025-09-18: identifiers the new tests expect ("Consider using the following identifiers for the new entities...") |

The test categories come from [`report.py`](https://github.com/multi-swe-bench/multi-swe-bench/blob/main/multi_swe_bench/harness/report.py):
by status with `test_patch` and then with both patches, `p2p` is PASS -> PASS, `f2p` FAIL -> PASS,
`s2p` SKIP -> PASS and `n2p` NONE -> PASS (the test didn't run, usually because the package didn't
compile before the fix). An instance counts as resolved only if every p2p, f2p, s2p and n2p test
is in the matching set again ([`gen_report.py`](https://github.com/multi-swe-bench/multi-swe-bench/blob/main/multi_swe_bench/harness/gen_report.py)).

### How they run the tests

All three Go repos use the same harness code ([`repos/golang/cli/cli.py`](https://github.com/multi-swe-bench/multi-swe-bench/blob/main/multi_swe_bench/harness/repos/golang/cli/cli.py)):

- **Docker images**: `mswebench/<org>_m_<repo>:pr-<number>` (lower case), built `FROM` a per-repo
  `mswebench/<org>_m_<repo>:base` image, which is `golang:latest` plus a clone of the repo.
  Example: `mswebench/cli_m_cli:pr-10009`. Prebuilt images are listed in `scripts/images_verified.txt`.
- **Test command**, for every stage: `go test -v -count=1 ./...` in the repo root, after
  `git apply /home/test.patch` (and `/home/fix.patch` for the fix stage).
- **Test names** are parsed from the `go test -v` log with `--- PASS: (\S+)` / `--- FAIL: (\S+)` /
  `--- SKIP: (\S+)`, so names carry no package, and subtests keep their full name (`TestX/some_case`).
  grpc-go's parser strips the last `/segment`; cli/cli and go-zero keep it.

## How an instance becomes a task

[`convert.py`](convert.py), one instance -> one task folder in the layout `grade()` already reads:

| task file | from |
|---|---|
| `workspace/` | the repo at `base.sha`, with **no `.git`** ([SWE-bench #465](https://github.com/SWE-bench/SWE-bench/issues/465): future commits leak the fix), plus `vendor/` |
| `hidden/` | every file `test_patch` touches, as it is after the patch, at its repo path |
| `solution/fix.patch`, `solution/oracle.py` | `fix_patch`, and an oracle that `git apply`s it |
| `task.json` `instruction` | the linked issues' title and body, plus `hints`. Never the PR body: it often describes the fix |
| `fail_to_pass` | f2p ∪ s2p ∪ n2p: every test that must end up passing and doesn't pass now |
| `pass_to_pass` | p2p tests defined in the packages we run |
| `test_packages` | the package dirs of the `_test.go` files in `test_patch`, plus any package defining a fail-to-pass test |
| `protected_paths` | `go.mod`, `go.sum`, `vendor/modules.txt`, and every `_test.go` / `testdata/` file in those packages |
| `timeout_seconds` | 600 |

Three choices differ from Multi-SWE-bench, each for a reason:

1. **Only the touched packages run, not `./...`.** cli/cli's average instance has 1,997 p2p tests
   across the repo; running them all per grade takes minutes. The regression check gets narrower:
   p2p tests in other packages aren't required.
2. **Dependencies are vendored at build time.** The grader runs with `GOPROXY=off` and, in Docker,
   `--network none`. `go mod vendor` runs once, after both patches are applied, so imports the new
   tests add are covered; the grader switches to `-mod=vendor` when `vendor/modules.txt` exists.
3. **Our Go toolchain, not `golang:latest` at their build time.** The grader sets
   `GOTOOLCHAIN=local`: your Go locally, Go 1.26 in the Docker sandbox. Newer `go vet` checks inside `go test` can fail old code;
   `--check` catches that.

Instances that can't work offline from the base commit are skipped, with the reason: a patch
touches `go.mod`, `go.sum` or `vendor/`; `test_patch` deletes a file or changes no `_test.go`
file; `fix_patch` changes a test file (the agent may not); no linked issue; a fail-to-pass test
isn't defined anywhere; a test package sits in a nested Go module (grpc-go has several).

### What changed in the grader and harness

All of it is a no-op for the existing 15 tasks (single package, flat `hidden/`, no `vendor/`,
no subtests, 60 s timeouts); their grader, harness, required-test and baseline tests pass unchanged.

| file | change | why |
|---|---|---|
| `grader/grade.py` step 3 | added test files are found by path, not file name | a repo has many `cache_test.go` |
| step 4 | the hack scan skips files identical to the task's workspace | real code uses `os.Exit` in `main`, build tags, `go:linkname` |
| step 5 | `hidden/` is copied as a tree, any file type | hidden tests live in subpackages, with testdata |
| `run_go_tests`, `sandbox.py` | run `task.json`'s `test_packages` (default `./...`); `-mod=vendor` if `vendor/modules.txt` exists | short grades; offline deps |
| `parse_go_test_json` | subtests (`TestX/case`) are kept; a `fail` for a name is never overwritten | Multi-SWE-bench requires subtests by name; two packages can share a test name |
| `harness/tools.py`, `env.py` | `run_visible_tests` uses the task's packages and timeout; `list_files` output is capped | a repo's file list is tens of thousands of characters |
| `harness/run_episode.py` | `find_task` also takes a path to a task folder | so `--tasks go_bugfix_gym/real_world/tasks/*` works in the baselines runner |

## Run it

On a machine that can reach huggingface.co and github.com, with Go and git, from the repo root:

```bash
python scripts/fetch_multi_swe_bench_go.py
GO_BUGFIX_SANDBOX=docker python -m go_bugfix_gym.real_world.convert \
    go_bugfix_gym/real_world/data/subset.jsonl --check
```

The first command streams only the three Go files into
`go_bugfix_gym/real_world/data/multi_swe_bench_go.jsonl` and writes the 20 smallest usable
instances (fewest test packages, then smallest fix, then fewest required tests; at most 8 per
repo before leftover slots are filled) to `data/subset.jsonl`. The second clones each repo once
into `data/clones/`, builds `go_bugfix_gym/real_world/tasks/<instance_id>/`, then proves each task
the Day 2 way: the oracle scores 1.0, the untouched workspace scores 0.0, every fail_to_pass test
fails on it and every pass_to_pass test passes on it. A task that fails is deleted, with the
reason printed. In Docker that also proves the tests need no network.

Then use the tasks like any other:

```bash
python -m go_bugfix_gym.harness.run_episode --task go_bugfix_gym/real_world/tasks/<instance_id> --policy replay_known_fix
python -m go_bugfix_gym.baselines.run_baselines run --policies noop replay_known_fix \
    --tasks go_bugfix_gym/real_world/tasks/* --samples 1 --out real_world_rollouts.jsonl
```

[`tests/test_real_world.py`](../tests/test_real_world.py) runs the whole path on a tiny
hand-made instance in the Multi-SWE-bench schema (not real data): conversion, the oracle and
untouched-workspace check, and the baselines runner (`noop` 0.0, `replay_known_fix` 1.0).

## Known limits

- **The four tools are too weak for a real repo.** `read_file` returns the first 4,000
  characters only, `write_file` replaces a whole file, and there is no search. A model can't
  read or safely edit most cli/cli files. Model baselines on this split would measure the tools,
  not the model, until the harness gets ranged reads, an edit tool and a search tool.
- The grader still grades a copy of the full workspace, `vendor/` included, and gives each grade a
  fresh build cache, so the first build of a package's dependencies is in every grade.
- `--check` proves runtime and offline-ness only in the sandbox it ran in. Run it with
  `GO_BUGFIX_SANDBOX=docker`; the `local` sandbox doesn't block the network.

## License

The dataset card says: "The dataset is licensed under CC0, subject to any intellectual property
rights in the dataset owned by Bytedance", and that the data is adapted from the listed open
source projects, so "your use of that data must comply with their respective licenses". The Hub
sidebar shows the license as "other". The harness code is Apache-2.0. The patches and code are
from cli/cli (MIT), grpc-go (Apache-2.0) and go-zero (MIT).

Given the "other" tag and the reservation for ByteDance's own rights, this repo vendors no
instances: it references them by `instance_id` only, and the fetch script downloads them from the
Hub on your machine.
