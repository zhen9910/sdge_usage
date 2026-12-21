from pathlib import Path

import sdge_paths


def test_app_home_defaults_to_application_support(monkeypatch):
    monkeypatch.delenv("SDGE_USAGE_HOME", raising=False)
    assert sdge_paths.app_home() == Path.home() / "Library" / "Application Support" / "sdge-usage"


def test_app_home_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("SDGE_USAGE_HOME", str(tmp_path / "custom"))
    assert sdge_paths.app_home() == tmp_path / "custom"


def test_state_paths_live_under_home(tmp_path):
    p = sdge_paths.state_paths(tmp_path)
    assert p == {
        "session": tmp_path / "session.json",
        "profile": tmp_path / "chrome-profile",
        "login_state": tmp_path / "login_state.json",
        "db": tmp_path / "usage.db",
    }


def _make_legacy(repo: Path) -> None:
    (repo / "data").mkdir(parents=True)
    (repo / ".sdge_session.json").write_text("[]")
    (repo / ".sdge_profile").mkdir()
    (repo / ".sdge_profile" / "Cookies").write_text("c")
    (repo / ".sdge_login_state.json").write_text("{}")
    (repo / "data" / "usage.db").write_text("db")


def test_migrate_moves_legacy_files(tmp_path):
    repo, home = tmp_path / "repo", tmp_path / "home"
    _make_legacy(repo)
    moved = sdge_paths.migrate_legacy_state(repo, home)
    assert sorted(moved) == ["db", "login_state", "profile", "session"]
    p = sdge_paths.state_paths(home)
    assert p["session"].read_text() == "[]"
    assert (p["profile"] / "Cookies").read_text() == "c"
    assert p["db"].read_text() == "db"
    assert not (repo / ".sdge_session.json").exists()
    assert not (repo / ".sdge_profile").exists()


def test_migrate_never_overwrites_existing_state(tmp_path):
    repo, home = tmp_path / "repo", tmp_path / "home"
    _make_legacy(repo)
    home.mkdir()
    (home / "session.json").write_text("new")
    moved = sdge_paths.migrate_legacy_state(repo, home)
    assert "session" not in moved
    assert (home / "session.json").read_text() == "new"
    assert (repo / ".sdge_session.json").exists()  # left in place, not lost


def test_migrate_nothing_to_do(tmp_path):
    assert sdge_paths.migrate_legacy_state(tmp_path / "repo", tmp_path / "home") == []


def test_auth_and_cli_use_app_home_paths():
    import sdge_auth
    import sdge_cli
    assert sdge_auth.SESSION_FILE == sdge_paths.PATHS["session"]
    assert sdge_auth.PROFILE_DIR == sdge_paths.PATHS["profile"]
    assert sdge_auth.LOGIN_STATE_FILE == sdge_paths.PATHS["login_state"]
    assert sdge_cli.DB_PATH == sdge_paths.PATHS["db"]


def test_save_cookies_creates_private_home(tmp_path, monkeypatch):
    import sdge_auth

    class Ctx:
        def cookies(self):
            return []

    home = tmp_path / "fresh-home"
    monkeypatch.setattr(sdge_auth, "SESSION_FILE", home / "session.json")
    sdge_auth.save_cookies(Ctx())
    assert (home / "session.json").exists()
    assert home.stat().st_mode & 0o777 == 0o700
