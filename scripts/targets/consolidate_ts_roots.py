"""Consolidate Tangshan root comments and link a pinned reply batch to root discussions."""

import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from opinion_morality import ts_replies, ts_roots
from opinion_morality.workspace import initialize, plan, sha256, verify_sources

ROOT = Path(__file__).resolve().parents[2]


def git(*args: str) -> str | None:
    proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    return None if proc.returncode else proc.stdout.decode("utf-8", errors="replace").strip()


def check_inputs(reply_run_id: str) -> tuple[Path, dict[str, str]]:
    verify_sources(ROOT)
    prior = plan(ROOT, "ts", reply_run_id)
    manifest = prior["00_prepare"] / "reply_deduplication.json"
    replies = prior["interim"] / "replies.parquet"
    mapping = prior["interim"] / "reply_sources.parquet"
    info = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
    hashes = {p: sha256(ROOT / p) for p, _ in (ts_replies.PRIMARY, ts_replies.REFERENCE)}
    outputs = {p.as_posix(): sha256(ROOT / p) for p in (replies, mapping)}
    if (
        info["status"] != "verified"
        or info["settings"]["event"] != "ts"
        or info["settings"]["run_id"] != reply_run_id
        or info["inputs"] != hashes
        or info["outputs_sha256"] != outputs
    ):
        raise ValueError("Reply batch status, version or hash mismatch")
    return ROOT / replies, {**hashes, **outputs, manifest.as_posix(): sha256(ROOT / manifest)}


def run(run_id: str, reply_run_id: str) -> None:
    started = datetime.now(UTC)
    start, cpu = time.perf_counter(), time.process_time()
    replies, hashes = check_inputs(reply_run_id)
    paths = initialize(ROOT, "ts", run_id)
    stage = ROOT / paths["00_prepare"]
    output = ROOT / paths["interim"]
    log = ROOT / paths["logs"] / "root_consolidation.json"
    config = ROOT / paths["config"]
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["input"]["selection"] = {
        "scope": "root_comments",
        "key": ts_roots.KEY,
        "root_fields": ts_roots.ROOT_FIELDS,
        "primary": ts_replies.PRIMARY,
        "reference": ts_replies.REFERENCE,
        "representative": "first_primary_row",
        "reply_run_id": reply_run_id,
    }
    settings["input"]["relation_rules"] = "same_root_discussion_only"
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    meta: dict[str, Any] = {
        "command": f"uv run --locked python {Path(__file__).relative_to(ROOT).as_posix()} "
        f"--run-id {run_id} --reply-run-id {reply_run_id}",
        "settings": settings,
        "inputs": hashes,
        "started_utc": started.isoformat(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "packages": {pkg: version(pkg) for pkg in ("openpyxl", "pyarrow")},
        "git_head": git("rev-parse", "HEAD"),
        "git_status": git("-c", "core.quotePath=false", "status", "--short"),
        "code_sha256": {
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(ts_replies.__file__),
                Path(ts_roots.__file__),
                ROOT / "uv.lock",
                config,
            )
        },
        "seed": None,
        "api_calls": 0,
        "status": "running",
    }
    log.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        counts = ts_roots.export(ROOT, output, replies)
        counts["verified_sources"] = ts_roots.verify(ROOT, output, replies)
        if check_inputs(reply_run_id)[1] != hashes:
            raise ValueError("Inputs changed during root consolidation")
        meta["counts"] = counts
        meta["outputs_sha256"] = {
            p.relative_to(ROOT).as_posix(): sha256(p) for p in sorted(output.glob("*.parquet"))
        }
        meta["status"] = "verified"
    except Exception as exc:
        meta.update(status="failed", error_type=type(exc).__name__)
        raise
    finally:
        meta.update(
            ended_utc=datetime.now(UTC).isoformat(),
            elapsed_seconds=round(time.perf_counter() - start, 3),
            cpu_seconds=round(time.process_time() - cpu, 3),
        )
        log.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    with (stage / "root_consolidation.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--reply-run-id", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id, args.reply_run_id)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
