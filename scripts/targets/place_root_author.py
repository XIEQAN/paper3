"""Run one reviewed placement step (A through D) in Tangshan."""

import argparse
import json
import platform
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import profile_ts_texts as profile
import yaml

from opinion_morality import (
    c_nearest,
    missing_authors,
    reviewed_tree,
    root_author,
    ts_context,
    workspace,
)
from opinion_morality.root_author import ReviewedCase, SameTimeCase, Step
from opinion_morality.ts_context import Row
from opinion_morality.workspace import initialize, plan, sha256, verify_sources

ROOT = Path(__file__).resolve().parents[2]
A1_SCOPE = "unplaced_parentless_no_match_target_only_at_root"
A2_SCOPE = "unplaced_parentless_no_match_target_only_at_focus"
A3_SCOPE = "unplaced_parentless_no_match_incomplete_authors"
B_CASE_SCOPE = "reviewed_single_later_only"
PRIOR = {
    Step.A1: ("placeholders", "base_unplaced_positive", "--placeholder-run-id"),
    Step.A2: ("root_author", A1_SCOPE, "--root-author-run-id"),
    Step.A3: ("self_reply", A2_SCOPE, "--self-reply-run-id"),
    Step.B_CASE: ("a3_under_root", A3_SCOPE, "--a3-run-id"),
    Step.B_ROOT: ("b_reviewed", B_CASE_SCOPE, "--b-reviewed-run-id"),
    Step.C: ("b_under_root", "unplaced_parentless_later_only", "--b-under-root-run-id"),
    Step.D: ("c_nearest", "unplaced_parentless_multiple", "--c-nearest-run-id"),
}


def sources(batch: str, step: Step) -> tuple[Path, dict[str, str]]:
    verify_sources(ROOT)
    paths = plan(ROOT, "ts", batch)
    prior_name, scope, _ = PRIOR[step]
    manifest = paths["00_prepare"] / f"{prior_name}.json"
    meta = json.loads((ROOT / manifest).read_text(encoding="utf8"))
    settings = meta["settings"]
    prior = paths["processed"]
    outputs = meta["outputs_sha256"]
    if (
        meta["status"] != "verified"
        or settings["run_id"] != batch
        or settings["event"] != "ts"
        or settings["input"]["selection"]["scope"] != scope
        or any((prior / name).as_posix() not in outputs for name in missing_authors.FILES)
        or meta["inputs"].keys() & outputs.keys()
    ):
        raise ValueError("Wrong missing-author batch")
    pins = {**meta["inputs"], **outputs, manifest.as_posix(): sha256(ROOT / manifest)}
    for p, digest in pins.items():
        if not (ROOT / p).resolve().is_relative_to(ROOT) or sha256(ROOT / p) != digest:
            raise ValueError("Prior batch hash mismatch")
    return ROOT / prior, pins


