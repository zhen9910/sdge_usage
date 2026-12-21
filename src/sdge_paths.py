"""Where sdge-usage keeps its per-user state.

State lives outside the code so a plugin update or reinstall keeps the SDGE
session and the readings cache. Default:
    ~/Library/Application Support/sdge-usage/
Override with the SDGE_USAGE_HOME environment variable.
"""

import os
import shutil
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent  # repo root (this file is in src/)

# Pre-plugin versions kept state next to the code.
_LEGACY = {
    "session": ".sdge_session.json",
    "profile": ".sdge_profile",
    "login_state": ".sdge_login_state.json",
    "db": "data/usage.db",
}


def app_home() -> Path:
    override = os.environ.get("SDGE_USAGE_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / "sdge-usage"


def state_paths(home: Path) -> dict[str, Path]:
    return {
        "session": home / "session.json",
        "profile": home / "chrome-profile",
        "login_state": home / "login_state.json",
        "db": home / "usage.db",
    }


def migrate_legacy_state(repo: Path, home: Path) -> list[str]:
    """Move pre-plugin state files from `repo` into `home`; never overwrite.

    Returns the keys that were moved.
    """
    targets = state_paths(home)
    moved = []
    for key, rel in _LEGACY.items():
        src, dst = repo / rel, targets[key]
        if src.exists() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.move(str(src), str(dst))
            moved.append(key)
    return moved


HOME = app_home()
PATHS = state_paths(HOME)
