"""Plan and provision isolated, project-relative batch paths without running a model."""

import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path("configs/workflows/targets.yaml")
TEMPLATE = Path("configs/targets.template.yaml")
SOURCES = Path("configs/raw.sha256")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_sources(root: Path) -> None:
    """Check the local XLSX inventory without opening any workbook for writing."""
    expected = {}
    for line in (root / SOURCES).read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        if name in expected or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError(f"Invalid manifest entry: {name}")
        expected[name] = digest
    actual = {}
    for path in (root / "data/raw").rglob("*"):
        if not path.is_file() or path.suffix.lower() != ".xlsx":
            continue
        relative = path.relative_to(root)
        name = relative.as_posix()
        # Excel holds its small owner file open. Never skip a manifest entry.
        if (
            name not in expected
            and path.name.startswith("~$")
            and relative.with_name(path.name[2:]).as_posix() in expected
            and path.stat().st_size == 165
        ):
            continue
        actual[name] = sha256(path)
    changes = sorted(
        name for name in expected.keys() | actual.keys() if actual.get(name) != expected.get(name)
    )
    if not expected or changes:
        raise ValueError(f"Raw workbook inventory mismatch: {changes}")


def _check_name(name: str) -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", name) or re.fullmatch(
        r"con|prn|aux|nul|com[1-9]|lpt[1-9]", name
    ):
        raise ValueError(f"Invalid path component: {name!r}")


def _check_path(root: Path, relative: Path) -> None:
    # Check ancestors too. Junctions on Windows can otherwise redirect a write to raw/.
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink() or current.resolve() != current:
            raise ValueError(f"Path redirected: {relative}")
        if current.exists() and current != root / relative and not current.is_dir():
            raise NotADirectoryError(current)


def plan(root: Path, event: str, run_id: str) -> dict[str, Path]:
    """Build a path map. No directories are created by this operation."""
    root = root.resolve()
    spec = yaml.safe_load((root / WORKFLOW).read_text(encoding="utf-8"))
    _check_name(event)
    _check_name(run_id)
    if event not in spec["events"]:
        raise ValueError(f"Unknown event: {event}")
    run = Path("outputs/runs") / event / run_id
    paths = {
        "config": Path("configs/experiments") / event / f"{run_id}.yaml",
        "interim": Path("data/interim") / event / run_id,
        "processed": Path("data/processed") / event / run_id,
        "run": run,
        "logs": run / "logs",
    }
    for name in ("profiles", "codebooks", "cases", "holdout"):
        paths[name] = Path("data/reference") / event / name / run_id
    for stage in spec["stages"]:
        _check_name(stage)
        if stage in paths or not re.fullmatch(r"[0-9]{2}_[a-z_]+", stage):
            raise ValueError(f"Duplicate or invalid stage: {stage}")
        paths[stage] = run / stage
    for relative in paths.values():
        _check_path(root, relative)
    return paths


def initialize(root: Path, event: str, run_id: str) -> dict[str, Path]:
    """Reserve new paths exclusively. Never treat preparation as a completed run."""
    root = root.resolve()
    paths = plan(root, event, run_id)
    for relative in paths.values():
        if (root / relative).exists():
            raise FileExistsError(relative)
    template = yaml.safe_load((root / TEMPLATE).read_text(encoding="utf-8"))
    template.update(event=event, run_id=run_id)
    fingerprints = {path.as_posix(): sha256(root / path) for path in (WORKFLOW, TEMPLATE, SOURCES)}
    config = root / paths["config"]
    (root / paths["run"]).mkdir(parents=True)
    config.parent.mkdir(parents=True, exist_ok=True)
    with config.open("x", encoding="utf-8", newline="\n") as stream:
        yaml.safe_dump(template, stream, allow_unicode=True, sort_keys=False)
    for key, relative in paths.items():
        if key not in {"config", "run"}:
            (root / relative).mkdir(parents=True)
    meta: dict[str, Any] = {
        "status": "prepared",
        "created_utc": datetime.now(UTC).isoformat(),
        "event": event,
        "run_id": run_id,
        "paths": {k: v.as_posix() for k, v in paths.items()},
        "setup_sha256": fingerprints,
        "python": sys.version.split()[0],
    }
    with (root / paths["run"] / "layout.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return paths
