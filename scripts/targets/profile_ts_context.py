"""Audit context for a pinned Tangshan eligibility batch without selecting samples."""

import argparse
import json
import platform
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import prepare_ts_eligibility as prior
import profile_ts_texts as profile
import yaml

from opinion_morality import ts_context, ts_eligibility
from opinion_morality.ts_text_cleaning import POSTS, VERSION
from opinion_morality.workspace import initialize, plan, sha256

ROOT = Path(__file__).resolve().parents[2]


def inputs(scope: str) -> tuple[dict[str, Path], dict[str, str], dict[str, Any]]:
    paths = plan(ROOT, "ts", scope)
    manifest = paths["00_prepare"] / "eligibility.json"
    data = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
    settings = data["settings"]
    clean_run = settings["input"]["selection"]["clean_run_id"]
    comments, hashes, _ = prior.check_input(clean_run)
    tables = [paths["processed"] / p for p in ts_eligibility.FILES]
    outputs = {p.as_posix(): sha256(ROOT / p) for p in tables}
    if (
        data["status"] != "verified"
        or settings["event"] != "ts"
        or settings["run_id"] != scope
        or settings["input"]["cleaning_version"] != VERSION
        or data["inputs"] != hashes
        or data["outputs_sha256"] != outputs
    ):
        raise ValueError("Eligibility batch mismatch")
    hashes.update(outputs)
    hashes[manifest.as_posix()] = sha256(ROOT / manifest)
    sources = {"comments": comments, "eligible": ROOT / tables[1], "posts": ROOT / POSTS}
    for level in ("root", "reply"):
        name = "roots.parquet" if level == "root" else "replies.parquet"
        [source] = [ROOT / p for p in hashes if Path(p).name == name]
        sources[level] = source
    return sources, hashes, data["counts"]


