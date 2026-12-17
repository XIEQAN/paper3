"""Build an isolated Tangshan overlay with one structural placeholder per absent author."""

import argparse
import json
import platform
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import profile_ts_texts as profile
import review_missing_parent as single
import yaml

from opinion_morality import comment_trees, missing_authors, reviewed_tree, workspace
from opinion_morality.ts_context import Row
from opinion_morality.workspace import initialize, plan, sha256

ROOT = Path(__file__).resolve().parents[2]


def sources(batch: str, review: str) -> tuple[Path, Path, Path, str, dict[str, str]]:
    links, comments, pins = single.inputs(batch)
    prev = plan(ROOT, "ts", review)
    manifest = prev["00_prepare"] / "review.json"
    meta = json.loads((ROOT / manifest).read_text(encoding="utf8"))
    settings = meta["settings"]
    select = settings["input"]["selection"]
    prior = select["root_record_id"]
    if (
        meta["status"] != "verified"
        or settings["event"] != "ts"
        or settings["run_id"] != review
        or select["tree_run_id"] != batch
        or meta["inputs"] != pins
        or links.with_name("tree_index.parquet").relative_to(ROOT).as_posix() not in pins
    ):
        raise ValueError("Wrong review or tree manifest")
    pinned = meta["outputs_sha256"]
    if any((prev["processed"] / name).as_posix() not in pinned for name in reviewed_tree.FILES):
        raise ValueError("Missing reviewed files")
    for name, digest in pinned.items():
        if not (ROOT / name).resolve().is_relative_to(ROOT) or sha256(ROOT / name) != digest:
            raise ValueError("Review hash mismatch")
    pins.update(pinned)
    pins[manifest.as_posix()] = sha256(ROOT / manifest)
    return links, comments, ROOT / prev["processed"], prior, pins


def run(run_id: str, batch: str, review: str, example: str) -> None:
    start = time.perf_counter()
    started = datetime.now(UTC)
    inputs = sources(batch, review)
    links, comments, previous, prior, pins = inputs
    paths = initialize(ROOT, "ts", run_id)
    folder = ROOT / paths["processed"]
    stage = ROOT / paths["00_prepare"]
    config = ROOT / paths["config"]
    log = ROOT / paths["logs"] / "placeholders.json"
    settings = yaml.safe_load(config.read_text(encoding="utf8"))
    settings["input"].update(
        selection=dict(
            tree_run_id=batch,
            review_run_id=review,
            reviewed_root=prior,
            example_root=example,
            scope="base_unplaced_positive",
        ),
        relation_rules=dict(
            complete_author_ids=True,
            require_state="no_match",
            absent_from="all_authors_including_root_and_later",
            group_by=["root_record_id", "reply_to_author_id"],
            placement="inferred_under_root",
            merge_new_siblings=False,
            reselect_parents=False,
        ),
    )
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf8")
    meta: Row = dict(
        command=f"uv run --locked python scripts/targets/place_missing_authors.py "
        f"--run-id {run_id} --tree-run-id {batch} --review-run-id {review} "
        f"--example-root {example}",
        settings=settings,
        inputs=pins,
        started_utc=started.isoformat(),
        python=sys.version.split()[0],
        platform=platform.platform(),
        pyarrow=version("pyarrow"),
        git_head=profile.git("rev-parse", "HEAD"),
        git_status=profile.git("-c", "core.quotePath=false", "status", "--short"),
        api_calls=0,
        status="running",
        code_sha256={
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(missing_authors.__file__),
                Path(single.__file__),
                Path(reviewed_tree.__file__),
                Path(comment_trees.__file__),
                Path(profile.__file__),
                Path(workspace.__file__),
                config,
                ROOT / "uv.lock",
            )
        },
    )
    log.write_text(json.dumps(meta, indent=2), encoding="utf8")
    try:
        stats = missing_authors.export(links, comments, previous, prior, folder)
        meta["counts"] = stats
        report = stage / "placeholders.md"
        body = missing_authors.report(folder, stats, example)
        report.write_text(body, encoding="utf8", newline="\n")
        if report.read_text(encoding="utf8") != body or sources(batch, review) != inputs:
            raise ValueError("Report or inputs changed")
        meta["outputs_sha256"] = {
            p.relative_to(ROOT).as_posix(): sha256(p)
            for p in [report, *(folder / name for name in missing_authors.FILES)]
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
    with (stage / "placeholders.json").open("x", encoding="utf8") as stream:
        json.dump(meta, stream, indent=2)
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--tree-run-id", required=True)
    parser.add_argument("--review-run-id", required=True)
    parser.add_argument("--example-root", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id, args.tree_run_id, args.review_run_id, args.example_root)
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))
