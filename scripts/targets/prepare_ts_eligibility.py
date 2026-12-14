"""Create Tangshan eligibility lists without running any text model."""

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import clean_ts_texts as prior
import profile_ts_texts as profile
import yaml

from opinion_morality import ts_eligibility, ts_text_cleaning
from opinion_morality.ts_text_cleaning import VERSION
from opinion_morality.workspace import initialize, plan, sha256

ROOT = Path(__file__).resolve().parents[2]


def check_input(clean_run: str) -> tuple[Path, dict[str, str], dict[str, Any]]:
    paths = plan(ROOT, "ts", clean_run)
    manifest = paths["00_prepare"] / "text_cleaning.json"
    data = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
    settings = data["settings"]
    source = settings["input"]
    _, expected, hashes, _ = prior.inputs(source["selection"]["profile_run_id"])
    tables = [paths["processed"] / name for name in ("comments.parquet", "text_edits.parquet")]
    outputs = {p.as_posix(): sha256(ROOT / p) for p in tables}
    counts = data["counts"]
    if (
        data["status"] != "verified"
        or settings["event"] != "ts"
        or settings["run_id"] != clean_run
        or source["cleaning_version"] != VERSION
        or hashes != data["inputs"]
        or outputs != data["outputs_sha256"]
        or counts["verified_records"] != sum(expected.values())
        or counts["excluded"] != 0
    ):
        raise ValueError("Invalid cleaning batch or hash mismatch")
    hashes.update(outputs)
    hashes[manifest.as_posix()] = sha256(ROOT / manifest)
    return ROOT / tables[0], hashes, counts


def run(run_id: str, clean_run: str) -> None:
    start = time.perf_counter()
    started = datetime.now(UTC)
    comments, hashes, expected = check_input(clean_run)
    paths = initialize(ROOT, "ts", run_id)
    config = ROOT / paths["config"]
    output = ROOT / paths["processed"]
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["input"].update(
        cleaning_version=VERSION,
        relation_rules="same_root_discussion_only",
        selection={
            "clean_run_id": clean_run,
            "retain_all_nodes": True,
            "exclude_when": "is_placeholder == true",
            "flags": list(ts_eligibility.FLAGS),
        },
    )
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    meta: dict[str, Any] = {
        "command": f"uv run --locked python scripts/targets/prepare_ts_eligibility.py "
        f"--run-id {run_id} --clean-run-id {clean_run}",
        "settings": settings,
        "inputs": hashes,
        "started_utc": started.isoformat(),
        "python": sys.version.split()[0],
        "pyarrow": version("pyarrow"),
        "git_head": profile.git("rev-parse", "HEAD"),
        "code_sha256": {
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(ts_eligibility.__file__),
                Path(prior.__file__),
                Path(profile.__file__),
                Path(ts_text_cleaning.__file__),
                ROOT / "uv.lock",
                config,
            )
        },
        "api_calls": 0,
        "status": "running",
    }
    log = ROOT / paths["logs"] / "eligibility.json"
    log.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    try:
        counts = ts_eligibility.export(comments, output)
        for level in ("root", "reply"):
            if counts[level]["retained"] != expected[level]["records"] or counts[level][
                "excluded"
            ] != expected[level].get("placeholders", 0):
                raise ValueError("Counts disagree with cleaning manifest")
        if check_input(clean_run) != (comments, hashes, expected):
            raise ValueError("Inputs changed during eligibility checks")
        meta["counts"] = counts
        meta["outputs_sha256"] = {
            (paths["processed"] / name).as_posix(): sha256(output / name)
            for name in ts_eligibility.FILES
        }
        meta["status"] = "verified"
    except Exception as exc:
        meta.update(status="failed", error_type=type(exc).__name__)
        raise
    finally:
        meta.update(
            ended_utc=datetime.now(UTC).isoformat(),
            elapsed_seconds=round(time.perf_counter() - start, 3),
        )
        log.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    with (ROOT / paths["00_prepare"] / "eligibility.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, indent=2)
        stream.write("\n")
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--clean-run-id", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id, args.clean_run_id)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
