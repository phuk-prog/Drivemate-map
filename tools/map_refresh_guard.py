#!/usr/bin/env python3
"""Fail closed on incomplete map shards and bound recovery to one trusted attempt."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess


WORKFLOW = "Daily map refresh (UK region packs + signed catalog)"
WORKFLOW_PATH = ".github/workflows/daily-map-refresh.yml"


def checked_reports(directory, expected, allow_empty=False):
    if (not isinstance(expected, list) or not expected
            or any(type(n) is not int or not 0 <= n < 16 for n in expected)
            or len(set(expected)) != len(expected)):
        raise ValueError("Invalid planned shard list")
    wanted = {f"shard-{n:02d}.json" for n in expected}
    files = {p.name: p for p in directory.glob("shard-*.json")}
    if files.keys() != wanted:
        raise ValueError(f"Incomplete or unexpected shard set: expected {sorted(wanted)}, got {sorted(files)}")
    count = 0
    for name, path in sorted(files.items()):
        item = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(item, dict)
                or any(not isinstance(item.get(k), list) for k in ("entries", "failures", "noRoads"))):
            raise ValueError(f"Invalid report: {name}")
        if "complete" in item and item["complete"] is not True:
            raise ValueError(f"{name}: checkpoint is not a complete shard report")
        if item["failures"]:
            raise ValueError(f"{name}: {len(item['failures'])} cells failed")
        if not item["entries"] and not item["noRoads"]:
            raise ValueError(f"{name}: no reported cells")
        count += len(item["entries"])
    if count == 0 and not allow_empty:
        raise ValueError("No packs built across all planned shards")
    return count


def trusted_failure(event, repository):
    run = event.get("workflow_run") or {}
    origin = run.get("head_repository") or {}
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository or "")
            or event.get("action") != "completed"
            or run.get("status") != "completed" or run.get("conclusion") != "failure"
            or run.get("name") != WORKFLOW or run.get("path") != WORKFLOW_PATH
            or run.get("event") not in ("schedule", "workflow_dispatch")
            or run.get("head_branch") != "main" or origin.get("full_name") != repository
            or not re.fullmatch(r"[0-9a-f]{40}", run.get("head_sha") or "")
            or type(run.get("id")) is not int or run["id"] <= 0
            or type(run.get("run_attempt")) is not int or run["run_attempt"] < 1):
        return None
    return run


def only_shard_failures(jobs):
    failed = [j for j in jobs if j.get("conclusion") not in ("success", "skipped", "neutral")]
    return bool(failed) and all(
        j.get("conclusion") == "failure"
        and re.fullmatch(r"packs \((?:[0-9]|1[0-5])\)", j.get("name") or "")
        for j in failed
    )


def gh_json(url):
    return json.loads(subprocess.run(["gh", "api", url], check=True,
                                     capture_output=True, text=True).stdout)


def recover(event, repository, read=gh_json, run_command=subprocess.run):
    run = trusted_failure(event, repository)
    if not run:
        print("Not a completed failed daily-map run from this repository's main branch.")
        return False
    prefix = f"repos/{repository}"
    run_path = f"{prefix}/actions/runs/{run['id']}"
    attempt = run["run_attempt"]
    latest = read(run_path)
    if (latest.get("status") != "completed" or latest.get("conclusion") != "failure"
            or latest.get("run_attempt") != attempt or latest.get("head_sha") != run["head_sha"]):
        print("Run was superseded or is no longer a completed failure.")
        return False
    jobs_data = read(f"{run_path}/attempts/{attempt}/jobs?per_page=100")
    jobs = jobs_data["jobs"]
    if jobs_data["total_count"] != len(jobs) or not only_shard_failures(jobs):
        print("Recovery only retries an exact set of failed pack matrix jobs, not validation or publication.")
        return False
    if attempt != 1:
        print("::warning::Daily map shard retry exhausted. Investigate the failed run manually.")
        return False
    main = read(f"{prefix}/git/ref/heads/main")
    if main["object"]["sha"] != run["head_sha"]:
        print("Failed run no longer matches the repository's main branch.")
        return False
    run_command(["gh", "api", "-X", "POST", f"{run_path}/rerun-failed-jobs"], check=True)
    print("Requested the single allowed retry after the daily refresh completed.")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    shards = sub.add_parser("shards")
    shards.add_argument("directory", type=Path)
    shards.add_argument("expected", type=json.loads)
    shards.add_argument("--allow-empty", action="store_true")
    sub.add_parser("recover")
    args = parser.parse_args()
    if args.command == "shards":
        try:
            count = checked_reports(args.directory, args.expected, args.allow_empty)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(f"Verified planned shard reports for {count} packs.")
    else:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        recover(event, os.environ["GH_REPO"])


if __name__ == "__main__":
    main()
