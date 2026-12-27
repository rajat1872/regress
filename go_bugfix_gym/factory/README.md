# Task factory

Hand-writing bug-fix tasks doesn't scale, and hand-labelling which tests should
fail is error-prone. The factory turns **correct code + its tests** into
verified tasks automatically, the "procedural" strategy from
[SWE-smith](../../papers/swe_smith.md).

```
correct package (hand-written task + oracle fix, or an open-source package in sources/)
   │  mutate list: every place a bug can go
   ▼
apply ONE mutation ──► run all tests (visible + hidden)
   │
   ├─ no test result?            → reject: does_not_compile
   ├─ timed out?                 → reject: hangs
   ├─ some test has no result?   → reject: tests_did_not_run    (a panic killed the test binary)
   ├─ every test still passes?   → reject: no_test_catches_it   (a no-op would score 1.0)
   ├─ >60% of tests fail?        → reject: too_broad            (trivial to locate)
   ├─ same source as a kept one? → reject: duplicate
   ▼
(--harder) pair two kept mutants on different lines, same checks, plus:
   ├─ one changes the code the other targets? → reject: overlapping_sites
   ├─ a bug's own failures all vanish?        → reject: masks_a_bug
   ▼
write task: workspace (mutant + visible tests), hidden/, solution/ (original file),
            task.json with fail_to_pass / pass_to_pass LABELLED BY RUNNING THEM,
            instruction = behavioural bug report (input -> wrong output), no file or test names
   │
   ▼
prove with the real grader: oracle must PASS, doing nothing must FAIL
```

## The mutation operators (`mutate/main.go`)

| operator | change | the human slip it imitates |
|---|---|---|
| `flip_comparison` | `<` ↔ `<=`, `>` ↔ `>=`, `==` ↔ `!=` | boundary / off-by-one |
| `swap_arithmetic` | `+` ↔ `-`, `*` ↔ `/` | wrong sign or unit |
| `negate_condition` | `if x` → `if !(x)` | inverted check |
| `off_by_one` | integer literal `n` → `n+1` | wrong constant |
| `delete_call` | drop a statement that is just a call | forgotten step (e.g. `MoveToFront`) |
| `drop_early_return` | delete the `return` / `continue` / `break` that ends an `if` body (the body keeps its other statements), or a whole guard clause `if cond { return }` | missing early exit: the case falls through into the main path |
| `swap_operands` | `a - b` → `b - a`, `a < b` → `b < a` (for `-`, `/`, `%`, `<`, `<=`, `>`, `>=`) | arguments in the wrong order |

The last two change structure, not one token. A deleted statement leaves no blank
line behind, since that would point straight at the bug.

Sites are numbered in a fixed walk of the syntax tree, so `apply <file> 3` is
reproducible.

## Run it

```bash
# check the hand-written tasks: does every listed test actually do its job?
python -m go_bugfix_gym.factory.build_tasks --audit

# generate tasks into go_bugfix_gym/tasks_generated/ and prove each with the grader
python -m go_bugfix_gym.factory.build_tasks --max-per-source 6

# harder batch: only structural single bugs and 2-bug composites
python -m go_bugfix_gym.factory.build_tasks --harder --max-per-source 2 --max-pairs-per-source 4
```

## Harder tasks (`--harder`)

The first 12 generated tasks were too easy (Nemotron pass@1 0.83, see
[FAILURE_ANALYSIS.md](../baselines/results/FAILURE_ANALYSIS.md)). Three changes:

1. **The instruction is a bug report, not a pointer.** It used to name the file
   and paraphrase the failing test names. Now it gives the input and the wrong
   output: a hand-written reproduction per test ([`bug_reports.json`](bug_reports.json))
   plus the failing test's own message, read from `go test -json`. One symptom per
   injected bug; `bug_report()` asserts no file or test name is in the text.
2. **Two bugs per task.** Two mutants that each pass QA alone are applied together
   (highest site id first, so the lower id still points at the same code). Because
   each half fails tests on its own, fixing one still leaves hidden tests failing.
   A pair is dropped if one bug hides all of the other's failures, since its bug
   report could not show that bug.
3. **Structural bug classes**: `drop_early_return` and `swap_operands` above.

Example, `merge_intervals__drop_early_return_0__flip_comparison_14` (guard clause
deleted, and `<=` turned into `<`):

```
Bug report for Merge:
- Merge(nil) -> panics: runtime error: index out of range [0] with length 0
- Merge([{50 60} {0 50} {61 70}]) -> Merge = [{0 50} {50 60} {61 70}], want [{0 60} {61 70}]
Find and fix the cause. The doc comments describe the intended behaviour. Do not change the public API.
```

Real run (41 sites across the 3 packages, then 16 pairs tried):

