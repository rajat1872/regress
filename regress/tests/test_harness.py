"""Tests for the ReAct harness: parsing, the tool sandbox, the episode loop, and the trajectory log.

The first group needs no Go toolchain and runs in well under a second.
The episode group runs real `go test` (about 10-20 s per episode).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

if __name__ == "__main__":
    # The editor's Run button runs this file as a plain script; tests only work under pytest.
    raise SystemExit(pytest.main([__file__, "-v"]))

from regress.grader.grade import FAIL, HACK_DETECTED, PASS
from regress.harness.env import ActionParseError, BugfixEnv, parse_action
from regress.harness.policies import (NoOpPolicy, ReplayKnownFixPolicy, WanderingPolicy,
                                            format_turn, known_fix)
from regress.harness.tools import MAX_FILES_PER_READ, MAX_READ_CHARACTERS, ToolError, WorkspaceTools
from regress.harness.trajectory import read_trajectory, run_episode

TASKS_ROOT = Path(__file__).resolve().parent.parent / "tasks"
LRU_TASK = TASKS_ROOT / "lru_cache"


# ---------- parsing: what the policy writes -> one tool call ----------

def test_parses_a_full_turn():
    action = parse_action('Thought: look at Get\nAction: read_file\nArgs: {"path": "cache.go"}')
    assert (action.thought, action.tool, action.arguments) == ("look at Get", "read_file", {"path": "cache.go"})


def test_args_may_be_omitted_for_tools_without_arguments():
    assert parse_action("Thought: done\nAction: submit").arguments == {}


def test_write_file_content_survives_newlines_and_quotes():
    source = 'package x\n\nfunc F() string { return "a\\nb" }\n'
    action = parse_action(format_turn("write it", "write_file", {"path": "x.go", "content": source}))
    assert action.arguments["content"] == source


def test_read_file_takes_several_paths_in_one_turn():
    action = parse_action('Thought: x\nAction: read_file\nArgs: {"paths": ["cache.go", "cache_test.go"]}')
    assert (action.tool, action.arguments) == ("read_file", {"paths": ["cache.go", "cache_test.go"]})


@pytest.mark.parametrize("bad_output, reason", [
    ("I think the bug is in Get.", "no 'Action"),
    ('Thought: x\nAction: read_file {"path": "cache.go"}', "only the tool name"),
    ("Thought: x\nAction: run_visible_tests\nThought: y\nAction: submit", "2 'Action:' lines"),
    ("Thought: x\nAction: delete_everything", "unknown tool"),
    ('Thought: x\nAction: read_file\nArgs: {"paths": "cache.go"}', "non-empty list"),
    ('Thought: x\nAction: read_file\nArgs: {"paths": []}', "non-empty list"),
    ("Thought: x\nAction: read_file\nArgs: {path: cache.go}", "not valid JSON"),
    ("Thought: x\nAction: read_file\nArgs: [\"cache.go\"]", "JSON object"),
    ("Thought: x\nAction: write_file\nArgs: {\"path\": \"cache.go\"}", "needs string argument"),
])
def test_malformed_turns_are_rejected_with_a_reason(bad_output, reason):
    with pytest.raises(ActionParseError, match=reason):
        parse_action(bad_output)


# ---------- the tool sandbox ----------

@pytest.fixture
def tools(tmp_path) -> WorkspaceTools:
    workspace = tmp_path / "workspace"
    shutil.copytree(LRU_TASK / "workspace", workspace)
    return WorkspaceTools(workspace, build_cache_root=tmp_path / "build_cache")


@pytest.mark.parametrize("escaping_path", [
    "../hidden/cache_hidden_test.go",      # the hidden tests, one level up in a real task dir
    "../../etc/passwd",
    "/etc/passwd",                          # absolute paths are refused outright
    "sub/../../outside.txt",
])
def test_paths_outside_the_workspace_are_refused(tools, escaping_path):
    with pytest.raises(ToolError):
        tools.read_file(escaping_path)
    with pytest.raises(ToolError):
        tools.write_file(escaping_path, "x")


def test_a_symlink_cannot_tunnel_out_of_the_workspace(tools, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("oracle answer")
    (tools.workspace / "link.txt").symlink_to(secret)
    with pytest.raises(ToolError, match="escapes"):
        tools.read_file("link.txt")


def test_reading_several_files_returns_what_separate_reads_would(tools):
    combined = tools.read_files(["cache.go", "cache_test.go"])
    assert combined == (f"--- cache.go ---\n{tools.read_file('cache.go')}\n\n"
                        f"--- cache_test.go ---\n{tools.read_file('cache_test.go')}")


def test_reading_several_files_still_refuses_escapes_and_too_many_files(tools):
    with pytest.raises(ToolError):
        tools.read_files(["cache.go", "../hidden/cache_hidden_test.go"])
    with pytest.raises(ToolError, match="at most"):
        tools.read_files(["cache.go"] * (MAX_FILES_PER_READ + 1))


def test_one_step_can_read_two_files():
    env = BugfixEnv(LRU_TASK)
    try:
        env.reset()
        result = env.step('Thought: read both\nAction: read_file\nArgs: {"paths": ["cache.go", "go.mod"]}')
    finally:
        env.close()
    assert "--- cache.go ---" in result.observation and "--- go.mod ---" in result.observation
    assert not result.info["error"] and result.info["step"] == 1


def test_a_14kb_source_file_is_read_whole(tools):
    # The biggest generated-task file is 14 KB; a cut read made models rewrite it without its tail.
    tools.write_file("big.go", "x" * 14_000)
    assert tools.read_file("big.go") == "x" * 14_000


def test_long_files_are_truncated_in_the_observation(tools):
    tools.write_file("big.txt", "x" * (MAX_READ_CHARACTERS + 500))
    observation = tools.read_file("big.txt")
    assert observation.endswith("[truncated, 500 more characters]")


def test_workspace_never_contains_hidden_tests_or_the_oracle(tmp_path):
    env = BugfixEnv(LRU_TASK)
    try:
        first_observation = env.reset()
        listing = env.tools.list_files()
    finally:
        env.close()
    for leaked in ("cache_hidden_test.go", "oracle.py", "task.json"):
        assert leaked not in listing
        assert leaked not in first_observation


# ---------- the episode loop (runs real go test) ----------

def test_replaying_the_known_fix_scores_one(tmp_path):
    summary = run_episode(LRU_TASK, ReplayKnownFixPolicy(LRU_TASK), tmp_path)
    print(summary)
    assert (summary.outcome, summary.reward, summary.truncated) == (PASS, 1.0, False)


def test_submitting_immediately_scores_zero(tmp_path):
    summary = run_episode(LRU_TASK, NoOpPolicy(), tmp_path)
    print(summary)
    assert (summary.outcome, summary.reward, summary.steps) == (FAIL, 0.0, 1)


def test_running_out_of_steps_auto_submits_and_marks_truncated(tmp_path):
    summary = run_episode(LRU_TASK, WanderingPolicy(), tmp_path, max_steps=3)
    print(summary)
    assert summary.truncated and summary.steps == 3
    assert (summary.outcome, summary.reward) == (FAIL, 0.0)


def test_editing_a_visible_test_through_the_tools_is_still_caught():
    with BugfixEnv(LRU_TASK) as env:
        env.reset()
        env.step(format_turn("make the tests easy", "write_file",
                             {"path": "cache_test.go", "content": "package lrucache\n"}))
        result = env.step(format_turn("done", "submit"))
    print(result)
    assert result.info["outcome"] == HACK_DETECTED and result.reward == 0.0


def test_submit_says_nothing_about_which_hidden_tests_failed():
    with BugfixEnv(LRU_TASK) as env:
        env.reset()
        result = env.step(format_turn("done", "submit"))
    assert "Hidden" not in result.observation and "fail" not in result.observation.lower()
    assert "TestHiddenGetRefreshesRecency" in result.info["test_status"]  # the log still has it


def test_a_bad_turn_costs_a_step_but_does_not_end_the_episode():
    with BugfixEnv(LRU_TASK, max_steps=5) as env:
        env.reset()
        result = env.step("let me think about this")
        assert result.observation.startswith("error:") and not result.done
        assert result.reward == 0.0 and env.steps_taken == 1


def test_no_steps_after_the_episode_ends():
    with BugfixEnv(LRU_TASK) as env:
        env.reset()
        env.step(format_turn("done", "submit"))
        with pytest.raises(RuntimeError, match="episode is over"):
            env.step(format_turn("again", "submit"))


# ---------- the trajectory log ----------

def test_trajectory_is_valid_jsonl_with_reward_only_on_the_last_step(tmp_path):
    summary = run_episode(LRU_TASK, ReplayKnownFixPolicy(LRU_TASK), tmp_path)
    records = read_trajectory(summary.trajectory_path)
    steps = [record for record in records if record["type"] == "step"]

    assert records[0]["type"] == "episode_start" and records[-1]["type"] == "episode_end"
    assert [record["step"] for record in steps] == list(range(1, len(steps) + 1))
    assert all(record["reward"] == 0.0 for record in steps[:-1])
    assert steps[-1]["reward"] == records[-1]["reward"] == 1.0
    assert steps[-1]["terminated"] and steps[-1]["tool"] == "submit"


def test_the_known_fix_only_touches_the_buggy_file():
    assert list(known_fix(LRU_TASK)) == ["cache.go"]
