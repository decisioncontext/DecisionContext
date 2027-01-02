"""The guides name real settings and routes, and the production setup passes the settings on."""
from __future__ import annotations

from pathlib import Path
import json
import re

import pytest

from app.config import Settings

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = {name.upper() for name in Settings.model_fields}


def _guides() -> dict[str, str]:
    paths = [ROOT / "README.md", ROOT / "SECURITY.md", *(ROOT / "docs").glob("*.md")]
    return {str(p.relative_to(ROOT)): p.read_text() for p in paths}


def test_documented_settings_reach_the_production_backend():
    named = {word for text in _guides().values() for word in re.findall(r"`([A-Z][A-Z0-9_]+)", text)} & SETTINGS
    compose = (ROOT / "docker-compose.yml").read_text()
    assert named and not {name for name in named if f"      {name}: " not in compose}


@pytest.mark.parametrize("name", ["README.md", "agents-mcp.md", "agent-test-results.md", "api.md", "getting-started.md", "deployment.md"])
def test_local_links_in_guides_work(name: str):
    folder = ROOT if name == "README.md" else ROOT / "docs"
    links = re.findall(r"\]\((?!https?:|mailto:|#)([^)#\s]+)", (folder / name).read_text())
    assert not [link for link in links if not (folder / link).exists()]


def test_every_mcp_tool_is_documented():
    code = (ROOT / "backend/app/routers/mcp_server.py").read_text()
    tools = set(re.findall(r'"name": "([a-z]+_[a-z_]+)"', code))
    assert "record_decisions" in tools
    for guide in ("README.md", "docs/agents-mcp.md"):
        assert not {tool for tool in tools if f"| `{tool}` |" not in _guides()[guide]}, guide


def test_every_part_has_the_version_of_the_changelog():
    released = re.search(r"^## (\d+\.\d+\.\d+)", (ROOT / "CHANGELOG.md").read_text(), re.M).group(1)
    assert f'version="{released}"' in (ROOT / "backend/app/main.py").read_text()
    for part in ("frontend", "desktop"):
        assert json.loads((ROOT / part / "package.json").read_text())["version"] == released, part
    listing = json.loads((ROOT / "server.json").read_text())
    assert listing["version"] == released
    assert len(listing["description"]) <= 100  # the limit of the MCP Registry