```
kept 10 tasks; rejected: {"does_not_compile": 2, "kept_only_for_pairs": 8, "no_test_catches_it": 4,
  "pair_masks_a_bug": 4, "pair_no_test_catches_it": 1, "pair_too_broad": 5, "tests_did_not_run": 7, "too_broad": 16}
proving every kept task with the real grader (oracle must PASS, no-op must FAIL):  10/10 ok
```

| task | bugs |
|---|---|
| `lru_cache__drop_early_return_5` | `Put` on an existing key no longer returns, so the key is inserted twice |
| `lru_cache__delete_call_1__drop_early_return_5` | that, plus `Get` no longer refreshes recency |
| `lru_cache__delete_call_1__delete_call_6` | neither `Get` nor `Put` refreshes recency |
| `lru_cache__delete_call_6__delete_call_10` | `Put` update does not refresh recency; eviction does not unlink the node |
| `merge_intervals__drop_early_return_0` | empty-input guard deleted |
| `merge_intervals__drop_early_return_0__flip_comparison_14` | guard deleted; touching slots not merged |
| `merge_intervals__off_by_one_4__flip_comparison_14` | guard checks `== 1`; touching slots not merged |
| `merge_intervals__off_by_one_8__flip_comparison_14` | loop skips the second slot; touching slots not merged |
| `token_bucket__swap_operands_4` | `1 >= tokens` instead of `tokens >= 1` |
| `token_bucket__swap_operands_9` | capacity clamp inverted |

Site ids now count the two new operators, so ids of the first 12 tasks'
`generated_from` no longer match `mutate list`. Those tasks were left as they were
(their instructions still name the file), so the Day 8 baseline stays comparable.

## Open-source sources (`sources/`)

Three hand-written packages with 5-6 tests each gave only 10 harder tasks: most bugs broke more
than 60% of the tests. `sources/` adds 8 packages of real open-source Go code, each with the
upstream tests (visible) plus new narrow tests (hidden), so most bugs break only a few tests.
Each folder holds `workspace/` (code, upstream tests, `go.mod`), `hidden/` (the new tests), the
upstream `LICENSE` (and `NOTICE` for Apache-2.0) and `ATTRIBUTION.md` (repo, commit, files, every
change). The factory copies the licence files next to each generated task, outside `workspace/`,
so the agent does not see where the code came from. Every test has a reproduction in
[`bug_reports.json`](bug_reports.json); `tests/test_factory.py` checks that.

