"""Baselines: difficulty buckets, the report, and a model policy talking to a fake chat API."""

import json
import random
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

if __name__ == "__main__":
    # The editor's Run button runs this file as a plain script; tests only work under pytest.
    raise SystemExit(pytest.main([__file__, "-v"]))

from regress.baselines.chat_model_policy import ChatModelPolicy, ModelCallError
from regress.baselines.run_baselines import (build_report, difficulty_bucket, make_baseline_policy, read_rows,
                                                   render_markdown, run)
from regress.harness.policies import NoOpPolicy, ReplayKnownFixPolicy
from regress.harness.run_episode import find_task
from regress.harness.trajectory import read_trajectory, run_episode


def test_difficulty_buckets_at_the_edges():
    assert difficulty_bucket(0.0) == "unsolved"
    assert difficulty_bucket(1 / 8) == "hard"
    assert difficulty_bucket(1 / 3) == "hard"
    assert difficulty_bucket(0.5) == "medium"
    assert difficulty_bucket(2 / 3) == "easy"
    assert difficulty_bucket(7 / 8) == "easy"
    assert difficulty_bucket(1.0) == "always solved"


def test_report_numbers_and_buckets_come_from_model_rows_only():
    rows = (
        # model:a solves task_x 3/4, task_y 0/4, and one API failure that must be dropped
        [{"policy": "model:a", "task_id": "task_x", "sample": i, "reward": r, "steps": 6}
         for i, r in enumerate([1.0, 1.0, 1.0, 0.0])]
        + [{"policy": "model:a", "task_id": "task_y", "sample": i, "reward": 0.0, "steps": 20} for i in range(4)]
        + [{"policy": "model:a", "task_id": "task_y", "sample": 4, "reward": None, "steps": None}]
        # a scripted policy that always passes: it must NOT move task_y out of "unsolved"
        + [{"policy": "replay_known_fix", "task_id": t, "sample": 0, "reward": 1.0, "steps": 7}
           for t in ("task_x", "task_y")]
    )
    report = build_report(rows)

    model = report["policies"]["model:a"]
    assert model["dropped"] == 1 and model["k"] == 4
    assert model["metrics"]["pass@1"] == pytest.approx((3 / 4 + 0) / 2)
    assert model["metrics"]["pass^4"] == pytest.approx((0 + 0) / 2)      # task_x failed once, so not all 4
    assert model["metrics"]["pass@4"] == pytest.approx((1 + 0) / 2)
    assert report["buckets"]["easy"] == ["task_x"]
    assert report["buckets"]["unsolved"] == ["task_y"]
    assert "| unsolved | 1 | task_y |" in render_markdown(report)


def test_report_scores_topped_up_tasks_on_their_first_tries_only():
    # task_x passed its first 4, so the top-up ran 4 more that failed; task_y was mixed and got no top-up.
    rows = ([{"policy": "model:a", "task_id": "task_x", "sample": i, "reward": float(i < 4), "steps": 5}
             for i in range(8)]
            + [{"policy": "model:a", "task_id": "task_y", "sample": i, "reward": float(i < 2), "steps": 5}
               for i in range(4)])
    report = build_report(rows)
    model = report["policies"]["model:a"]
    assert model["k"] == 4
    assert model["metrics"]["pass@1"] == pytest.approx((4 / 4 + 2 / 4) / 2)   # all 8 would give 0.5
    assert report["per_task"]["task_x"]["model:a"] == (4, 8)                 # difficulty still uses every try


def test_report_without_model_rows_says_so():
    rows = [{"policy": "noop", "task_id": "task_x", "sample": 0, "reward": 0.0, "steps": 1}]
    assert "No `model:` rollouts yet" in render_markdown(build_report(rows))


# ---------------------------------------------------------------- fake chat API

