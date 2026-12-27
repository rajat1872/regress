"""Download the Go instances of Multi-SWE-bench and choose a small subset to turn into tasks.

Run from the repo root, on a machine that can reach huggingface.co:

    python scripts/fetch_multi_swe_bench_go.py

It downloads only the three Go files (about 172 MB, mostly cli/cli) and writes, both git-ignored:

    go_bugfix_gym/real_world/data/multi_swe_bench_go.jsonl   every Go instance, unchanged
    go_bugfix_gym/real_world/data/subset.jsonl               the chosen subset, smallest first

Then build the tasks and prove each one (oracle 1.0, untouched 0.0, no network):

    GO_BUGFIX_SANDBOX=docker python -m go_bugfix_gym.real_world.convert \\
        go_bugfix_gym/real_world/data/subset.jsonl --check

Standard library only. Set HF_TOKEN if Hugging Face asks for a login.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# Run as a plain script from scripts/, so the repo root isn't on the import path by default.
sys.path.insert(0, str(REPO_ROOT))

from go_bugfix_gym.real_world.convert import (  # noqa: E402
    changed_line_count, choose_subset, task_id_for, patched_test_package_dirs, must_pass_tests,
    unsupported_reasons,
)

DATASET_FILE_URL = "https://huggingface.co/datasets/ByteDance-Seed/Multi-SWE-bench/resolve/main/go/{file_name}"
GO_FILES = ["cli__cli_dataset.jsonl", "grpc__grpc-go_dataset.jsonl", "zeromicro__go-zero_dataset.jsonl"]
EXPECTED_GO_INSTANCES = 428  # 397 cli/cli + 16 grpc/grpc-go + 15 zeromicro/go-zero (paper, Table 1)
DATA_DIR = REPO_ROOT / "go_bugfix_gym" / "real_world" / "data"


def download_go_instances(output_path: Path) -> int:
    """Stream every Go file line by line into one JSONL. Returns the instance count."""
    headers = {"User-Agent": "rl-environments-fetch"}
    if os.environ.get("HF_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['HF_TOKEN']}"
    partial_path = output_path.with_suffix(".partial")
    instance_count = 0
    with partial_path.open("wb") as output_file:
        for file_name in GO_FILES:
            request = urllib.request.Request(DATASET_FILE_URL.format(file_name=file_name), headers=headers)
            print(f"downloading {file_name} ...", flush=True)
            with urllib.request.urlopen(request, timeout=120) as response:
                for line in response:
                    if not line.strip():
                        continue
                    instance = json.loads(line)  # fail loudly on a truncated download
                    assert instance.get("org") and instance.get("repo") and instance.get("number"), file_name
                    output_file.write(line.rstrip(b"\n") + b"\n")
                    instance_count += 1
    partial_path.replace(output_path)
    return instance_count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--subset-size", type=int, default=20)
    parser.add_argument("--skip-download", action="store_true", help="reuse multi_swe_bench_go.jsonl")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    all_go_path = DATA_DIR / "multi_swe_bench_go.jsonl"
    if not args.skip_download:
        instance_count = download_go_instances(all_go_path)
        note = "" if instance_count == EXPECTED_GO_INSTANCES else f" (expected {EXPECTED_GO_INSTANCES}: dataset changed?)"
        print(f"{instance_count} Go instances -> {all_go_path}{note}")

    instances = [json.loads(line) for line in all_go_path.read_text().splitlines() if line.strip()]
    usable = [instance for instance in instances if not unsupported_reasons(instance)]
    print(f"{len(usable)} of {len(instances)} can be graded offline from their base commit")

    subset = choose_subset(instances, size=args.subset_size)
    subset_path = DATA_DIR / "subset.jsonl"
    subset_path.write_text("".join(json.dumps(instance) + "\n" for instance in subset))
    print(f"\n{'instance':36} {'test packages':>13} {'fix lines':>9} {'required tests':>14}")
    for instance in subset:
        print(f"{task_id_for(instance):36} {len(patched_test_package_dirs(instance['test_patch'])):>13} "
              f"{changed_line_count(instance['fix_patch']):>9} {len(must_pass_tests(instance)):>14}")
    print(f"\n{len(subset)} instances -> {subset_path}")


if __name__ == "__main__":
    main()
