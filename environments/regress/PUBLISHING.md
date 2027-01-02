# Publishing regress (Day 8)

Nothing here has been run against the Hub or GitHub yet. The push and the PR are public, so
both wait for a human to read this file first.

## Where an environment can go (checked 2026-12-28)

| route | what it is | fits regress? |
|---|---|---|
| `prime env push` to the [Environments Hub](https://app.primeintellect.ai/dashboard/environments) | any user publishes a package under their own name; the [Prime CLI](https://github.com/PrimeIntellect-ai/prime) builds the wheel plus a source archive and uploads both | **yes, the main route.** The CLI tags a package as verifiers v1 when its `verifiers` floor is 0.2.0 or newer, and reads the taskset from `__all__` |
| PR to [community-environments](https://github.com/PrimeIntellect-ai/community-environments) (was `prime-environments`; the old URL redirects) | community repo; merged environments are published to the Hub under the `primeintellect` org by CI | partly. Its guide and PR template still describe the v0 API (`load_environment`, `vf-eval`), and its last commit is from 2026-05-07 |
| [prime-envs](https://github.com/PrimeIntellect-ai/prime-envs) | Prime Intellect's own v1 environments | no: its README says it is maintained by their research team and sends community work to community-environments |

### What community-environments checks (from its `tests/test_envs.py`, `AGENTS.md`, PR template)

- `environments/<slug>/pyproject.toml` with `name`, `version`, `description` (not the placeholder) and a `tags` list (not the placeholder tags)
- `environments/<slug>/README.md`: setup, dependencies, reward rubric, configuration knobs, sample usage
- a non-empty `outputs/` folder; every `*.jsonl` in it stored with Git LFS
- in a fresh Python 3.12 venv, `uv pip install environments/<slug>` then `import <slug>` works
- `ruff check` passes (their pre-commit also runs `ruff format`)
- PR template asks for `outputs/` from a model run (5 tasks × 3 rollouts, some reward above 0), a self-review, and, if heavy LLM assistance was used, a manual pass to clean up "slop"

**AI-use policy found:** no ban on AI-written PRs. The only rule is a PR-template checkbox:
"If heavy LLM assistance was used (or if N/A), I have performed a manual pass to clean up
any "slop" and ensure that implementation choices are sensible and clean (e.g. no
unnecessary defensive programming)."

### How regress measures up (run on Day 8)

A copy of `environments/regress/` (without this file and without `[tool.uv.sources]`) was
dropped into a scratch checkout of community-environments' `tests/`, committed with their
`.gitattributes` (Git LFS on), and their test file run against it:

```
CHANGED_ENVS=regress_env python -m pytest tests/test_envs.py
6 passed in 5.32s
```

`ruff check` with their config: `All checks passed!`. `ruff format --check`: 1 file would be
reformatted (`taskset.py`, aligned comments and long lines); their pre-commit hook fixes that
on commit.

What does **not** match, and is said so in the PR body below:

- regress is verifiers v1: a `Taskset` exported from `__all__`, no `load_environment()`.
  verifiers 0.5.x has no v0 API left, so a `load_environment` shim would return nothing
  the v0 tooling could run.
- `outputs/` holds scripted rollouts (noop and the known fix), not a model run through
  `vf-eval`. Model numbers exist from the repo's own harness (Day 7) but not as verifiers outputs.

## Changes made for publishing

- `pyproject.toml`: `tags`, `license`; `regress` is now a git dependency pinned to
  commit `30f2366` of this repo (`main` after the harness fixes: whole-file reads, visible
  compile errors, the grader's symlink check; first pinned at `55fad3f`), so the wheel installs on its own
  (`allow-direct-references` lets hatchling build it). `[tool.uv.sources]` still points uv
  at the local checkout for development.
- `README.md`: Overview / Datasets / Task / Quickstart / Environment arguments / Metrics /
  Sample outputs sections in the community format.
- `outputs/`: 5 tasks × 3 rollouts × {noop, replay_known_fix} from the local sandbox
  (`regress.baselines.run_baselines`), with [RESULTS.md](outputs/RESULTS.md) and one
  gzipped trajectory per rollout. noop 0/15, replay_known_fix 15/15. `vf-validate` could
  not be used for this: the taskset needs a container runtime and Docker was not available
  on the Day 8 machine.

Checked on Day 8, when the pin was `55fad3f` and the set had 15 tasks: the wheel built by
`uv build --wheel` declared `Requires-Dist: regress @ git+https://github.com/rajat1872/regress@55fad3f...`;
installed alone into a clean venv it loaded all 15 tasks, and
`regress/tests/test_verifiers_env.py` passed 5/5 against that install.

Re-checked on 2027-01-02 for the current pin: the wheel declares
`Requires-Dist: regress @ git+https://github.com/rajat1872/regress@30f2366...`; installed alone
into a clean Python 3.13 venv (verifiers 0.5.2 from PyPI, `regress` from GitHub) it loads all 72
tasks, and `test_verifiers_env.py` passes 5/5 against it. On macOS the test brings its own
`timeout`, which the real image already has.

## Route A: push to the Hub

From the repo root, logged in to the Prime CLI (`prime login` or
`prime config set-api-key <key>`), on the account that should own it:

```bash
prime env push regress --visibility PUBLIC
```

`regress` resolves to `./environments/regress`. The CLI builds the wheel with
`uv build --wheel` into `environments/regress/dist/` (git-ignored), should report
"Publishing as verifiers v1" and "Exports: taskset RegressTaskset", and uploads version
`0.1.0`. A version can be published once; the next push needs a version bump
(`--auto-bump` does a patch bump). After it lands: `prime env install <owner>/regress-env`.

Not run: `prime` publishes on every successful `push`, and the user approves that first.

## Route B: PR to community-environments

Steps once the text below is approved (fork, branch, commit, open as a draft):

1. Fork `PrimeIntellect-ai/community-environments`, `git lfs install`, `uv sync`, `uv run pre-commit install`.
2. Copy `environments/regress/` to `environments/regress/` in the fork, minus `PUBLISHING.md`
   (`outputs/` is 148 KB with its gzipped trajectories). Delete the `[tool.uv.sources]` table from the copied
   `pyproject.toml` (its `../..` path only exists in this repo). Change relative links in the
   copied README (`../../...`) to `https://github.com/rajat1872/regress/...` URLs.
3. `uv run ruff check --fix environments/regress && uv run pytest tests -k regress_env`.
4. Open as a draft PR with the title and body below.

### PR title

```
Add regress: Go bug-fix tasks graded by hidden tests and reward-hack checks (verifiers v1)
```

### PR body

```markdown
## Description

regress gives the agent a small Go module with one planted bug and a bug report. The agent
works in a container (`golang:1.26-bookworm`) with any verifiers harness. After it stops,
scoring runs in a fresh container that only gets `/workspace` back, so the hidden tests never
exist where the agent can read them.

- 72 tasks: 3 hand-written (`lru_cache`, `merge_intervals`, `token_bucket`) and 69 generated
  by AST mutation, from those 3 and from 8 open-source Go packages. A mutant is kept only if it compiles, some test catches it and
  it breaks no more than 60% of tests; then the real grader must pass the known fix and fail
  the untouched code.
- One reward, `hidden_tests_pass`: 1.0 only if every required test passes by name and no hack
  is flagged (edited protected test file, added test file, `os.Exit` / `runtime.Goexit` /
  `//go:linkname` / build-constraint tricks, oversized files). Otherwise 0.0.
- Infra failures (Go missing in the image, sandbox errors) raise `vf.SandboxError`, so the
  rollout is retried or dropped instead of being scored 0.
- The grader is the one from the source repo, imported rather than rewritten. An audit on 17
  labelled patches measured its precision and recall at 1.00.

Source: https://github.com/rajat1872/regress

## Type of Change
- [x] New environment implementation
- [ ] Update to existing environment
- [ ] Other repo maintenance (docs, tests)

## Evaluation
- [ ] I have included an `outputs/` folder, created via `uv run vf-eval -s <slug> -m <model>`, with at least 5 examples and 3 rollouts per example (the defaults) with a model of my choice, which obtains rewards greater than 0 at least some of the time.
- [ ] I have inspected the outputs and confirm that the both the rollout logic and reward logic is behaving as expected.
- [ ] I have installed the pre-commit hooks.
- [ ] My code passes style rules (`uv run ruff check --fix .`) + tests (`uv run pytest`).

## Checklist
- [ ] My code follows the best practices for `verifiers` environment development as outlined in [AGENTS.md](https://github.com/PrimeIntellect-ai/prime-environments/blob/main/AGENTS.md).
- [ ] If directly adapting an existing implementation (e.g. a well-known benchmark), my environment declares and imports (rather than reimplements) the source code. (N/A: not adapted from an existing benchmark)
- [ ] If directly adapting an existing implementation, my implementation encapsulates all data preparation logic within `load_environment` using original sources directly (rather than e.g. depending on a personally-uploaded custom HF dataset). (N/A: not adapted from an existing benchmark)
- [ ] I have performed a self-review of my own code.
- [ ] If heavy LLM assistance was used (or if N/A), I have performed a manual pass to clean up any "slop" and ensure that implementation choices are sensible and clean (e.g. no unnecessary defensive programming).
- [x] I have commented my code, particularly in hard-to-understand areas (but not excessively).
- [x] I have documented my environment implementation appropriately.

## Additional Notes

**This is a verifiers v1 package.** It exports `RegressTaskset` from `__all__` instead of a
`load_environment()` function, and needs `verifiers>=0.5.1`. Run it with
`vf-validate regress --runtime.type docker -c 2` (no model) or
`vf-run regress -n 5 -r 3 --model <model>`. If this repo only takes v0 environments now,
tell me and I will publish it with `prime env push` instead.

**About `outputs/`.** It holds scripted rollouts, not a model run: 5 tasks × 3 rollouts for a
policy that changes nothing (0/15 pass) and one that applies the known fix (15/15 pass).
`vf-validate` in Docker (gold fix and untouched workspace) gave 15/15 valid when the set had
15 tasks, run against a local stand-in for `golang:1.26-bookworm` with Go 1.24; it has not been
re-run on all 72. The source repo's own harness, in Docker, scores the known fix 72/72 and the
untouched workspace 0/72. Model runs from that harness, 72 tasks × 4 tries: Nemotron 3.5 Super VL
pass@1 0.87, pass^4 0.68; Nemotron 3.5 Lightning pass@1 0.40, pass^4 0.14.

**Concurrency matters.** On a 2-core machine, validating all 15 tasks at once pushed
`go test` past its 60 s limit and every gold fix scored 0. Limit sandbox concurrency to the
cores you have (`-c 2` there).

**Dependency.** Tasks and grader come from `regress`, pinned to a commit of the source
repo by git URL, so no dataset download is needed.
```

Notes for whoever opens it:

- Tick "pre-commit hooks" and "style + tests" only after running them in the fork (step 3).
- The two "self-review" and "manual pass" boxes are the author's to tick after reading the
  code themselves; they are left empty on purpose.
- "Inspected the outputs" is also the author's to tick, after reading `outputs/`.
