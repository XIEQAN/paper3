"""Check the project-local Codex entry points without invoking a live agent."""

import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_skill_routes_and_ui() -> None:
    routes = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    skills = list((ROOT / ".agents/skills").glob("*/SKILL.md"))
    assert skills
    for entry in skills:
        frontmatter = entry.read_text(encoding="utf-8").split("---", 2)[1]
        meta = yaml.safe_load(frontmatter)
        name = entry.parent.name
        assert meta["name"] == name and meta["description"]
        assert entry.relative_to(ROOT).as_posix() in routes
        ui = yaml.safe_load((entry.parent / "agents/openai.yaml").read_text(encoding="utf-8"))
        assert f"${name}" in ui["interface"]["default_prompt"]


def test_agent_configs() -> None:
    agents = ROOT / ".codex/agents"
    for role in ("paper3-code-reviewer", "paper3-tdd-guide"):
        config = tomllib.loads((agents / f"{role}.toml").read_text(encoding="utf-8"))
        assert config["name"] == role
        assert config["description"] and config["developer_instructions"]