| source | upstream | licence | code lines | tests (upstream + new) | single mutants accepted |
|---|---|---|---|---|---|
| `consistent_hash` | [stathat/consistent](https://github.com/stathat/consistent) | MIT | 209 | 24 + 13 | 37 / 104 |
| `edit_distance` | [agext/levenshtein](https://github.com/agext/levenshtein) | Apache-2.0 | 273 | 2 + 22 | 181 / 314 |
| `exponential_backoff` | [cenkalti/backoff](https://github.com/cenkalti/backoff) (`backoff.go`, `exponential.go`) | MIT | 102 | 15 + 13 | 67 / 77 |
| `glob_match` | [tidwall/match](https://github.com/tidwall/match) | MIT | 206 | 10 + 16 | 101 / 169 |
| `lfu_cache` | [dgrijalva/lfu-go](https://github.com/dgrijalva/lfu-go) | MIT | 130 | 3 + 11 | 15 / 54 |
| `ring_queue` | [eapache/queue](https://github.com/eapache/queue) | MIT | 62 | 8 + 11 | 16 / 52 |
| `semver` | [coreos/go-semver](https://github.com/coreos/go-semver) | Apache-2.0 | 221 | 11 + 21 | 105 / 160 |
| `shell_words` | [kballard/go-shellquote](https://github.com/kballard/go-shellquote) | MIT | 202 | 4 + 20 | 95 / 158 |

Code lines are non-blank, non-comment lines of the one source file. Every package uses the
standard library only; multi-file packages were joined into one file because the factory
mutates one file per package. Tests that were random were given a fixed seed, so a mutant
gets the same labels every run.

Real run, `--harder --max-per-source 2 --max-pairs-per-source 4`, all 11 sources (1,129 sites,
about 30 minutes including the grader proof):

```
kept 57 tasks; rejected: {"does_not_compile": 23, "hangs": 24, "kept_only_for_pairs": 492, "no_test_catches_it": 194,
  "over_cap": 117, "pair_hangs": 2, "pair_masks_a_bug": 4, "pair_no_test_catches_it": 1, "pair_too_broad": 4,
  "tests_did_not_run": 233, "too_broad": 26}
proving every kept task with the real grader (oracle must PASS, no-op must FAIL):  57/57 ok
```

Each new source hits both caps (2 single + 4 pair tasks), so the caps, not the sources, now
limit the count. One bug may appear in at most 2 kept pairs (`MAX_PAIRS_PER_BUG`); before that
rule the first `consistent_hash` bug was in all 4 of its pairs. That rule also drops one old
`merge_intervals` pair, whose bug was already in 2 pairs.

## Real output

**Audit of the Day 1 hand-written tasks.** The first run (12 s) found a wrong label:

```
lru_cache:
  PROBLEM: TestHiddenMixedAccessPattern is listed fail_to_pass but PASSES on the buggy code (checks nothing)
merge_intervals: ok
token_bucket: ok
```

One of the two `fail_to_pass` tests in Day 1's `lru_cache` never actually
failed. Its access pattern evicts the same key whether or not `Get` refreshes
recency. Every Day 1 grader test still passed, because the *other*
fail-to-pass test caught the bug. A hand-written label was wrong and only
execution exposed it, which is the strongest argument for this factory.

The same problem was also found by hand: running the hidden tests by name on
the buggy code ([`tests/test_required_tests.py`](../tests/test_required_tests.py))
showed this test never failed. It was rewritten so the key it expects evicted
depends on `Get` refreshing recency, and the audit now prints `ok` for all three.

**Generation** (29 mutation sites across 3 packages, 1 min 48 s, after that rewrite):

```
lru_cache: 9 mutation sites, 4 tests
  site  0 line  36 delete_call         'call statement' -> '(deleted)'  accepted  breaks 2/4
  site  1 line  33 negate_condition           'if cond' -> 'if !(cond)' too_broad  breaks 4/4
  site  2 line  34 off_by_one                       '0' -> '1'          no_test_catches_it
  ...
kept 12 tasks; rejected: {"does_not_compile": 1, "no_test_catches_it": 4, "too_broad": 12}

proving every kept task with the real grader (oracle must PASS, no-op must FAIL):
  ok   lru_cache__delete_call_0: oracle=PASS no-op=FAIL
  ...   (12/12 ok)
```

- `lru_cache__delete_call_0` regenerates the Day 1 task from scratch, with the
  same labels as the hand-written `task.json`: both hidden tests are
  `fail_to_pass`. Generated against the old test, it had listed
  `TestHiddenMixedAccessPattern` as `pass_to_pass`, which was right for that
  test and was the factory's own evidence that the hand-written label was wrong.
- **The 4 `no_test_catches_it` mutants are test gaps, found for free.** For
  example, `lru_cache` site 2 turns `return 0, false` into `return 1, false` on
  a cache miss and *no test notices*: nothing checks the value returned for a
  missing key. Others are equivalent mutants, like flipping `>` to `>=` where
  equal values give the same result.

## Dry run: `judge_mutant()` on `lru_cache` site 0

| step | code | state after |
|---|---|---|
| 1 | `hashlib.sha256(mutated_source)` | new hash, not in `seen_sources` |
| 2 | copy correct package, overwrite `cache.go` with the mutant | `Get` no longer calls `MoveToFront` |
| 3 | `run_all_tests(...)` | `{PutThenGet: pass, EvictsWhenFull: pass, HiddenGetRefreshesRecency: fail, HiddenMixedAccessPattern: fail}` |
| 4 | `"timed out" in run.detail` | no |
| 5 | `if not run.status_by_test` | 4 results, so it compiled |
| 6 | `fail_to_pass = [tests not passing]` | `["TestHiddenGetRefreshesRecency", "TestHiddenMixedAccessPattern"]` |
| 7 | `if not fail_to_pass` | non-empty, so a no-op can't score 1.0 |
| 8 | `len(fail_to_pass) / len(all_tests) > 0.6` | 2/4 = 0.5, not too broad |
| 9 | add hash to `seen_sources`, return `accepted` | `pass_to_pass` = the other 2 |

## Known limits (v0)

- **Template issue text.** The bug report is built from a hand-written
  reproduction per test plus the test's message. SWE-smith found fixed
  templates train worse than LM-written issues; an LM-written issue step is a
  later upgrade.
- **Early sites win.** Singles and pairs are taken in site order until the cap, so a source's
  tasks cluster near the top of its file (all 6 `edit_distance` tasks touch prefix/suffix
  trimming). Raising the caps or sampling sites would spread them.
- **A panic in any test kills the test binary**, so `tests_did_not_run` is the largest
  rejection (233). Those are real bugs the factory cannot label yet.
- **At most two bugs per task**, and only within one file. The three hand-written
  packages still have 5-6 tests each, so most of their mutants are too broad.
- `too_broad` at 60% is a crude difficulty filter. Day 21 replaces it with
  solve rates measured on real models.
