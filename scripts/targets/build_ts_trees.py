"""Materialize complete Tangshan trees from a pinned one-pass context run."""

import argparse
import json
import platform
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import profile_ts_context as previous
import profile_ts_texts as profile
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import yaml

from opinion_morality import comment_trees, ts_context
from opinion_morality.ts_text_cleaning import VERSION
from opinion_morality.workspace import initialize, plan, sha256

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).with_name("tree_reader.html")


def inputs(context_run: str) -> tuple[dict[str, Path], dict[str, str], dict[str, Any]]:
    paths = plan(ROOT, "ts", context_run)
    stage = paths["00_prepare"]
    manifest = stage / "context.json"
    data = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
    settings = data["settings"]
    scope = settings["input"]["selection"]["eligibility_run_id"]
    sources, hashes, expected = previous.inputs(scope)
    tables = [paths["interim"] / name for name in ts_context.FILES]
    outputs = {p.as_posix(): sha256(ROOT / p) for p in [stage / "context.md", *tables]}
    if (
        data["status"] != "verified"
        or settings["event"] != "ts"
        or settings["run_id"] != context_run
        or data["counts"].get("nearest_known_depth") is not True
        or settings["input"]["cleaning_version"] != VERSION
        or data["counts"]["all"]["nodes"] != expected["all"]["retained"]
        or data["inputs"] != hashes
        or data["outputs_sha256"] != outputs
    ):
        raise ValueError("Invalid one-pass context batch or hash mismatch")
    hashes.update(outputs)
    hashes[manifest.as_posix()] = sha256(ROOT / manifest)
    sources["context"] = ROOT / tables[0]
    for level in ("root", "reply"):
        name = level + "_sources"
        [sources[name]] = [ROOT / p for p in hashes if Path(p).name == name + ".parquet"]
    return sources, hashes, data["counts"]["all"]


def reader(folder: Path, path: Path) -> None:
    """Only local data, no author IDs. Bind raw text via textContent in the template."""
    columns = [
        "root_record_id",
        "contentId",
        "content_type",
        "comment_id",
        "author_id",
        "node_id",
        "tree_depth",
        "parent_node_id",
        "excel_row",
        "created_time",
        "raw_text",
        "tree_method",
        "parent_member_ids",
        "record_id",
        "is_placeholder",
    ]
    table = pq.read_table(folder / "complete_comments.parquet", columns=columns)
    coords = dict(zip(table["record_id"].to_pylist(), table["excel_row"].to_pylist(), strict=True))
    trees: list[list[Any]] = []
    current = None
    authors: dict[str, int] = {}
    numbers: dict[str, int] = {}
    for batch in table.to_batches():
        for row in batch.to_pylist():
            if current != row["root_record_id"]:
                current = row["root_record_id"]
                authors.clear()
                numbers.clear()
                trees.append(
                    [
                        row["contentId"],
                        row["content_type"],
                        row["comment_id"],
                        row["excel_row"],
                        0,
                        [],
                    ]
                )
            tree = trees[-1]
            depth = row["tree_depth"]
            tree[4] = max(tree[4], depth)
            nid = row["node_id"]
            if nid not in numbers:
                numbers[nid] = len(numbers) + 1
                author = row["author_id"]
                label = authors.setdefault(author, len(authors) + 1) if author else None
                parent = numbers[row["parent_node_id"]] if depth else None
                tree[5].append([depth, parent, label, []])
            t = row["created_time"]
            tree[5][-1][3].append(
                [
                    row["excel_row"],
                    t.isoformat(sep=" ") if t else None,
                    row["raw_text"],
                    row["tree_method"],
                    [coords[i] for i in row["parent_member_ids"]],
                    row["is_placeholder"],
                ]
            )
    template = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(trees, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(template.replace("__TREES__", payload))
    if path.read_bytes() != template.replace("__TREES__", payload).encode():
        raise ValueError("Tree reader readback mismatch")


def run(run_id: str, context_run: str) -> None:
    start = time.perf_counter()
    started = datetime.now(UTC)
    sources, hashes, expected = inputs(context_run)
    paths = initialize(ROOT, "ts", run_id)
    folder = ROOT / paths["processed"]
    stage = ROOT / paths["00_prepare"]
    config = ROOT / paths["config"]
    log = ROOT / paths["logs"] / "trees.json"
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["input"].update(
        cleaning_version=VERSION,
        selection=dict(
            context_run_id=context_run,
            complete="has_replies_and_all_reach_root",
            include_placeholders=True,
            retain_all_links=True,
        ),
        relation_rules=dict(
            freeze_existing_links=True,
            iterations="snapshot_per_thread_until_no_new_links",
            one_node="all_strict_predecessors_in_same_node",
            several_nodes="all_depths_known_unique_latest_predecessor",
            merge_by=["known_parent_node_id", "known_author_id"],
        ),
    )
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    meta: dict[str, Any] = {
        "command": f"uv run --locked python scripts/targets/build_ts_trees.py --run-id {run_id} "
        f"--context-run-id {context_run}",
        "settings": settings,
        "inputs": hashes,
        "started_utc": started.isoformat(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "pyarrow": version("pyarrow"),
        "git_head": profile.git("rev-parse", "HEAD"),
        "git_status": profile.git("-c", "core.quotePath=false", "status", "--short"),
        "code_sha256": {
            p.name: sha256(p)
            for p in (
                Path(__file__),
                TEMPLATE,
                config,
                Path(comment_trees.__file__),
                Path(ts_context.__file__),
                Path(previous.__file__),
                ROOT / "uv.lock",
            )
        },
        "api_calls": 0,
        "status": "running",
    }
    log.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    try:
        stats = comment_trees.export(sources, folder)
        if (
            stats["records"] != expected["nodes"]
            or stats["rounds"][0]["linked"] != expected["tree_assigned"]
            or stats["rounds"][0]["placed"] != expected["tree_reached"]
        ):
            raise ValueError("Base counts differ from context")
        report = stage / "trees.md"
        view = stage / "trees.html"
        body = comment_trees.markdown(stats)
        report.write_text(body, encoding="utf-8", newline="\n")
        reader(folder, view)
        if report.read_text(encoding="utf-8") != body or inputs(context_run) != (
            sources,
            hashes,
            expected,
        ):
            raise ValueError("Report or source changed")
        meta["counts"] = stats
        meta["outputs_sha256"] = {
            p.relative_to(ROOT).as_posix(): sha256(p)
            for p in [report, view, *(folder / name for name in comment_trees.FILES)]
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
    with (stage / "trees.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, indent=2)
        stream.write("\n")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--context-run-id", required=True)
    args = parser.parse_args()
    try:
        run(args.run_id, args.context_run_id)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
