# Baselines (Day 7)

Before anyone trains on an environment, they ask three questions:

1. **How good are today's models out of the box?** pass@1 per policy.
2. **How reliable are they?** pass^k: did *all k* attempts at the same task work. This is the
   [τ-bench](../../papers/tau_bench.md) metric; gpt-4o went from 61.2% (pass^1) to under 25%
   (pass^8) on τ-retail.
3. **Which tasks are worth training on?** Difficulty buckets by solve rate. A task every model
   always solves, or none ever solves, gives GRPO no learning signal (every group is all-1 or
   all-0, Day 2).

`run_baselines.py` answers all three: every policy × every task × k samples through the real
harness and grader, then one table.

## Files

| file | what |
|---|---|
| [`chat_model_policy.py`](chat_model_policy.py) | a real model as a harness policy, through any OpenAI-compatible chat API (OpenAI, OpenRouter, Together, Groq, local vLLM / Ollama). Standard library only |
| [`run_baselines.py`](run_baselines.py) | `run`: rollouts to JSONL (resumable). `report`: pass@1 / pass@k / pass^k per policy, a per-task table, difficulty buckets |
| [`results/rollouts.jsonl`](results/rollouts.jsonl) | one line per rollout: policy, task, sample, outcome, reward, steps |
| [`results/RESULTS.md`](results/RESULTS.md) | the generated table |

## Run it with real models

`python scripts/openrouter.py start`, sign in, then `finish <code>` saves an OpenRouter key to
the git-ignored `.env` without printing it. `model:` policies use that key unless
`BASELINE_BASE_URL` and `BASELINE_API_KEY` are set (set those for another provider, or
`http://localhost:11434/v1` for Ollama). `GO_BUGFIX_SANDBOX=docker` runs the model's Go code in
a container instead of on your machine.

```bash
GO_BUGFIX_SANDBOX=docker python -m go_bugfix_gym.baselines.run_baselines run \
    --policies model:<model-id-1> model:<model-id-2> model:<model-id-3> \
    --samples 4 --out go_bugfix_gym/baselines/results/rollouts.jsonl
python -m go_bugfix_gym.baselines.run_baselines report go_bugfix_gym/baselines/results/rollouts.jsonl \
    --markdown go_bugfix_gym/baselines/results/RESULTS.md
```

Use any model ids your provider lists. The run appends and skips rollouts already graded in
the file. An API failure stops the pass with exit code 3; rerun the same command and it
redoes that rollout (the newer row replaces the `MODEL_ERROR` one) and carries on. On free
tiers, `--rate-limit-patience-hours 12` waits out HTTP 429s (1 minute, doubling to 10) instead of
failing. 15 tasks × 4 samples × 3 models is 180 episodes of up to 20 turns each.

The `model:` rows in [RESULTS.md](results/RESULTS.md) ran with `--max-steps 30` (the scripted
rows use the default 20). An earlier run of the same free model scored pass@1 0.383 and pass^4 0.133.
Most of its failures were turns like `Action: write_file {...}`, with the arguments on the Action line,
which the env answered with a misleading "no 'Action: <tool>' line found". The model repeated
the same turn until the budget ran out, often after it had already found the fix. Once the parse
errors named the exact mistake, pass@1 rose to 0.833; the extra 10 steps saved only 2 rollouts.
An env bug can look like task difficulty. Read trajectories before trusting the difficulty buckets.

## Design decisions

| decision | why |
|---|---|
| API failure → `reward: None`, outcome `MODEL_ERROR` | a 429 or a dropped connection is not a wrong answer. Scoring it 0 would punish the model for our provider's outage (Day 4: infra is dropped, not failed) |
| retry only 408/409/429/5xx and timeouts, with 1 s, 2 s, 4 s backoff | those can succeed on a second try; a 401 (bad key) or a malformed response won't, so fail fast |
| fresh policy (and fresh chat history) per episode | samples must be independent, or pass^k means nothing |
| temperature 1.0 by default | with k samples at temperature 0 you get k copies of one answer, and pass^k = pass@k by construction |
| difficulty from `model:` rows only | a scripted policy's 15/15 says the plumbing works, not that the tasks are easy |
| pass^k at the largest k every task has | the estimator needs k ≤ n on every task; tasks are weighted equally (as in τ-bench) |
| scripted policies in the same table | `replay_known_fix` must be 1.000 and `noop` 0.000. If they aren't, the numbers above them are not trustworthy |

## Dry run: `build_report` on a tiny file

Five rows for `model:a` on two tasks (one API failure), plus one scripted row:

```
model:a  task_x  rewards 1, 1, 1, 0
model:a  task_y  rewards 0, 0, 0, 0, None
replay_known_fix  task_y  reward 1
```

| step | value |
|---|---|
| graded rows for `model:a` | 8 (the `None` is dropped, `dropped = 1`) |
| `solve_rates` | task_x → (3 correct, 4 graded), task_y → (0, 4) |
| `largest_k` | min(4, 4) = 4, so the report shows pass@1, pass@4, pass^4 |
| pass@1 | mean(3/4, 0/4) = 0.375 |
| pass@4 | mean(1 − C(1,4)/C(4,4), 1 − C(4,4)/C(4,4)) = mean(1, 0) = 0.5 |
| pass^4 | mean(C(3,4)/C(4,4), C(0,4)/C(4,4)) = mean(0, 0) = 0.0 |
| buckets (from `model:` rows only) | task_x 3/4 = 0.75 → `easy`; task_y 0/4 → `unsolved`. The scripted 1/1 on task_y does not move it |

This exact case is `test_report_numbers_and_buckets_come_from_model_rows_only`.
