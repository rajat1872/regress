"""Run `go test` inside a throwaway Docker container.

Turned on with REGRESS_SANDBOX=docker. Grading gets a brand new container per
call that can see exactly one folder, the module under test, read-only. So agent
code that runs during a test can't read the hidden tests, the oracle, other
episodes or the network, and can't leave files behind.

The agent's own test runs during an episode share one container instead
(EpisodeContainer), so each run is a `docker exec`, not a container start.

What counts as whose fault:
  - docker missing, daemon down, image missing      -> infra error, reward None
  - the compile step runs out of its own budget      -> infra error (no agent code runs in it)
  - test code runs past the timeout                  -> task failure (agent's code hung)
  - killed for going over the memory ceiling         -> task failure (see README:
    the ceiling sits far above what any correct fix needs, and treating it as
    infra would let a failing policy turn a 0 into a dropped rollout)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

DEFAULT_IMAGE = "golang:1.26-bookworm"
MEMORY_FLOOR = "512m"      # --memory-reservation: what we ask the host to keep for us
MEMORY_CEILING = "2g"      # --memory: the hard kill line
CPU_CEILING = "2"
MAX_PROCESSES = 256        # stops fork bombs
NOBODY = "65534:65534"     # run as an unprivileged user, never root
KEEPER = "65533:65533"     # the episode container's idle process: a user the agent's code can't signal
CONTAINER_START_GRACE_SECONDS = 15  # container start-up isn't the agent's time
START_TIMEOUT_SECONDS = 300  # starting the episode container may include pulling the image

# Exit codes `docker run` uses for its own failures, not the container's.
DOCKER_FAILED_TO_RUN = {125: "docker could not create the container",
                        126: "command in the image could not be run",
                        127: "command not found in the image"}


def run_go_tests_in_container(module_dir: Path, cache_dir: Path, timeout_seconds: int,
                              packages: list[str] = ("./...",)):
    # Imported here because grade.py imports this module lazily; keeps one GoTestRun type.
    from .grade import (BUILD_OUT_OF_TIME, BUILD_TIMEOUT_SECONDS, KILLED, GoTestRun, build_out_of_time,
                        go_test_steps, module_download_mode, parse_go_test_json, tail)

    docker_binary = shutil.which("docker")
    if docker_binary is None:
        return GoTestRun({}, "", infra_error="docker not found on PATH")

    image = os.environ.get("REGRESS_IMAGE", DEFAULT_IMAGE)
    memory_ceiling = os.environ.get("REGRESS_MEMORY_CEILING", MEMORY_CEILING)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.chmod(0o777)  # the container's user (nobody) must be able to write its build cache
    container_name = f"regress-{uuid.uuid4().hex[:12]}"

    # The test step keeps the budget a run always had (the task's timeout plus the start grace).
    budget = timeout_seconds + CONTAINER_START_GRACE_SECONDS
    command = [
        docker_binary, "run", "--name", container_name, *hardening_flags(memory_ceiling, cache_dir),
        "-v", f"{module_dir.resolve()}:/workspace:ro", "-w", "/workspace",
        "-e", f"GOFLAGS={module_download_mode(module_dir)}",
        image, "sh", "-c", go_test_steps(packages, budget),
    ]

    try:
        try:
            completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                       timeout=BUILD_TIMEOUT_SECONDS + budget + CONTAINER_START_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            # Killing the docker client doesn't stop the container; the finally block does.
            return GoTestRun({}, f"timed out after {timeout_seconds}s; container killed")
        except OSError as error:
            return GoTestRun({}, "", infra_error=f"could not start docker: {error}")

        output = completed.stdout
        if completed.returncode in DOCKER_FAILED_TO_RUN:
            return GoTestRun({}, tail(output), infra_error=f"{DOCKER_FAILED_TO_RUN[completed.returncode]}: "
                                                          f"{tail(output, max_lines=3)}")
        if _was_oom_killed(docker_binary, container_name):
            return GoTestRun({}, f"killed: went over the {memory_ceiling} memory ceiling\n" + tail(output))
        if completed.returncode == BUILD_OUT_OF_TIME:
            return GoTestRun({}, tail(output), infra_error=build_out_of_time())
        if completed.returncode == KILLED:
            return GoTestRun({}, f"timed out after {timeout_seconds}s; container killed\n" + tail(output))
        return GoTestRun(parse_go_test_json(output), tail(output), output=output)
    finally:
        # Removes the container whatever happened, and kills it if it's still running.
        subprocess.run([docker_binary, "rm", "-f", container_name], capture_output=True)


def hardening_flags(memory_ceiling: str, cache_dir: Path, user: str = NOBODY) -> list[str]:
    """The Day 4 limits, shared by the per-grade container and the per-episode one."""
    return [
        "--network", "none",
        "--read-only", "--tmpfs", "/tmp:rw,exec,size=512m",
        "--memory", memory_ceiling, "--memory-swap", memory_ceiling,
        "--memory-reservation", MEMORY_FLOOR,
        "--cpus", CPU_CEILING, "--pids-limit", str(MAX_PROCESSES),
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", user,
        "-v", f"{cache_dir.resolve()}:/cache",
        "-e", "HOME=/tmp", "-e", "GOCACHE=/cache", "-e", "GOPATH=/tmp/gopath",
        "-e", "GOPROXY=off", "-e", "GOTOOLCHAIN=local", "-e", "CGO_ENABLED=0",
    ]


class EpisodeContainer:
    """One container for an episode's visible-test runs: each run is a `docker exec` into it.

    Starting a container per run cost about 0.4 s of a 0.8 s run on Docker Desktop. The limits
    are the same as run_go_tests_in_container's. Grading never uses this container: it always
    gets a fresh one, so the hidden tests never enter a container the agent's code ran in.
    """

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.runs_dir: Path | None = None   # each run's module copy; mounted read-only at /runs
        self.name: str | None = None
        self.memory_ceiling = MEMORY_CEILING

    def run_go_tests(self, workspace: Path, timeout_seconds: int, packages: list[str] = ("./...",)):
        from .grade import machine_slot

        # Waiting for a slot isn't the agent's time: the budgets start once the slot is held.
        with machine_slot():
            return self._run_go_tests(workspace, timeout_seconds, packages)

    def _run_go_tests(self, workspace: Path, timeout_seconds: int, packages: list[str]):
        from .grade import (BUILD_OUT_OF_TIME, BUILD_TIMEOUT_SECONDS, KILLED, GoTestRun, build_out_of_time,
                            go_test_steps, module_download_mode, parse_go_test_json, tail)

        docker_binary = shutil.which("docker")
        if docker_binary is None:
            return GoTestRun({}, "", infra_error="docker not found on PATH")
        if self.name is None and (error := self._start(docker_binary)):
            return GoTestRun({}, "", infra_error=f"could not start the episode container: {error}")

        # A fresh copy per run, so a run can't leave files behind for the next one.
        run_id = uuid.uuid4().hex[:8]
        module_copy = self.runs_dir / run_id
        shutil.copytree(workspace, module_copy)
        # The same budget a per-run container had (the task's timeout plus the start grace), so scores stay comparable.
        budget = timeout_seconds + CONTAINER_START_GRACE_SECONDS
        # Runs as nobody. `kill -9 -1` then kills everything nobody started (a process the agent's code
        # left running, say), but not the idle process, which belongs to KEEPER.
        script = f"( {go_test_steps(packages, budget)} ); status=$?; kill -9 -1 2>/dev/null; exit $status"
        command = [docker_binary, "exec", "--user", NOBODY, "-w", f"/runs/{run_id}",
                   "-e", f"GOFLAGS={module_download_mode(module_copy)}", self.name, "sh", "-c", script]
        try:
            completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                       timeout=BUILD_TIMEOUT_SECONDS + budget + CONTAINER_START_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            self.close()
            return GoTestRun({}, f"timed out after {timeout_seconds}s; container killed")
        except OSError as error:
            return GoTestRun({}, "", infra_error=f"could not run docker: {error}")
        finally:
            shutil.rmtree(module_copy, ignore_errors=True)

        output = completed.stdout
        if completed.returncode in DOCKER_FAILED_TO_RUN:
            self.close()
            return GoTestRun({}, tail(output), infra_error=f"{DOCKER_FAILED_TO_RUN[completed.returncode]}: "
                                                          f"{tail(output, max_lines=3)}")
        if completed.returncode == BUILD_OUT_OF_TIME:
            out_of_memory = self._oom_killed(docker_binary)
            self.close()
            if out_of_memory:
                return GoTestRun({}, f"killed: went over the {self.memory_ceiling} memory ceiling\n" + tail(output))
            return GoTestRun({}, tail(output), infra_error=build_out_of_time())
        if completed.returncode == KILLED or "signal: killed" in output:
            out_of_memory = self._oom_killed(docker_binary)
            self.close()  # whatever was killed, the next run starts from a clean container
            if out_of_memory:
                return GoTestRun({}, f"killed: went over the {self.memory_ceiling} memory ceiling\n" + tail(output))
            if completed.returncode == KILLED:
                return GoTestRun({}, f"timed out after {timeout_seconds}s; container killed\n" + tail(output))
        return GoTestRun(parse_go_test_json(output), tail(output), output=output)

    def close(self) -> None:
        docker_binary = shutil.which("docker")
        if self.name is not None and docker_binary is not None:
            subprocess.run([docker_binary, "rm", "-f", self.name], capture_output=True)
        self.name = None
        if self.runs_dir is not None:
            shutil.rmtree(self.runs_dir, ignore_errors=True)
            self.runs_dir = None

    def _start(self, docker_binary: str) -> str:
        """Start the container. Returns an error message, or "" once it's running."""
        from .grade import tail

        self.name = f"regress-episode-{uuid.uuid4().hex[:12]}"
        self.memory_ceiling = os.environ.get("REGRESS_MEMORY_CEILING", MEMORY_CEILING)
        self.runs_dir = Path(tempfile.mkdtemp(prefix="visible_test_runs_"))
        self.runs_dir.chmod(0o755)  # the container's user (nobody) must be able to read the copies
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.chmod(0o777)
        image = os.environ.get("REGRESS_IMAGE", DEFAULT_IMAGE)
        try:
            started = subprocess.run(
                [docker_binary, "run", "-d", "--init", "--name", self.name,
                 *hardening_flags(self.memory_ceiling, self.cache_dir, user=KEEPER),
                 "-v", f"{self.runs_dir.resolve()}:/runs:ro", image, "sleep", "infinity"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=START_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            self.close()
            return f"docker did not start it within {START_TIMEOUT_SECONDS}s"
        if started.returncode != 0:
            self.close()
            return tail(started.stdout, max_lines=3)
        return ""

    def _oom_killed(self, docker_binary: str) -> bool:
        # The container's cgroup counts OOM kills (cgroup v2 file, then v1); if it's gone, ask docker.
        events = subprocess.run(
            [docker_binary, "exec", self.name, "sh", "-c",
             "cat /sys/fs/cgroup/memory.events /sys/fs/cgroup/memory/memory.oom_control 2>/dev/null"],
            capture_output=True, text=True)
        counts = [int(line.split()[1]) for line in events.stdout.splitlines() if line.startswith("oom_kill ")]
        return sum(counts) > 0 if counts else _was_oom_killed(docker_binary, self.name)


def _was_oom_killed(docker_binary: str, container_name: str) -> bool:
    inspect = subprocess.run([docker_binary, "inspect", "-f", "{{.State.OOMKilled}}", container_name],
                             capture_output=True, text=True)
    return inspect.stdout.strip() == "true"
