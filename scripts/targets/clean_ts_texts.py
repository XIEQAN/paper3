"""Clean the focal texts for a verified Tangshan profile, preserving every node."""

import argparse
import json
import platform
import sys
import time
import unicodedata
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import profile_ts_texts as profile
import yaml

from opinion_morality import ts_text_cleaning as cleaning
from opinion_morality import ts_text_profile
from opinion_morality.workspace import initialize, plan, sha256

ROOT = Path(__file__).resolve().parents[2]


def inputs(profile_run: str) -> tuple[dict[str, Path], dict[str, int], dict[str, str], Path]:
    prior = plan(ROOT, "ts", profile_run)
    manifest = prior["00_prepare"] / "text_profile.json"
    features = prior["interim"] / "text_features.parquet"
    report = prior["00_prepare"] / "text_profile.md"
    info = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
    settings = info["settings"]
    selection = settings["input"]["selection"]
    sources, expected, hashes = profile.check_inputs(
        selection["root_run_id"], selection["reply_run_id"]
    )
    outputs = {p.as_posix(): sha256(ROOT / p) for p in (features, report)}
    if (
        info["status"] != "verified"
        or settings["event"] != "ts"
        or settings["run_id"] != profile_run
        or selection["original_fields"] != ts_text_profile.FIELDS
        or info["inputs"] != hashes
        or info["outputs_sha256"] != outputs
        or info["counts"] != {**expected, "all": sum(expected.values()), "excluded": 0}
    ):
        raise ValueError("Profile batch mismatch")
    hashes.update(outputs)
    for path in (manifest, cleaning.POSTS):
        hashes[path.as_posix()] = sha256(ROOT / path)
    return sources, expected, hashes, ROOT / features


def run(run_id: str, profile_run: str) -> None:
    started = datetime.now(UTC)
    start, cpu = time.perf_counter(), time.process_time()
    sources, expected, hashes, features = inputs(profile_run)
    paths = initialize(ROOT, "ts", run_id)
    stage = ROOT / paths["00_prepare"]
    log = ROOT / paths["logs"] / "text_cleaning.json"
    config = ROOT / paths["config"]
    output = ROOT / paths["processed"]
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["input"].update(
        cleaning_version=cleaning.VERSION,
        relation_rules="same_root_discussion_only",
        selection={
            "profile_run_id": profile_run,
            "original_fields": ts_text_profile.FIELDS,
            "scope": "all_focal_records_once",
            "placeholder": cleaning.PLACEHOLDER,
            "special": cleaning.SPECIAL,
            "remove": ["full_urls", "html_entities", "U+0020"],
            "punctuation": "collapse_identical_except_protected",
            "protected": sorted(cleaning.PROTECTED),
            "offset_unit": "unicode_code_point_zero_based",
        },
    )
    config.write_text(
        yaml.safe_dump(settings, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    meta: dict[str, Any] = {
        "command": f"uv run --locked python {Path(__file__).relative_to(ROOT).as_posix()} "
        f"--run-id {run_id} --profile-run-id {profile_run}",
        "settings": settings,
        "inputs": hashes,
        "started_utc": started.isoformat(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "packages": {
            "pyarrow": version("pyarrow"),
            "openpyxl": version("openpyxl"),
            "unicode": unicodedata.unidata_version,
        },
        "git_head": profile.git("rev-parse", "HEAD"),
        "git_status": profile.git("-c", "core.quotePath=false", "status", "--short"),
        "code_sha256": {
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(profile.__file__),
                Path(ts_text_profile.__file__),
                Path(cleaning.__file__),
                ROOT / "uv.lock",
                config,
            )
        },
        "api_calls": 0,
        "status": "running",
    }
    log.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        counts = cleaning.export(sources, ROOT / cleaning.POSTS, features, output)
        counts["verified_records"] = cleaning.verify(output)
        if counts["verified_records"] != sum(expected.values()) or any(
            counts[k]["records"] != n for k, n in expected.items()
        ):
            raise ValueError("Focal record count changed")
        if inputs(profile_run) != (sources, expected, hashes, features):
            raise ValueError("Inputs changed during cleaning")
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
    with (stage / "text_cleaning.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--profile-run-id", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id, args.profile_run_id)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
