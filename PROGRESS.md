# Progress

A day counts only after its artifact ships **and** its 5-question review is
passed in full.

| day | artifact | review |
|---|---|---|
| 1 | [`regress` v0: hardened grader + 8 adversarial tests](regress/) | passed 5/5, 2026-12-03 (3 retries) |
| 2 | [task factory: AST mutation + execution QA, 12 verified tasks](regress/factory/) | passed 5/5, 2026-12-06 (4 retries) |
| 3 | [agent harness: ReAct loop, workspace-confined tools, JSONL trajectories](regress/harness/) | passed 5/5, 2026-12-08 (1 retry) |
| 4 | [Docker sandbox: container per test run, no network, read-only workspace, memory floor vs kill ceiling, infra errors split from task failures](regress/README.md#sandbox-day-4) | passed 5/5, 2026-12-10 (0 retries) |
| 5 | [grader audit: 17 labelled patches, two independent judges, precision 0.67 → 1.00, recall 0.86 → 1.00](regress/audit/) | passed 5/5, 2026-12-13 (1 retry) |
| 6 | [verifiers v1 environment (`vf-validate` 15/15 in Docker) + pass@k / pass^k metrics](environments/regress/) | passed 5/5, 2026-12-24 (0 retries) |
| 7 | [baselines: any OpenAI-compatible model as a harness policy, policies × tasks × k samples, pass@1 / pass^k table, difficulty buckets](regress/baselines/) | passed 5/5, 2026-12-28 (2 replacements) |
| 8 | [Hub-ready `regress`: git-pinned dependency so the wheel installs alone, community-format README + scripted `outputs/`, drafted PR and `prime env push` command](environments/regress/PUBLISHING.md) | test: pending |
