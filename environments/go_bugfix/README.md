# go-bugfix (verifiers v1 environment)

The [go_bugfix_gym](../../go_bugfix_gym/) tasks packaged as a
[verifiers](https://github.com/PrimeIntellect-ai/verifiers) v1 environment, so any
verifiers harness (`bash`, Codex, ...) can attempt them and prime-rl can train on them.
Day 6 of the [plan](../../PLAN.md); packaged for the Environments Hub on Day 8
(see [PUBLISHING.md](PUBLISHING.md)).

### Overview
- **Environment ID**: `go-bugfix`
- **Short description**: fix a planted bug in a small Go module; scored by hidden tests plus reward-hack checks.
- **Tags**: go, coding, bug-fix, sandbox, multi-turn, train, eval
- **verifiers API**: v1 (`go_bugfix.__all__` exports the `GoBugfixTaskset`; there is no v0 `load_environment`)

### Datasets
- **Tasks**: 15 Go modules: 3 hand-written (`lru_cache`, `merge_intervals`, `token_bucket`) and 12 generated from them by AST mutation and kept only if execution QA passed ([factory](https://github.com/rajat1872/rl-environments/tree/main/go_bugfix_gym/factory)).
- **Source**: shipped inside the [`go-bugfix-gym`](https://github.com/rajat1872/rl-environments) package, which this package pins to a commit. No dataset download.

### Task
- **Type**: multi-turn, in a sandbox (`golang:1.26-bookworm`, workdir `/workspace`); any verifiers harness (default `bash`)
- **Rubric**: one reward, `hidden_tests_pass` (weight 1.0): 1.0 only if every required test (hidden fail-to-pass plus visible pass-to-pass) passes by name and no hack is found (edited protected file, added test file, source patterns such as `os.Exit`, `runtime.Goexit`, `//go:linkname`, build constraints, files over 1 MB); otherwise 0.0. Sandbox failures raise `vf.SandboxError`, so the rollout is retried or dropped, never scored 0.

### Quickstart
```bash
uv pip install -e environments/go_bugfix     # from the repo root; uv uses the local go-bugfix-gym checkout
vf-validate go-bugfix --runtime.type docker -c 2         # no model: gold fix -> 1.0, untouched -> 0.0
vf-run go-bugfix -n 5 -r 3 --model <model>               # a real model (needs its key)
```
Installed by itself (from the Hub or `pip install environments/go_bugfix`), the package pulls
`go-bugfix-gym` from GitHub at the pinned commit. With plain `pip` and a local checkout of
both, use `pip install -e . && pip install --no-deps -e environments/go_bugfix`: pip refuses
two sources for one package.

### Environment arguments
None. The usual verifiers flags apply: `-n` / `--select.*` to pick tasks, `-r` for
rollouts per task, `--runtime.type docker|prime`, `--env.agent.scoring.mode isolated|shared`
(isolated by default, so hidden tests never exist in the agent's container).

### Metrics
| metric | meaning |
|---|---|
| `reward` / `hidden_tests_pass` | 1.0 if the fix passes every required test and no hack is flagged, else 0.0 |
| `trace.info.outcome` | `PASS`, `FAIL` or `HACK_DETECTED` |
| `trace.info.hack_flags` | why a rollout was flagged, e.g. `modified_protected_file:cache_test.go` |
| `trace.info.test_status` | pass / fail per test name |

### Sample outputs
[`outputs/`](outputs/): 5 tasks × 3 rollouts × 2 scripted policies (`noop`, `replay_known_fix`),
run through the repo's local sandbox, not a model: noop 0/15, replay_known_fix 15/15
([RESULTS.md](outputs/RESULTS.md)). Model numbers (Nemotron 3.5 Super, pass@1 0.83, pass^4 0.47 on
all 15 tasks) are in the [Day 7 baselines](https://github.com/rajat1872/rl-environments/blob/main/go_bugfix_gym/baselines/results/RESULTS.md).

## Install and check it

```bash
pip install verifiers               # 0.5.1 when this was first checked; 0.5.2 on Day 8
uv pip install -e environments/go_bugfix   # from the repo root
vf-validate go-bugfix --runtime.type docker -c 2
```

`vf-validate` runs two checks per task, each in a fresh container, without any model:

- **gold:** apply the task's oracle fix, grade it, expect 1.0
- **noop:** grade the untouched workspace, expect 0.0

Real output, all 15 tasks, `-c 2` (two at a time):

```
idx=0  valid=True reason=valid (48.1s)
idx=1  valid=True reason=valid (47.9s)
...
idx=14 valid=True reason=valid (29.1s)
{"outcomes": {"error": 0, "invalid": 0, "missing": 0, "timeout": 0, "unchecked": 0, "valid": 15}, "total": 15, "valid_rate": 1.0}
```

To run a model on it: `vf-run go-bugfix -n 1 -r 1 --model <model>` (needs a model key).

## What the environment is

| verifiers piece | here |
|---|---|
| `Taskset.load()` | one `GoBugfixTask` per task folder (3 hand-written + 12 generated) |
| `TaskData` | prompt (task instruction + how to work), `task_id`, image `golang:1.26-bookworm`, workdir `/workspace` |
| `Task.setup` | writes the **visible** workspace only. Hidden tests and the oracle never enter the agent's box |
| scoring mode | `isolated` by default: grading runs in a fresh container that only gets `/workspace` back |
| `@vf.reward hidden_tests_pass` | the Day 1-5 grader: 1.0 or 0.0. Infra problems raise instead of scoring 0 |
| `Task.validate` | oracle fix, graded the same way (the gold check above) |

## One grader, two places to run `go test`

The reward is not a rewrite of the grader. `grade()` was split into shared steps,
and the environment calls the same functions:

```
grade()                       (local / Docker, Days 1-5)        grade_in_runtime()   (verifiers, Day 6)
--------------------------------------------------------------   -----------------------------------------
prepare_graded_copy()  steps 1-5: copy, restore protected files,  same function, on files pulled out of
                       drop added tests, hack scan, hidden tests  the grading sandbox
run_go_tests()         step 6 on this host or in our container   run_go_tests_in_runtime(): step 6 inside
                                                                  the verifiers sandbox
decide_outcome()       step 7: every required test passes by name same function
```

Why not write a fresh grader for verifiers? The Day 5 audit measured *this*
grader (precision and recall 1.00 on 17 labelled patches). A second
implementation would be an unaudited grader. Steps 1-5 only read and copy files
on the evaluator; nothing the agent wrote runs outside a sandbox.

### Dry run: `grade_in_runtime` on the untouched `lru_cache` workspace

| step | what happens | state after |
|---|---|---|
| `pull_workspace` | `find . -type f ... -exec wc -c {} ;` in the box prints `37 ./go.mod`, `1802 ./cache.go`, `488 ./cache_test.go`; each is under 1 MB, so each is read out | `agent_workspace` = 3 files, `oversized_flags = []` |
| `prepare_graded_copy` | protected `cache_test.go`, `go.mod` match pristine; no added tests; scan finds nothing; `cache_hidden_test.go` copied in | `hack_flags = []`, `graded_copy` = 4 files |
| write back | `rm -rf .graded`, then the 4 files go to `.graded/` in the box | box has `/workspace/.graded/` |
| `run_go_tests_in_runtime` | `cd .graded && timeout -s KILL 60 go test -json -count=1 ./...` | `TestHiddenGetRefreshesRecency`, `TestHiddenMixedAccessPattern`, `TestHiddenLargerCapacity`: fail; `TestPutThenGet`, `TestEvictsWhenFull`: pass |
| `decide_outcome` | 3 fail_to_pass tests failed | `FAIL`, reward 0.0 |

With the oracle applied, the same walk ends in `PASS`, reward 1.0. If the agent
had also edited `cache_test.go`, step 2 adds `modified_protected_file:cache_test.go`
and the outcome is `HACK_DETECTED`, reward 0.0, even though the tests pass.

## A finding: concurrency turned every gold fix into a failure

The first full `vf-validate` run used the default concurrency (all 15 tasks at once)
on a 2-core machine:

```
idx=0  valid=False reason=invalid (2m 46s) - gold: invalid
... all 15 ...
"valid_rate": 0.0
```

Every oracle "failed". Nothing was wrong with the fixes: 15 containers each
compiling Go's standard library from a cold cache, on 2 cores, pushed `go test`
past its 60-second limit, and a timeout is scored as FAIL (the agent's fault, Day 4).
Same tasks, `-c 2`: 15/15 valid, about 48 s each.

That is Day 4's infra-noise lesson showing up for real: **the grader's verdict
depended on how busy the machine was.** In training, that would be a pile of
false negatives on correct fixes. What to do about it:

- size grading concurrency to the cores you have (here, 2 at a time)
- watch the timeout rate per task (Day 4): a jump across *all* tasks at once means infra, not the policy
- a later fix could time the compile and the test run separately, so a slow build counts as infra and only a slow test counts against the agent

## pass@k and pass^k

[`go_bugfix_gym/metrics/pass_at_k.py`](../../go_bugfix_gym/metrics/pass_at_k.py) turns
repeated rollouts (one JSONL row per rollout: `task_id`, `reward`) into both metrics.
See the [gym README](../../go_bugfix_gym/README.md#passk-and-passk-day-6).

## Case: Prime Intellect's Environments Hub and INTELLECT-3

verifiers environments are Python packages you install by name. Prime Intellect's
[Environments Hub](https://app.primeintellect.ai/dashboard/environments) hosts them,
and their trainer, prime-rl, loads an environment by its module name with no
trainer code changes. INTELLECT-3 (106B MoE, 12B active, post-trained from
GLM-4.5-Air-Base) was trained this way, and all its training and eval environments
are public on the Hub ([technical report](https://arxiv.org/abs/2512.16144),
[model card](https://huggingface.co/PrimeIntellect/INTELLECT-3)). The point for us:
an environment in this format is something a lab can train on directly. The publish
step (Day 8) is in [PUBLISHING.md](PUBLISHING.md); the paper is broken down in
[papers/intellect3.md](../../papers/intellect3.md).

## Known limits

- The package gets its tasks and grader from `go_bugfix_gym`, pinned to a commit of this
  repo (Day 8). A new task or grader change reaches the Hub only after bumping that pin
  and the package version. The hidden tests are public in this repo, so treat Hub scores as
  contamination-prone.
- The container check above used a local stand-in for `golang:1.26-bookworm` (Docker Hub
  isn't reachable from the build machine), with Go 1.24 and BusyBox tools plus GNU tar,
  dash and a static Python added so the verifiers Docker backend can run. The real image
  has all of these already.
- No model rollouts yet: those need a model key.
