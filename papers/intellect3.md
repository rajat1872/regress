# INTELLECT-3: Technical Report

Prime Intellect Team, December 2025.
[arXiv 2512.16144](https://arxiv.org/abs/2512.16144) · Day 8 of the plan (read for the
environments and infrastructure sections).

## TL;DR

- INTELLECT-3 is a 106B-parameter Mixture-of-Experts model (12B active), made by SFT and then large-scale RL on top of GLM-4.5-Air-Base, with RL on 512 H200 GPUs.
- The report is really about the **open stack** behind it: prime-rl (asynchronous RL trainer), verifiers (the environment library), the Environments Hub (where environments are published) and Prime Sandboxes (code execution at thousands of containers).
- For an environment builder the message is: package your environment as a standard installable module, and a lab can train on it with no trainer changes.

## The problem it solves

Labs that do RL on agents keep their environments and their RL infrastructure private.
Outside groups can copy a recipe from a paper but not the thing that matters most for
agentic RL: lots of tested environments plus a system that can run them at scale
(thousands of sandboxes, multi-turn rollouts, slow tool calls). INTELLECT-3 is the
attempt to ship all of it in the open and prove it works by training a strong model with it.

## How it works

```
 Environments Hub ──install──> environment module (dataset + rollout + rubric + entry point)
                                        │
   prime-rl orchestrator ──loads by module name──┘
        │  sends prompts, gets back rollouts with rewards, token ids, logprobs
        ├──> inference GPUs (vLLM)  ──── code / SWE tool calls ───> Prime Sandboxes
        └──> trainer GPUs (FSDP 2)  ──── new weights pushed to inference mid-generation
```

**prime-rl (Section 2.1).** Three parts: an orchestrator, a trainer and vLLM inference
servers, on separate GPUs. Training is **asynchronous and off-policy**: inference keeps
generating with slightly old weights while the trainer updates. New weights are loaded
**in flight**, in the middle of generation. A rollout whose policy is more than
`max_off_policy_steps` behind is thrown away (8 in the INTELLECT-3 run). One client per
inference node, round-robin; they report throughput growing linearly with nodes.

**verifiers (Section 2.2.1-2.2.2).** An environment is an installable Python module made of four
things: a dataset (prompt plus metadata such as the answer or test cases), a rollout
method (the multi-turn loop that collects tokens and logprobs), a Rubric (one or more
weighted reward functions that see prompt, completion, answer and rollout state), and a
`load_environment` entry point. The class ladder goes Environment → MultiTurnEnv →
ToolEnv → StatefulToolEnv → SandboxEnv → CodeEnv. prime-rl loads environments by their
Python module name, so a new environment needs no trainer code change. Several
environments are mixed into one training run with an EnvGroup, which joins the datasets
and routes each row back to its own environment.

**Environments Hub (Section 2.2.3).** Environments are published as standalone packages
with pinned dependencies and a standard entry point, so they can be versioned, shared
and tested apart from any training code. The report says more than 500 environments had
been released on it, helped by an RL Residency and bounty programs.

**Prime Sandboxes (Section 2.3).** Running untrusted model code at RL scale broke the
naive approach: every command went through `kubectl exec`, so every command was a
Kubernetes API request written to etcd, and with thousands of sandboxes the API server and
etcd's write locks pushed each command to about 2.5 s. Their fix: a Rust gateway that
reaches each sandbox pod directly (Kubernetes headless services plus DNS) and a sidecar in
the pod that runs the command with `nsenter`, so the hot path skips the Kubernetes API;
gVisor (`runsc`) for isolation; warm pools and lazy image streaming so a cold start is
under 10 s; and up to 256 sandboxes packed per node.

**Compute (Section 2.4).** 512 H200 GPUs over 64 nodes, InfiniBand, Slurm. The RL run used
60 nodes: 16 for training and 44 for inference.

**Training recipe (Section 3).** Two SFT stages (general reasoning, then agentic data
with longer context), then RL. The RL mix (Section 3.1):

| environment | size | how it is graded |
|---|---|---|
| math | 21.2K problems | `math-verify`, with an LLM judge to re-check rule-based misses |
| code | 8.6K problems | up to 15 test cases run in Prime Sandboxes (over 4,000 concurrent) |
| science | 29.3K problems | `math-verify` plus an LLM judge |
| logic | 11.6K problems, 29 task types | rule checkers (puzzles such as Sudoku, Minesweeper) |
| deep research | 2.2K for RL | 1 for a correct final answer, else 0 |
| software engineering | over 20,000 sandbox images | the repo's tests must go from failing to passing; up to 200 turns |