def run(
    run_id: str, batch: str, step: Step, case: ReviewedCase | SameTimeCase | None = None
) -> None:
    root_author.validate_case(step, case)
    start = time.perf_counter()
    started = datetime.now(UTC)
    folder, pins = sources(batch, step)
    paths = initialize(ROOT, "ts", run_id)
    output = ROOT / paths["processed"]
    stage = ROOT / paths["00_prepare"]
    config = ROOT / paths["config"]
    name = step.value
    flag_args = f"{PRIOR[step][2]} {batch}"
    log = ROOT / paths["logs"] / f"{name}.json"
    settings = yaml.safe_load(config.read_text(encoding="utf8"))
    if isinstance(case, SameTimeCase):
        flag_args += f" --same-time-case {case.root} {case.reply} {case.parent}"
        selection = dict(
            c_nearest_run_id=batch,
            scope="reviewed_single_same_time",
            root_record_id=case.root,
            record_id=case.reply,
            parent_record_id=case.parent,
        )
        rules: Row = dict(
            require_unique_equal_time_target_reply=True,
            require_no_earlier_or_unknown_time_target_reply=True,
            require_parent_depth=True,
            exclude_root_and_focus_from_candidates=True,
            resume_c_in_reviewed_tree_only=True,
            use_semantics=False,
            reselect_parents=False,
        )
    elif case is not None:
        flag_args += f" --reviewed-case {case.root} {case.reply}"
        selection = dict(
            a3_run_id=batch,
            scope=B_CASE_SCOPE,
            root_record_id=case.root,
            record_id=case.reply,
        )
        rules = dict(
            anchor="root",
            require_strictly_later_target=True,
            placeholder="one_for_reviewed_reply",
            merge_new_siblings=False,
            reselect_parents=False,
        )
    elif step == Step.C:
        selection = dict(b_under_root_run_id=batch, scope="unplaced_parentless_multiple")
        rules = dict(
            candidates="strictly_earlier_other_replies_same_root_target_author",
            multi_node="all_depths_known_unique_latest",
            ties="defer",
            merge_same_real_parent_author=True,
            merge_placeholder_siblings=False,
            use_semantics=False,
            reselect_parents=False,
            iterate_until_no_new_links=True,
        )
    elif step == Step.B_ROOT:
        selection = dict(b_reviewed_run_id=batch, scope="unplaced_parentless_later_only")
        rules = dict(
            anchor="root",
            group_by=["root_record_id", "reply_to_author_id"],
            require_strictly_later_other_replies=True,
            exclude_root_and_focus_from_candidates=True,
            preserve_reviewed_case=True,
            flag_repeat_writers=True,
            merge_new_siblings=False,
            reselect_parents=False,
        )
    elif step == Step.A3:
        selection = dict(self_reply_run_id=batch, scope=A3_SCOPE)
        rules = dict(
            anchor="root",
            group_by=["root_record_id", "reply_to_author_id"],
            require_missing_author_id=True,
            require_target_absent=True,
            preserve_anonymous=True,
            merge_new_siblings=False,
            reselect_parents=False,
        )
    elif step == Step.A2:
        selection = dict(root_author_run_id=batch, scope=A2_SCOPE)
        rules = dict(
            anchor="root",
            require_same_author=True,
            placeholder="one_per_focus",
            merge_new_siblings=False,
            reselect_parents=False,
        )
    else:
        selection = dict(placeholder_run_id=batch, scope=A1_SCOPE)
        rules = dict(
            anchor="unique_latest_strictly_earlier_real_turn_same_root",
            require_same_author=False,
            ties_or_missing_time="defer",
            allow_prior_a1=True,
            placeholder="one_per_focus",
            merge_new_siblings=False,
            reselect_parents=False,
        )
    settings["input"].update(selection=selection, relation_rules=rules)
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf8")
    meta: Row = dict(
        command=f"uv run --locked python scripts/targets/place_root_author.py "
        f"--run-id {run_id} {flag_args}",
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
                Path(root_author.__file__),
                Path(c_nearest.__file__),
                Path(ts_context.__file__),
                Path(missing_authors.__file__),
                Path(reviewed_tree.__file__),
                Path(profile.__file__),
                Path(workspace.__file__),
                config,
                ROOT / "uv.lock",
            )
        },
    )
    log.write_text(json.dumps(meta, indent=2), encoding="utf8")
    try:
        stats = root_author.export(folder, output, step=step, case=case)
        meta["counts"] = stats
        report = stage / f"{name}.md"
        render = {
            Step.A1: root_author.report,
            Step.A2: root_author.self_report,
            Step.A3: root_author.a3_report,
            Step.B_CASE: root_author.b_report,
            Step.B_ROOT: root_author.b_root_report,
            Step.C: c_nearest.report,
            Step.D: c_nearest.report,
        }
        body = render[step](output, stats)
        report.write_text(body, encoding="utf8", newline="\n")
        if report.read_text(encoding="utf8") != body or sources(batch, step) != (
            folder,
            pins,
        ):
            raise ValueError("Report or inputs changed")
        meta["outputs_sha256"] = {
            p.relative_to(ROOT).as_posix(): sha256(p)
            for p in [report, *(output / name for name in missing_authors.FILES)]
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
    with (stage / f"{name}.json").open("x", encoding="utf8") as stream:
        json.dump(meta, stream, indent=2)
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument("--reviewed-case", nargs=2, metavar=("ROOT", "REPLY"), action="append")
    cases.add_argument(
        "--same-time-case", nargs=3, metavar=("ROOT", "REPLY", "PARENT"), action="append"
    )
    prior = parser.add_mutually_exclusive_group(required=True)
    for step, (name, _, flag) in PRIOR.items():
        prior.add_argument(flag, dest=step.name, help=f"For {step.name}, read a {name} batch")
    args = parser.parse_args()
    try:
        selected = next(s for s in Step if getattr(args, s.name) is not None)
        chosen = args.reviewed_case or args.same_time_case
        if chosen and len(chosen) != 1:
            raise ValueError("Select only one reviewed case")
        case_type = SameTimeCase if args.same_time_case else ReviewedCase
        reviewed = case_type(*chosen[0]) if chosen else None
        run(args.run_id, getattr(args, selected.name), selected, reviewed)
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))