class FakeChatServer:
    """Answers /chat/completions from a script, or with an HTTP error, and records every request."""

    def __init__(self, replies=None, status=200, failures=None):
        # failures=None: every request gets `status`; failures=n: only the first n do, then replies.
        self.replies, self.status, self.failures, self.requests = list(replies or []), status, failures, []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                server.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                if server.status != 200 and (server.failures is None or len(server.requests) <= server.failures):
                    self.send_response(server.status)
                    self.end_headers()
                    return
                reply = server.replies.pop(0)
                payload = json.dumps({"choices": [{"message": {"role": "assistant", "content": reply}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_model_policy_drives_a_real_episode_to_pass(tmp_path):
    task_dir = find_task("lru_cache")
    # The "model" replies with the known-fix script, so the whole path is real except the model.
    server = FakeChatServer(replies=ReplayKnownFixPolicy(task_dir).script)
    try:
        # A slash in the id, like every OpenRouter model, must not break the trajectory file name.
        policy = ChatModelPolicy("vendor/fake-model", server.base_url, "test-key")
        summary = run_episode(task_dir, policy, tmp_path)
    finally:
        server.close()

    assert summary.reward == 1.0 and summary.policy == "model:vendor/fake-model"
    first, last = server.requests[0], server.requests[-1]
    assert first["path"] == "/v1/chat/completions" and first["auth"] == "Bearer test-key"
    assert first["body"]["messages"][0]["role"] == "system"
    # Every turn resends the whole conversation: system + (observation, reply) pairs + the new observation.
    assert len(last["body"]["messages"]) == 1 + 2 * (len(server.requests) - 1) + 1


def test_api_failures_are_retried_then_dropped_not_scored_zero(tmp_path):
    server = FakeChatServer(status=503)
    sleeps = []
    try:
        def make_failing_policy(spec, task_dir, rng):
            return ChatModelPolicy("fake-model", server.base_url, "test-key", max_retries=2, sleep=sleeps.append)

        out_path = tmp_path / "rollouts.jsonl"
        rows = run(["model:fake-model"], [find_task("lru_cache")], 1, out_path, make_policy=make_failing_policy)
    finally:
        server.close()

    assert len(server.requests) == 3 and sleeps == [1, 2]       # 1 try + 2 retries, exponential backoff
    assert rows[0]["reward"] is None and rows[0]["outcome"] == "MODEL_ERROR"
    assert read_rows(out_path) == rows


def test_run_resumes_instead_of_repeating(tmp_path):
    out_path = tmp_path / "rollouts.jsonl"
    first = run(["noop"], [find_task("lru_cache")], 1, out_path)
    second = run(["noop"], [find_task("lru_cache")], 1, out_path)
    assert len(first) == 1 and second == [] and len(read_rows(out_path)) == 1


def test_model_policy_uses_the_saved_openrouter_key_unless_baseline_vars_are_set(tmp_path):
    key_file = tmp_path / ".env"
    key_file.write_text("OTHER=1\nOPENROUTER_API_KEY=saved-key\n")
    rng = random.Random(0)

    policy = make_baseline_policy("model:z-ai/m:free", tmp_path, rng, environment={}, key_files=[key_file])
    assert (policy.model, policy.endpoint, policy.api_key) == (
        "z-ai/m:free", "https://openrouter.ai/api/v1/chat/completions", "saved-key")

    # Explicit BASELINE_* still wins, so Ollama and other providers keep working.
    local = {"BASELINE_BASE_URL": "http://localhost:11434/v1", "BASELINE_API_KEY": "x"}
    policy = make_baseline_policy("model:m", tmp_path, rng, environment=local, key_files=[key_file])
    assert policy.endpoint == "http://localhost:11434/v1/chat/completions"

    with pytest.raises(SystemExit):
        make_baseline_policy("model:m", tmp_path, rng, environment={}, key_files=[tmp_path / "missing"])


def test_rate_limits_are_waited_out_when_patience_is_set():
    server = FakeChatServer(replies=["Thought: t\nAction: submit\nArgs: {}"], status=429, failures=3)
    sleeps = []
    try:
        policy = ChatModelPolicy("m", server.base_url, "k", max_retries=0, rate_limit_patience_seconds=1200,
                                 sleep=sleeps.append)
        reply = policy.act("observation")
    finally:
        server.close()
    assert reply.endswith("Args: {}") and len(server.requests) == 4 and sleeps == [60, 120, 240]


def test_an_api_error_stops_the_pass_and_the_next_pass_retries_it(tmp_path):
    server = FakeChatServer(status=503)
    tasks = [find_task("lru_cache"), find_task("merge_intervals")]
    out_path = tmp_path / "rollouts.jsonl"
    try:
        first = run(["model:m"], tasks, 1, out_path,
                    make_policy=lambda spec, task_dir, rng: ChatModelPolicy("m", server.base_url, "k", max_retries=0))
    finally:
        server.close()
    # One failure stops the pass, so a dead provider costs one request, not one per rollout.
    assert [row["outcome"] for row in first] == ["MODEL_ERROR"] and len(server.requests) == 1

    run(["model:m"], tasks, 1, out_path, make_policy=lambda spec, task_dir, rng: NoOpPolicy())
    # The failed rollout was redone and its newer row replaces the MODEL_ERROR one.
    assert [(row["task_id"], row["outcome"]) for row in read_rows(out_path)] == [
        ("lru_cache", "FAIL"), ("merge_intervals", "FAIL")]


def test_each_rollout_keeps_its_trajectory_gzipped_next_to_the_rollouts(tmp_path):
    out_path = tmp_path / "rollouts.jsonl"
    [row] = run(["replay_known_fix"], [find_task("lru_cache")], 1, out_path)
    saved = tmp_path / row["trajectory"]
    assert saved.name == "lru_cache__sample0.jsonl.gz" and saved.exists()
    records = read_trajectory(saved)
    assert records[0]["type"] == "episode_start" and records[-1]["outcome"] == "PASS"
    # The raw reply is kept so a parse error can be read back exactly as the model wrote it.
    assert all(record["model_output"] for record in records if record["type"] == "step")