Two details matter for us: each dataset was **filtered by difficulty** using a small
model's solve rate over 8 or 16 tries (tasks that are always solved are dropped), and when a
**sandbox fails, the rollout is masked out** instead of being scored 0. RL ran with 256
prompts × 16 rollouts per step, a 65,536-token context, and about 1,500 s per step.

## Results that matter

Table 2 (Section 4):

| model | AIME24 | AIME25 | LiveCodeBench v6 | GPQA | HLE | MMLU-Pro |
|---|---|---|---|---|---|---|
| INTELLECT-3 | 90.8 | 88.0 | 69.3 | 74.4 | 14.6 | 81.9 |
| GLM-4.5-Air (Z.ai's own post-training of the same base) | 84.6 | 82.0 | 61.5 | 73.3 | 13.3 | 73.9 |
| GLM-4.6 (larger) | 92.0 | 90.3 | 73.0 | 78.8 | 13.3 | 83.1 |
| DeepSeek v3.2 | 88.1 | 84.7 | 71.6 | 81.4 | 17.9 | 84.6 |

- Biggest gains over GLM-4.5-Air are on math and code (+6.2 AIME24, +7.8 LiveCodeBench), the
  domains with code-checkable rewards. Science (GPQA) moved by about 1 point.
- Rewards and benchmark scores were still going up when RL stopped, so the run had not plateaued.

## What went wrong later

- **The entry point changed.** The paper describes a `load_environment()` function returning
  an Environment with a Rubric. verifiers v1 (the 0.2+ releases) dropped that API: an
  environment is now a package whose `__all__` exports a `Taskset`, tasks carry their own
  `@vf.reward` methods, and harnesses (bash, Codex, ...) are separate from tasks. The Hub
  CLI now tags each push as v0 or v1. Our environment is v1, so the paper's class ladder
  is history for us.
- **Two repos, not one.** The community environments repo (first `prime-environments`, now
  `community-environments`) still uses the old API; Prime Intellect's own v1 environments
  moved to a separate `prime-envs` repo that is maintained by their team.
- **Benchmarks are self-run.** Some comparison numbers come from OpenRouter or TogetherAI
  runs and AIME is graded without an LLM judge, so the table is not a controlled comparison.
- **Masking hides infra failures from the reward, but not from you.** Dropping failed-sandbox
  rollouts keeps the reward clean, but if failures cluster on hard tasks, the training
  mix quietly shifts toward easy ones. The report does not say how often it happened.

## The lesson in one line

**An environment is worth what a trainer can do with it without asking you: make it
installable by name, graded by code, honest about infra failures, and filtered to tasks
that are neither always nor never solved.**

## Where this shows up in our code

| INTELLECT-3 idea | here |
|---|---|
| environment = installable module a trainer loads by name | [`environments/go_bugfix/`](../environments/go_bugfix/) (v1: `__all__` exports `GoBugfixTaskset`) |
| publish with pinned dependencies | [`environments/go_bugfix/pyproject.toml`](../environments/go_bugfix/pyproject.toml) pins `go-bugfix-gym` to a commit, so a Hub install gets the audited grader (Day 8) |
| failed sandbox → mask, never score 0 | `hidden_tests_pass` raises `vf.SandboxError` on infra problems ([`taskset.py`](../environments/go_bugfix/go_bugfix/taskset.py)); Day 4 split infra errors from task failures |
| SWE reward = tests go from failing to passing | hidden `fail_to_pass` tests in [`grader/grade.py`](../go_bugfix_gym/grader/grade.py) |
| difficulty filter by solve rate | difficulty buckets in [`baselines/`](../go_bugfix_gym/baselines/) (Day 7) |
| sandboxes at scale | our Docker sandbox (Day 4) and the `-c 2` concurrency finding in the [environment README](../environments/go_bugfix/README.md) |
| the publish step | [`PUBLISHING.md`](../environments/go_bugfix/PUBLISHING.md): the drafted PR and `prime env push` command |

## Check yourself

1. Name the four parts of a verifiers environment as the paper describes them, and say what replaced `load_environment` in verifiers v1.
2. prime-rl lets inference run on old weights. What setting stops a rollout from being too stale, and what value did INTELLECT-3 use?
3. When a code or SWE sandbox fails, INTELLECT-3 masks the rollout. Why is that better than giving it reward 0, and what could it still hide?
4. Why did the naive `kubectl exec` setup reach about 2.5 s per command, and name two things Prime Sandboxes did about it.
5. INTELLECT-3 filtered tasks by a small model's solve rate. Which of our Day 7 difficulty buckets would that filter throw away, and why?
