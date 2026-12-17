import json
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest
import yaml

import opinion_morality
from opinion_morality.workspace import (
    SOURCES,
    TEMPLATE,
    WORKFLOW,
    initialize,
    plan,
    sha256,
    verify_sources,
)

ROOT = Path(__file__).resolve().parents[1]


def test_installed_package() -> None:
    assert opinion_morality.__version__ == version("opinion-morality-simulation")
    assert Path(opinion_morality.__file__).samefile(ROOT / "src/opinion_morality/__init__.py")


def test_unexpected_file_as_directory(project: Path) -> None:
    (project / "outputs").write_bytes(b"do not replace")
    with pytest.raises(NotADirectoryError):
        initialize(project, "ts", "sample")
    assert (project / "outputs").read_bytes() == b"do not replace"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "合成 工作区"
    for path in (WORKFLOW, TEMPLATE, SOURCES):
        (root / path).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / path, root / path)
    return root


def test_init_is_scoped_and_non_destructive(project: Path) -> None:
    paths = plan(project, "ts", "batch_01")
    assert not (project / "data").exists()
    assert not (project / "outputs").exists()
    assert paths["holdout"].parent != paths["cases"].parent
    assert paths["01_sampling"] == Path("outputs/runs/ts/batch_01/01_sampling")
    assert initialize(project, "ts", "batch_01") == paths
    for key, path in paths.items():
        if key != "config":
            assert (project / path).is_dir()
    assert not (project / "data/raw").exists()
    config = yaml.safe_load((project / paths["config"]).read_text(encoding="utf-8"))
    assert config["event"] == "ts"
    assert config["sampling"]["embedding_model"] is None
    assert config["sampling"]["candidate_count"] is None
    assert config["reference"]["holdout_size"] is None
    assert config["extraction"]["provider"] is None
    layout = project / paths["run"] / "layout.json"
    meta = json.loads(layout.read_text(encoding="utf-8"))
    assert meta["status"] == "prepared"
    assert meta["setup_sha256"][WORKFLOW.as_posix()] == sha256(project / WORKFLOW)
    evidence = project / paths["cases"] / "manual.json"
    evidence.write_text("人工复核", encoding="utf-8")
    with pytest.raises(FileExistsError):
        initialize(project, "ts", "batch_01")
    assert evidence.read_text(encoding="utf-8") == "人工复核"
    other = initialize(project, "xa", "batch_01")
    assert set(other.values()).isdisjoint(paths.values())


def test_conflict_found_before_creation(project: Path) -> None:
    (project / "data/processed/xz/old").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        initialize(project, "xz", "old")
    assert not (project / "outputs").exists()


@pytest.mark.parametrize(
    "invalid", ["", ".", "..", "../raw", "/tmp", "c:\\temp", "a/b", "aux", "con", "x" * 49]
)
def test_unsafe_names(project: Path, invalid: str) -> None:
    with pytest.raises(ValueError):
        initialize(project, "ts", invalid)


def test_invalid_event_and_stage(project: Path) -> None:
    with pytest.raises(ValueError):
        initialize(project, "missing", "b")
    (project / WORKFLOW).write_text("events: {ts: example}\nstages: [run]\n", encoding="utf-8")
    with pytest.raises(ValueError):
        initialize(project, "ts", "b")


def test_redirected_output(project: Path) -> None:
    raw = project / "data/raw"
    raw.mkdir(parents=True)
    try:
        (project / "outputs").symlink_to(raw, target_is_directory=True)
    except OSError:
        if sys.platform == "win32":
            subprocess.run(
                ["cmd.exe", "/c", "mklink", "/J", str(project / "outputs"), str(raw)], check=True
            )
        else:
            raise
    with pytest.raises(ValueError, match="redirected"):
        initialize(project, "ts", "batch")
    assert not list(raw.iterdir())


def test_verify_sources(project: Path) -> None:
    file = project / "data/raw/ts/synthetic.xlsx"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"synthetic")
    manifest = project / SOURCES
    line = f"{sha256(file)}  data/raw/ts/synthetic.xlsx\n"
    manifest.write_text(line, encoding="utf-8")
    verify_sources(project)
    file.write_bytes(b"changed")
    with pytest.raises(ValueError, match="mismatch"):
        verify_sources(project)
    file.unlink()
    with pytest.raises(ValueError, match="mismatch"):
        verify_sources(project)
    manifest.write_text(line * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid manifest"):
        verify_sources(project)


def test_excel_owner_file_only_for_a_listed_workbook(project: Path) -> None:
    book = project / "data/raw/ts/book.xlsx"
    book.parent.mkdir(parents=True)
    book.write_bytes(b"example")
    (project / SOURCES).write_text(f"{sha256(book)}  data/raw/ts/book.xlsx\n", encoding="utf-8")
    lock = book.with_name("~$book.xlsx")
    lock.write_bytes(b"x" * 165)
    verify_sources(project)
    lock.write_bytes(b"x" * 4096)
    with pytest.raises(ValueError, match="mismatch"):
        verify_sources(project)
    lock.unlink()
    book.with_name("~$unlisted.xlsx").write_bytes(b"x" * 165)
    with pytest.raises(ValueError, match="mismatch"):
        verify_sources(project)


def test_layout_cli(project: Path) -> None:
    script = project / "scripts/workspace.py"
    script.parent.mkdir()
    shutil.copyfile(ROOT / "scripts/workspace.py", script)
    cmd = [sys.executable, str(script), "init", "--event", "ts", "--run-id", "dry"]
    subprocess.run(cmd, check=True, cwd=project.parent)
    assert (project / "outputs/runs/ts/dry/layout.json").exists()
    assert subprocess.run(cmd, check=False, cwd=project.parent).returncode != 0


def test_missing_manifest_fails_before_creation(project: Path) -> None:
    (project / SOURCES).unlink()
    with pytest.raises(FileNotFoundError):
        initialize(project, "ts", "preview")
    assert not (project / "outputs").exists()