def run(
    run_id: str,
    scope: str,
    *,
    empty_target_is_root: bool = False,
    nonempty_target_replies_only: bool = False,
    use_unique_reply_parent: bool = False,
    prefer_first_level: bool = False,
    nearest_same_depth: bool = False,
    merge_same_parent: bool = False,
    nearest_known_depth: bool = False,
) -> None:
    ts_context.validate_parent_rules(
        empty_target_is_root,
        nonempty_target_replies_only,
        use_unique_reply_parent,
        prefer_first_level,
        nearest_same_depth,
        merge_same_parent,
        nearest_known_depth,
    )
    start = time.perf_counter()
    started = datetime.now(UTC)
    sources, hashes, expected = inputs(scope)
    paths = initialize(ROOT, "ts", run_id)
    folder = ROOT / paths["interim"]
    stage = ROOT / paths["00_prepare"]
    log = ROOT / paths["logs"] / "context.json"
    report = stage / "context.md"
    config = ROOT / paths["config"]
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["input"].update(
        cleaning_version=VERSION,
        relation_rules="same_root_target_author_strictly_earlier_candidates_only",
        selection={
            "eligibility_run_id": scope,
            "all_nodes": True,
            "sampled": False,
            "post_length_bins": [2000, 5000],
            "quantiles": "nearest_rank_nonblank",
        },
    )
    if nonempty_target_replies_only:
        settings["input"]["relation_rules"] = {
            "scope": "ts_replies_only",
            "empty_child_reply_to_author_id": (
                "confirmed_direct_root" if empty_target_is_root else "missing_target"
            ),
            "empty_source": "user_confirmed_20261214" if empty_target_is_root else None,
            "nonempty_child_reply_to_author_id": "same_root_target_author_earlier_replies_only",
            "nonempty_source": "user_confirmed_20261215",
            "unique_candidate": "inferred_only",
        }
        if use_unique_reply_parent:
            settings["input"]["relation_rules"].update(
                unique_candidate="inferred_parent",
                unique_source="user_confirmed_20261215",
                parent_record_id="direct_root_or_inferred_unique_reply",
            )
        if prefer_first_level:
            settings["input"]["relation_rules"].update(
                first_level="prefer_in_multiple_strictly_earlier_replies",
                first_level_group=["root_record_id", "known_author_id"],
                first_level_source="user_confirmed_20261215",
                parent_member_ids="strict_predecessors_for_inferred_first_level",
            )
        if nearest_same_depth:
            settings["input"]["relation_rules"].update(
                nearest_same_depth="one_pass_after_first_level_known_depth_distinct_parents",
                branch_time="last_strict_predecessor_per_parent",
                branch_tie="leave_unresolved",
                branch_source="user_confirmed_20261215",
                parent_member_ids="strict_predecessors_in_selected_reply_node",
            )
        if merge_same_parent:
            settings["input"]["relation_rules"].update(
                same_parent_group=["known_parent_node_id", "known_author_id"],
                same_parent_source="user_confirmed_20261215",
                same_parent_selection="all_strict_predecessors_in_one_node_after_branch_pass",
                same_parent_disconnected="retain_link_without_depth",
            )
        if nearest_known_depth:
            settings["input"]["relation_rules"].update(
                nearest_known_depth="one_pass_after_merge_all_candidate_depths_known",
                nearest_time="last_strict_predecessor_per_node",
                nearest_tie="leave_unresolved",
                interaction_priority=False,
                nearest_source="user_confirmed_20261216",
            )
    elif empty_target_is_root:
        settings["input"]["relation_rules"] = {
            "scope": "ts_replies_only",
            "empty_child_reply_to_author_id": "confirmed_direct_root",
            "source": "user_confirmed_20261214",
            "otherwise": "same_root_target_author_strictly_earlier_candidates_only",
        }
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    meta: dict[str, Any] = {
        "command": f"uv run --locked python scripts/targets/profile_ts_context.py "
        f"--run-id {run_id} --eligibility-run-id {scope}"
        + (" --empty-target-is-root" if empty_target_is_root else "")
        + (" --nonempty-target-replies-only" if nonempty_target_replies_only else "")
        + (" --use-unique-reply-parent" if use_unique_reply_parent else "")
        + (" --prefer-first-level" if prefer_first_level else "")
        + (" --nearest-same-depth" if nearest_same_depth else "")
        + (" --merge-same-parent" if merge_same_parent else "")
        + (" --nearest-known-depth" if nearest_known_depth else ""),
        "settings": settings,
        "inputs": hashes,
        "started_utc": started.isoformat(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "packages": {p: version(p) for p in ("openpyxl", "pyarrow")},
        "git_head": profile.git("rev-parse", "HEAD"),
        "git_status": profile.git("-c", "core.quotePath=false", "status", "--short"),
        "code_sha256": {
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(ts_context.__file__),
                Path(prior.__file__),
                Path(profile.__file__),
                ROOT / "uv.lock",
                config,
            )
        },
        "api_calls": 0,
        "status": "running",
    }
    log.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    try:
        stats = ts_context.export(
            sources,
            folder,
            empty_target_is_root=empty_target_is_root,
            nonempty_target_replies_only=nonempty_target_replies_only,
            use_unique_reply_parent=use_unique_reply_parent,
            prefer_first_level=prefer_first_level,
            nearest_same_depth=nearest_same_depth,
            merge_same_parent=merge_same_parent,
            nearest_known_depth=nearest_known_depth,
        )
        for key, field in (("all", "retained"), ("eligible", "eligible")):
            s = stats[key]
            if (
                s["nodes"] != expected["all"][field]
                or s["roots"] != expected["root"][field]
                or s["replies"] != expected["reply"][field]
                or s["replies"] != sum(s["state"].values())
                or s["replies"] != sum(s["relation"].values())
            ):
                raise ValueError("Context count mismatch")
            if (
                empty_target_is_root
                and s["nodes"]
                and (
                    s["confirmed"] != s["relation"].get("missing_target", 0)
                    or s["confirmed"] != s["state"].get("direct_root", 0)
                    or s["reached"] != s["confirmed"] + s["single"] - s["partial"]
                )
            ):
                raise ValueError("Direct-root accounting mismatch")
            if (
                use_unique_reply_parent
                and s["nodes"]
                and (
                    s["assigned"] != s["confirmed"] + s["inferred_parent"]
                    or s["inferred_parent"] != s["state"].get("single_reply", 0)
                    or s["assigned"] + s["unresolved"] != s["replies"]
                    or s["assigned"] != s["reached"] + s["partial"]
                )
            ):
                raise ValueError("Parent assignment mismatch")
            extra = (
                s.get("first_preferred", 0)
                + s.get("branch_selected", 0)
                + s.get("same_parent_selected", 0)
                + s.get("nearest_selected", 0)
            )
            if (
                prefer_first_level
                and s["nodes"]
                and (
                    s["tree_assigned"] != s["assigned"] + extra
                    or s["tree_multiple"] + extra != s["state"].get("multiple", 0)
                    or s["tree_assigned"] + s["tree_unresolved"] != s["replies"]
                    or s["tree_second"] != s["depths_to_root"].get("2", 0) + s["first_preferred"]
                    or not s["reached"] <= s["tree_reached"] <= s["tree_assigned"]
                )
            ):
                raise ValueError("First-level assignment mismatch")
            if (
                nearest_same_depth
                and s["nodes"]
                and (
                    s["branch_compared"] != s["branch_selected"] + s["branch_tied"]
                    or s["branch_selected"] != sum(s["branch_child_depths"].values())
                    or s["branch_tied"] > s["tree_multiple"]
                )
            ):
                raise ValueError("Same-depth branch assignment mismatch")
            if (
                merge_same_parent
                and s["nodes"]
                and (
                    sum(s["tree_depths"].values()) != s["tree_reached"]
                    or s["same_parent_reached"] > s["same_parent_selected"]
                    or s["same_parent_reached"] + s["same_parent_reconnected"] > s["tree_reached"]
                )
            ):
                raise ValueError("Same-parent assignment mismatch")
            if (
                nearest_known_depth
                and s["nodes"]
                and (
                    s["nearest_compared"] != s["nearest_selected"] + s["nearest_tied"]
                    or s["nearest_selected"]
                    != s["nearest_cross_selected"] + s["nearest_same_selected"]
                    or s["nearest_tied"] > s["tree_multiple"]
                    or s["nearest_selected"] + s["nearest_reconnected"] > s["tree_reached"]
                )
            ):
                raise ValueError("Known-depth assignment mismatch")
        body = ts_context.markdown(stats)
        report.write_text(body, encoding="utf-8", newline="\n")
        if report.read_text(encoding="utf-8") != body or inputs(scope) != (
            sources,
            hashes,
            expected,
        ):
            raise ValueError("Report or source changed")
        meta["counts"] = stats
        meta["outputs_sha256"] = {
            p.relative_to(ROOT).as_posix(): sha256(p)
            for p in [report, *(folder / name for name in ts_context.FILES)]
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
    with (stage / "context.json").open("x", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--eligibility-run-id", required=True)
    parser.add_argument(
        "--empty-target-is-root",
        action="store_true",
        help="Apply the confirmed Tangshan rule for empty child_reply_to_author_id.",
    )
    parser.add_argument(
        "--nonempty-target-replies-only",
        action="store_true",
        help="For nonempty targets, exclude the root but keep its author's replies.",
    )
    parser.add_argument(
        "--use-unique-reply-parent",
        action="store_true",
        help="Use a unique eligible reply as the inferred parent. Requires both target rules.",
    )
    parser.add_argument(
        "--prefer-first-level",
        action="store_true",
        help="Prefer a first-level node grouped by root and author in multiple matches.",
    )
    parser.add_argument(
        "--nearest-same-depth",
        action="store_true",
        help="Use the last earlier turn to compare distinct branches at one known depth.",
    )
    parser.add_argument(
        "--merge-same-parent",
        action="store_true",
        help="Merge turns by known author and parent at all depths after the branch pass.",
    )
    parser.add_argument(
        "--nearest-known-depth",
        action="store_true",
        help="Compare remaining nodes once after merging, when all candidate depths are known.",
    )
    args = parser.parse_args()
    try:
        run(
            args.run_id,
            args.eligibility_run_id,
            empty_target_is_root=args.empty_target_is_root,
            nonempty_target_replies_only=args.nonempty_target_replies_only,
            use_unique_reply_parent=args.use_unique_reply_parent,
            prefer_first_level=args.prefer_first_level,
            nearest_same_depth=args.nearest_same_depth,
            merge_same_parent=args.merge_same_parent,
            nearest_known_depth=args.nearest_known_depth,
        )
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
