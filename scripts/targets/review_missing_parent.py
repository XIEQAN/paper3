"""Apply a single approved missing-parent case to an immutable Tangshan tree batch."""

import argparse
import json
import platform
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import profile_ts_texts as profile
import yaml

from opinion_morality import comment_trees, reviewed_tree, workspace
from opinion_morality.workspace import initialize, plan, sha256, verify_sources

ROOT = Path(__file__).resolve().parents[2]


def inputs(batch: str) -> tuple[Path, Path, dict[str, str]]:
    verify_sources(ROOT)
    paths = plan(ROOT, "ts", batch)
    manifest = paths["00_prepare"] / "trees.json"
    m = json.loads((ROOT / manifest).read_text(encoding="utf8"))
    links = paths["processed"] / "all_links.parquet"
    if (
        m["status"] != "verified"
        or m["settings"]["event"] != "ts"
        or m["settings"]["run_id"] != batch
        or links.as_posix() not in m["outputs_sha256"]
    ):
        raise ValueError("Invalid tree batch")
    [source] = [Path(p) for p in m["inputs"] if Path(p).name == "comments.parquet"]
    hashes = {**m["inputs"], **m["outputs_sha256"], manifest.as_posix(): sha256(ROOT / manifest)}
    if any(
        not (ROOT / p).resolve().is_relative_to(ROOT) or sha256(ROOT / p) != h
        for p, h in hashes.items()
    ):
        raise ValueError("Tree batch hash mismatch")
    return ROOT / links, ROOT / source, hashes


def run(run_id: str, batch: str, root: str, ids: list[str]) -> None:
    start = time.perf_counter()
    started = datetime.now(UTC)
    links, comments, hashes = inputs(batch)
    paths = initialize(ROOT, "ts", run_id)
    folder = ROOT / paths["processed"]
    stage = ROOT / paths["00_prepare"]
    config = ROOT / paths["config"]
    log = ROOT / paths["logs"] / "review.json"
    settings = yaml.safe_load(config.read_text(encoding="utf8"))
    settings["input"].update(
        selection=dict(tree_run_id=batch, root_record_id=root, reply_ids=ids),
        relation_rules="reviewed_single_absent_author_node_under_root",
    )
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf8")
    meta: dict[str, Any] = dict(
        command=f"uv run --locked python scripts/targets/review_missing_parent.py "
        f"--run-id {run_id} --tree-run-id {batch} --root-id {root} --reply-ids {' '.join(ids)}",
        settings=settings,
        inputs=hashes,
        started_utc=started.isoformat(),
        python=sys.version.split()[0],
        platform=platform.platform(),
        git_head=profile.git("rev-parse", "HEAD"),
        git_status=profile.git("-c", "core.quotePath=false", "status", "--short"),
        pyarrow=version("pyarrow"),
        api_calls=0,
        status="running",
        code_sha256={
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(reviewed_tree.__file__),
                Path(comment_trees.__file__),
                Path(workspace.__file__),
                config,
                ROOT / "uv.lock",
            )
        },
    )
    log.write_text(json.dumps(meta, indent=2), encoding="utf8")
    try:
        meta["counts"] = reviewed_tree.export(links, comments, root, ids, folder)
        report = stage / "review.md"
        body = reviewed_tree.report(folder)
        report.write_text(body, encoding="utf8", newline="\n")
        if report.read_text(encoding="utf8") != body or inputs(batch) != (links, comments, hashes):
            raise ValueError("Report or input changed")
        meta["outputs_sha256"] = {
            p.relative_to(ROOT).as_posix(): sha256(p)
            for p in [report, *(folder / n for n in reviewed_tree.FILES)]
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
        log.write_text(json.dumps(meta, indent=2), encoding="utf8")
    with (stage / "review.json").open("x", encoding="utf8") as f:
        json.dump(meta, f, indent=2)
    print(json.dumps(meta["counts"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--tree-run-id", required=True)
    parser.add_argument("--root-id", required=True)
    parser.add_argument("--reply-ids", nargs="+", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id, args.tree_run_id, args.root_id, args.reply_ids)
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))
