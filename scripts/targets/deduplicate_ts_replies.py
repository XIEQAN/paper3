"""Create a fresh local batch for the confirmed Tangshan reply-only rule."""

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

from opinion_morality import ts_replies
from opinion_morality.workspace import initialize, sha256, verify_sources

ROOT = Path(__file__).resolve().parents[2]


def git(*args: str) -> str | None:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    return (
        result.stdout.decode("utf-8", errors="replace").strip() if not result.returncode else None
    )


def run(run_id: str) -> None:
    started_utc = datetime.now(UTC).isoformat()
    start = time.perf_counter()
    cpu = time.process_time()
    verify_sources(ROOT)
    paths = initialize(ROOT, "ts", run_id)
    output = ROOT / paths["interim"]
    stage = ROOT / paths["00_prepare"]
    log = ROOT / paths["logs"] / "deduplication.json"
    config = ROOT / paths["config"]
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["input"]["selection"] = {
        "scope": "replies_only",
        "primary": ts_replies.PRIMARY,
        "reference_only": ts_replies.REFERENCE,
        "any_present": ts_replies.REPLY_FIELDS,
        "exact_match": ts_replies.FIELDS,
        "representative": "first_primary_row",
    }
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    meta: dict[str, Any] = {
        "started_utc": started_utc,
        "command": f"uv run --locked python {Path(__file__).relative_to(ROOT).as_posix()} "
        f"--run-id {run_id}",
        "settings": settings,
        "inputs": {p: sha256(ROOT / p) for p, _ in (ts_replies.PRIMARY, ts_replies.REFERENCE)},
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "packages": {pkg: version(pkg) for pkg in ("openpyxl", "pyarrow")},
        "git_head": git("rev-parse", "HEAD"),
        "git_status": git("-c", "core.quotePath=false", "status", "--short"),
        "code_sha256": {
            p.name: sha256(p)
            for p in (Path(__file__), Path(ts_replies.__file__), ROOT / "uv.lock", config)
        },
        "seed": None,
        "api_calls": 0,
        "status": "running",
    }
    log.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        counts = ts_replies.export(ROOT, output)
        counts["verified_links"] = ts_replies.verify(ROOT, output)
        verify_sources(ROOT)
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
    with (stage / "reply_deduplication.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
