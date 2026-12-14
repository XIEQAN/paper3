"""Profile the unmodified texts of two pinned, linked Tangshan batches."""

import argparse
import json
import platform
import subprocess
import sys
import time
import unicodedata
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from opinion_morality import ts_replies, ts_text_profile
from opinion_morality.workspace import initialize, plan, sha256, verify_sources

ROOT = Path(__file__).resolve().parents[2]


def git(*args: str) -> str | None:
    proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    return None if proc.returncode else proc.stdout.decode("utf-8", errors="replace").strip()


def check_inputs(
    root_run: str, reply_run: str
) -> tuple[dict[str, Path], dict[str, int], dict[str, str]]:
    verify_sources(ROOT)
    hashes = {p: sha256(ROOT / p) for p, _ in (ts_replies.PRIMARY, ts_replies.REFERENCE)}
    files = {}
    counts: dict[str, int] = {}
    for level, prior, name, artifacts in (
        ("reply", reply_run, "reply_deduplication", ("replies", "reply_sources")),
        (
            "root",
            root_run,
            "root_consolidation",
            ("roots", "root_sources", "root_differences", "reply_roots"),
        ),
    ):
        paths = plan(ROOT, "ts", prior)
        manifest = paths["00_prepare"] / f"{name}.json"
        data = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
        settings = data["settings"]
        tables = [paths["interim"] / f"{p}.parquet" for p in artifacts]
        outputs = {p.as_posix(): sha256(ROOT / p) for p in tables}
        if (
            data["status"] != "verified"
            or settings["event"] != "ts"
            or settings["run_id"] != prior
            or data["inputs"] != hashes
            or data["outputs_sha256"] != outputs
        ):
            raise ValueError(f"Invalid batch or hash mismatch: {prior}")
        if level == "root" and (
            settings["input"]["selection"]["reply_run_id"] != reply_run
            or data["counts"]["reply_links"] != counts["reply"]
        ):
            raise ValueError("Inconsistent reply batch")
        files[level] = ROOT / tables[0]
        counts[level] = data["counts"]["retained" if level == "reply" else "roots"]
        hashes.update(outputs)
        hashes[manifest.as_posix()] = sha256(ROOT / manifest)
    return files, counts, hashes


def run(run_id: str, root_run: str, reply_run: str) -> None:
    started = datetime.now(UTC)
    start, cpu = time.perf_counter(), time.process_time()
    sources, expected, hashes = check_inputs(root_run, reply_run)
    paths = initialize(ROOT, "ts", run_id)
    stage = ROOT / paths["00_prepare"]
    log = ROOT / paths["logs"] / "text_profile.json"
    config = ROOT / paths["config"]
    detail = ROOT / paths["interim"] / "text_features.parquet"
    report = stage / "text_profile.md"
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["input"]["selection"] = {
        "scope": "all_focal_records_once",
        "root_run_id": root_run,
        "reply_run_id": reply_run,
        "original_fields": ts_text_profile.FIELDS,
        "quantiles": "nearest_rank",
        "length_bin_upper_bounds": list(ts_text_profile.BINS),
        "bracket_reactions": ts_text_profile.REACTIONS,
    }
    config.write_text(
        yaml.safe_dump(settings, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    meta: dict[str, Any] = {
        "command": f"uv run --locked python {Path(__file__).relative_to(ROOT).as_posix()} "
        f"--run-id {run_id} --root-run-id {root_run} --reply-run-id {reply_run}",
        "settings": settings,
        "inputs": hashes,
        "started_utc": started.isoformat(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "packages": {"pyarrow": version("pyarrow"), "unicode": unicodedata.unidata_version},
        "git_head": git("rev-parse", "HEAD"),
        "git_status": git("-c", "core.quotePath=false", "status", "--short"),
        "code_sha256": {
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(ts_text_profile.__file__),
                Path(ts_replies.__file__),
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
        stats = ts_text_profile.export(sources, expected, detail)
        body = ts_text_profile.markdown(stats, root_run, reply_run)
        with report.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(body)
        if report.read_text(encoding="utf-8") != body:
            raise ValueError("Report readback mismatch")
        if check_inputs(root_run, reply_run) != (sources, expected, hashes):
            raise ValueError("Inputs changed during profiling")
        meta["counts"] = {**expected, "all": stats["all"]["records"], "excluded": 0}
        meta["statistics"] = stats
        meta["outputs_sha256"] = {
            p.relative_to(ROOT).as_posix(): sha256(p) for p in (detail, report)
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
    with (stage / "text_profile.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(meta["counts"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--root-run-id", required=True)
    parser.add_argument("--reply-run-id", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id, args.root_run_id, args.reply_run_id)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
