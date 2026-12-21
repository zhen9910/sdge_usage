"""Packaging checks for the Claude Code plugin layout."""
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "sdge-usage"


def test_skill_md_is_portable():
    text = (SKILL_DIR / "SKILL.md").read_text()
    assert text.startswith("---\nname: sdge-usage\n")
    assert "/Users/" not in text and "{{" not in text
    assert "scripts/sdge" in text


def test_wrapper_script_runs_cli_with_uv():
    wrapper = SKILL_DIR / "scripts" / "sdge"
    assert os.access(wrapper, os.X_OK)
    text = wrapper.read_text()
    assert text.startswith("#!/usr/bin/env bash")
    assert "uv run" in text and "sdge_cli.py" in text


def test_cli_declares_inline_dependencies():
    text = (ROOT / "src" / "sdge_cli.py").read_text()
    block = re.search(r"# /// script\n(.*?)# ///", text, re.S)
    assert block, "missing PEP 723 block"
    for dep in ("openpyxl", "holidays", "playwright", "keyring"):
        assert f'"{dep}' in block.group(1)


def test_plugin_and_marketplace_manifests():
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    assert plugin["name"] == "sdge-usage"
    assert market["name"] == "sdge-usage"
    assert market["plugins"][0]["name"] == "sdge-usage"
    assert market["plugins"][0]["source"] == "./"


def test_install_script_is_executable():
    assert os.access(ROOT / "install.sh", os.X_OK)


def test_install_script_ships_only_committed_files():
    # A folder marketplace is copied wholesale (.env included), so install.sh
    # must install from a `git archive` export, never from the working tree.
    text = (ROOT / "install.sh").read_text()
    assert "git -C \"$REPO\" archive HEAD" in text
    assert 'marketplace add "$REPO"' not in text


def test_repo_layout_keeps_code_out_of_root():
    assert not list(ROOT.glob("*.py")), "Python files belong in src/ or tests/"
    assert (ROOT / "src" / "sdge_cli.py").exists()
    assert "src/sdge_cli.py" in (SKILL_DIR / "scripts" / "sdge").read_text()
