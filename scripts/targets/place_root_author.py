"""Run one reviewed placement step (A1, A2 or A3) in an isolated Tangshan batch."""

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

from opinion_morality import missing_authors, reviewed_tree, root_author, workspace
from opinion_morality.root_author import Step
from opinion_morality.ts_context import Row
from opinion_morality.workspace import initialize, plan, sha256, verify_sources

ROOT = Path(__file__).resolve().parents[2]
A1_SCOPE = "unplaced_parentless_no_match_target_only_at_root"
A2_SCOPE = "unplaced_parentless_no_match_target_only_at_focus"
PRIOR = {
    Step.A1: ("placeholders", "base_unplaced_positive", "--placeholder-run-id"),
    Step.A2: ("root_author", A1_SCOPE, "--root-author-run-id"),
    Step.A3: ("self_reply", A2_SCOPE, "--self-reply-run-id"),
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


def run(run_id: str, batch: str, step: Step) -> None:
    start = time.perf_counter()
    started = datetime.now(UTC)
    folder, pins = sources(batch, step)
    paths = initialize(ROOT, "ts", run_id)
    output = ROOT / paths["processed"]
    stage = ROOT / paths["00_prepare"]
    config = ROOT / paths["config"]
    name = step.value
    flag = PRIOR[step][2]
    log = ROOT / paths["logs"] / f"{name}.json"
    settings = yaml.safe_load(config.read_text(encoding="utf8"))
    if step == Step.A3:
        selection = dict(
            self_reply_run_id=batch, scope="unplaced_parentless_no_match_incomplete_authors"
        )
        rules: Row = dict(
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
        f"--run-id {run_id} {flag} {batch}",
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
        stats = root_author.export(folder, output, step=step)
        meta["counts"] = stats
        report = stage / f"{name}.md"
        render = {
            Step.A1: root_author.report,
            Step.A2: root_author.self_report,
            Step.A3: root_author.a3_report,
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
    prior = parser.add_mutually_exclusive_group(required=True)
    for step, (name, _, flag) in PRIOR.items():
        prior.add_argument(flag, dest=step.name, help=f"For {step.name}, read a {name} batch")
    args = parser.parse_args()
    try:
        selected = next(s for s in Step if getattr(args, s.name) is not None)
        run(args.run_id, getattr(args, selected.name), selected)
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))
