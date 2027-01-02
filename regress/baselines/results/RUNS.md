# Every baseline run so far

No run cost money: models ran on free tiers (OpenRouter `:free`, NVIDIA's free API), and the
OpenRouter credit was never touched. "Tries" are episodes; pass@1 uses each task's first 4.

| # | when | tasks | what ran | result | details |
|---|---|---|---|---|---|
| 1 | Dec 25 | 15 | Nemotron 3.5 Super VL (OpenRouter, free), 4 tries; scripted policies | pass@1 0.833, pass@4 1.000, pass^4 0.467; `coin_flip:0.5` 0.417 | [RESULTS.md](RESULTS.md), [FAILURE_ANALYSIS.md](FAILURE_ANALYSIS.md) |
| 2 | Dec 28 | 5 | `noop`, `replay_known_fix`, 3 tries each (the environment's sample outputs) | 0/15 and 15/15 | [outputs/](../../../environments/regress/outputs/) |
| 3 | Dec 28 | 15 | `vf-validate` in Docker: known fix and untouched workspace per task | 15/15 valid two at a time; 0/15 with all at once (`go test` timed out) | [environment README](../../../environments/regress/README.md) |
| 4 | Dec 31 | 72 | scripted: `noop`, `replay_known_fix`, `wandering` once; `coin_flip:0.5` 4 times | 0/72, 72/72, 0/72; coin flip 0.479 | [RESULTS_72_TASKS.md](RESULTS_72_TASKS.md) |
| 5 | Dec 31 | 72 (stopped at 23-25) | Super VL and Lightning on NVIDIA, Super VL on OpenRouter: first attempt | **invalid**: 0 passes on generated tasks, because `read_file` cut files at 4,000 characters and compile errors never reached the model | set aside, not committed |
| 6 | Dec 31 - Jan 1 | 72 | Super VL on NVIDIA, 4 tries, then 4 more on the 51 all-pass or all-fail tasks | pass@1 0.872, pass@4 0.972, pass^4 0.681; mixed tasks 21 → 30 | [RESULTS_72_TASKS.md](RESULTS_72_TASKS.md) |
| 7 | Dec 31 - Jan 2 | 72 | Lightning on NVIDIA, 4 tries, then 4 more on 32 tasks | pass@1 0.403, pass@4 0.694, pass^4 0.139; mixed tasks 40 → 49 | [RESULTS_72_TASKS.md](RESULTS_72_TASKS.md) |
| 8 | Dec 31 - Jan 2 | 25 of 72 | Super VL on OpenRouter, fixed harness, 4 tries | pass@1 0.81; stopped because it repeats run 6 | `rollouts_72_tasks.jsonl` |

Runs 6-8 used harness commit `09e77eb`: `read_file` returns up to 20,000 characters per file,
compile errors reach the model, and replies may be 16,384 tokens long. Run 1's 15 tasks were
unaffected by the old limit: every file in them is under 2.3 KB.

## What the runs taught

- **Read a failing trajectory before trusting a 0.** Run 5 looked like a weak model. One
  trajectory showed the model rewriting files it had only seen the first 4,000 characters of, and
  running the tests blind while the build failed.
- **A mixed task is worth more than a solved one.** GRPO learns only from tasks where some tries
  pass and some fail. Topping up all-pass and all-fail tasks from 4 tries to 8 found 9 more mixed
  tasks for each model.
- **The weaker model is the better training target here.** Lightning has 49 mixed tasks out of
  72; Super VL already solves 40 every time.
- **Free endpoints throttle.** In run 5, Super VL did 51 tries in its first hour on NVIDIA, then
  about 7 an hour with five processes sharing the account. Runs 6 and 7 averaged about 28 and 11
  tries an hour: 18 hours for Super VL, 37 for Lightning.
