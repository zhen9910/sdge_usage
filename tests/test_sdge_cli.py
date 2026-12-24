from datetime import date, datetime, timedelta

import pytest

import sdge_auth
import sdge_cli
from sdge_fetch import PortalChanged
from usage_store import UsageStore

TODAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 9, 0)


def make_csv(start: date, end: date, available: set[date]) -> bytes:
    """A Green Button-style CSV with 00:00 and 23:45 readings for each available day."""
    lines = [
        "Name,Test User",
        "Meter Number,0012345",
        f"Reading Start,{start:%m/%d/%Y}",
        f"Reading End,{end:%m/%d/%Y}",
        "Total Usage,0",
        "Meter Number,Date,Start Time,Duration,Consumption,Generation,Net",
    ]
    d = start
    while d <= end:
        if d in available:
            lines.append(f"0012345,{d:%m/%d/%Y},12:00 AM,15,1,0,1.0")
            lines.append(f"0012345,{d:%m/%d/%Y},11:45 PM,15,0,0,0.5")
        d += timedelta(days=1)
    return ("﻿" + "\n".join(lines)).encode("utf-8")


class FakePortal:
    def __init__(self, labels=None, available=None, enter_error=None):
        self.labels = labels or ["Nov 12", "Dec 11"]
        self.available = available if available is not None else set()
        self.enter_error = enter_error
        self.opened = 0
        self.label_calls = 0
        self.downloads = []

    def factory(self):
        return self

    def __enter__(self):
        self.opened += 1
        if self.enter_error:
            raise self.enter_error
        return self

    def __exit__(self, *exc):
        return False

    def bill_end_labels(self):
        self.label_calls += 1
        return self.labels

    def download_csv(self, start, end):
        self.downloads.append((start, end))
        return make_csv(start, end, self.available)


def days(start: date, end: date) -> set[date]:
    return {start + timedelta(days=i) for i in range((end - start).days + 1)}


def complete_day_readings(start: date, end: date):
    return [
        (datetime.combine(d, datetime.min.time()).replace(hour=h, minute=m), kwh)
        for d in sorted(days(start, end))
        for h, m, kwh in ((0, 0, 1.0), (23, 45, 0.5))
    ]


@pytest.fixture
def store(tmp_path):
    return UsageStore(tmp_path / "usage.db")


def run(store, portal, **kwargs):
    args = {"start": None, "end": None, "cycle": None, "today": TODAY, "now": NOW,
            "portal_factory": portal.factory, **kwargs}
    return sdge_cli.get_usage(store, **args)


def test_cycle_current_uses_cached_bill_ends(store):
    store.set_bill_ends([date(2026, 11, 12), date(2026, 12, 11)])
    portal = FakePortal(available=days(date(2026, 12, 12), date(2026, 12, 18)))
    result = run(store, portal, cycle="current")
    assert (result["start"], result["end"]) == ("2026-12-12", "2026-12-20")
    assert portal.label_calls == 0


def test_cycle_refreshes_stale_bill_ends(store):
    portal = FakePortal(labels=["Oct 13", "Nov 12", "Dec 11"])
    result = run(store, portal, cycle="previous")
    assert (result["start"], result["end"]) == ("2026-11-13", "2026-12-11")
    assert portal.label_calls == 1
    assert portal.opened == 1  # labels and download share one portal session
    assert store.bill_ends()[-1] == date(2026, 12, 11)


def test_fetches_only_missing_span(store):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 12), date(2026, 12, 15)))
    portal = FakePortal(available=days(date(2026, 12, 16), date(2026, 12, 18)))
    result = run(store, portal, start=date(2026, 12, 12), end=date(2026, 12, 18))
    assert portal.downloads == [(date(2026, 12, 16), date(2026, 12, 18))]
    assert result["source"] == "sdge"
    assert result["meter_number"] == "12345"
    assert result["data_through"] == "2026-12-18"
    assert result["total_kwh"] == 7 * 1.5
    assert len(result["daily"]) == 7
    assert result["warnings"] == []
    assert result["recommendation"]["recommended_period"] == "Super Off-Peak"


def test_all_cached_no_portal(store):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 1), date(2026, 12, 5)))
    portal = FakePortal()
    result = run(store, portal, start=date(2026, 12, 1), end=date(2026, 12, 5))
    assert portal.opened == 0
    assert result["source"] == "cache"


def test_lagging_days_not_refetched_within_6h(store):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 12), date(2026, 12, 17)))
    portal = FakePortal(available=set())  # SDGE has nothing yet for 12/18-12/19
    first = run(store, portal, start=date(2026, 12, 12), end=date(2026, 12, 20))
    assert portal.downloads == [(date(2026, 12, 18), date(2026, 12, 19))]
    assert any("2026-12-18" in w and "lag" in w for w in first["warnings"])
    assert first["data_through"] == "2026-12-17"

    second = run(store, portal, start=date(2026, 12, 12), end=date(2026, 12, 20), now=NOW + timedelta(hours=1))
    assert len(portal.downloads) == 1
    assert second["warnings"] == first["warnings"]

    run(store, portal, start=date(2026, 12, 12), end=date(2026, 12, 20), refresh=True)
    assert len(portal.downloads) == 2


def test_future_end_clamped(store):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 15), date(2026, 12, 19)))
    result = run(store, FakePortal(), start=date(2026, 12, 15), end=date(2026, 12, 25))
    assert result["end"] == "2026-12-20"
    assert any("clamped" in w for w in result["warnings"])


def test_future_start_is_error(store):
    with pytest.raises(ValueError):
        run(store, FakePortal(), start=date(2026, 12, 21), end=date(2026, 12, 22))


# ── main(): argument handling and exit codes ─────────────────────────────────

def call_main(argv, store, portal, capsys):
    code = sdge_cli.main(argv, store=store, today=TODAY, now=NOW, portal_factory=portal.factory)
    return code, capsys.readouterr()


def test_from_after_to_is_error(store, capsys):
    portal = FakePortal()
    code, out = call_main(["usage", "--from", "2026-12-10", "--to", "2026-12-01"], store, portal, capsys)
    assert code == 1
    assert out.err.startswith("ERROR bad_input")
    assert portal.opened == 0


def test_malformed_date_is_error(store, capsys):
    code, out = call_main(["usage", "--from", "12/01/2026", "--to", "2026-12-05"], store, FakePortal(), capsys)
    assert code == 1
    assert out.err.startswith("ERROR bad_input")


def test_usage_requires_range(store, capsys):
    code, out = call_main(["usage", "--from", "2026-12-01"], store, FakePortal(), capsys)
    assert code == 1


def test_usage_json_output(store, capsys):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 1), date(2026, 12, 2)))
    code, out = call_main(["usage", "--from", "2026-12-01", "--to", "2026-12-02", "--json"], store, FakePortal(), capsys)
    assert code == 0
    import json
    data = json.loads(out.out)
    assert data["total_kwh"] == 3.0
    assert data["start"] == "2026-12-01"


def test_usage_text_output(store, capsys):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 1), date(2026, 12, 2)))
    code, out = call_main(["usage", "--from", "2026-12-01", "--to", "2026-12-02"], store, FakePortal(), capsys)
    assert code == 0
    assert "Super Off-Peak" in out.out and "3.0" in out.out


def test_session_expired_exit_2(store, capsys):
    portal = FakePortal(enter_error=sdge_auth.SessionExpired("expired"))
    code, out = call_main(["usage", "--from", "2026-12-01", "--to", "2026-12-02"], store, portal, capsys)
    assert code == 2
    assert out.err.startswith("ERROR session_expired")


def test_portal_changed_exit_3(store, capsys):
    portal = FakePortal(enter_error=PortalChanged("no labels"))
    code, out = call_main(["usage", "--cycle", "current"], store, portal, capsys)
    assert code == 3
    assert out.err.startswith("ERROR portal_changed")


def test_login_success_exit_0(store, capsys, monkeypatch):
    monkeypatch.setattr(sdge_auth, "login", lambda **kw: None)
    code, out = call_main(["login"], store, FakePortal(), capsys)
    assert code == 0
    assert "Logged in to SDGE" in out.out


@pytest.mark.parametrize("flags, manual", [([], False), (["--manual"], True)])
def test_login_manual_flag_reaches_login(store, capsys, monkeypatch, flags, manual):
    calls = []
    monkeypatch.setattr(sdge_auth, "login", lambda manual: calls.append(manual))
    code, out = call_main(["login", *flags], store, FakePortal(), capsys)
    assert code == 0
    assert calls == [manual]
    assert ("automatically" in out.out) is not manual


def test_login_cancelled_exit_4(store, capsys, monkeypatch):
    def cancelled(**kw):
        raise sdge_auth.LoginCancelled("Login window was closed")
    monkeypatch.setattr(sdge_auth, "login", cancelled)
    code, out = call_main(["login"], store, FakePortal(), capsys)
    assert code == 4
    assert out.err.startswith("ERROR login_cancelled")


def test_install_skill_command_removed(store, capsys):
    code, out = call_main(["install-skill"], store, FakePortal(), capsys)
    assert code == 1


class FakeStdin:
    def isatty(self):
        return False


def test_save_credentials_without_tty_uses_dialog(store, capsys, monkeypatch):
    answers = iter(["me@example.com", "secret"])
    calls = []

    def fake_run(cmd, capture_output, text):
        calls.append(cmd)
        import subprocess
        return subprocess.CompletedProcess(cmd, 0, stdout=next(answers) + "\n", stderr="")

    saved = []
    monkeypatch.setattr(sdge_cli.sys, "stdin", FakeStdin())
    monkeypatch.setattr(sdge_cli.subprocess, "run", fake_run)
    monkeypatch.setattr(sdge_auth, "save_credentials", lambda u, p: saved.append((u, p)))
    monkeypatch.setattr(sdge_auth, "login", lambda **kw: None)
    code, out = call_main(["login", "--save-credentials"], store, FakePortal(), capsys)
    assert code == 0
    assert saved == [("me@example.com", "secret")]
    assert calls[0][0] == "osascript"
    assert "hidden answer" in " ".join(calls[1])


def test_save_credentials_dialog_cancel_exit_4(store, capsys, monkeypatch):
    import subprocess
    monkeypatch.setattr(sdge_cli.sys, "stdin", FakeStdin())
    monkeypatch.setattr(sdge_cli.subprocess, "run",
                        lambda cmd, capture_output, text: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="User canceled. (-128)"))
    monkeypatch.setattr(sdge_auth, "login", lambda **kw: pytest.fail("login must not run"))
    code, out = call_main(["login", "--save-credentials"], store, FakePortal(), capsys)
    assert code == 4
    assert out.err.startswith("ERROR login_cancelled")


class FailingDownloadPortal(FakePortal):
    def __init__(self, error, **kwargs):
        super().__init__(**kwargs)
        self.error = error

    def download_csv(self, start, end):
        self.downloads.append((start, end))
        raise self.error


def test_lag_only_download_failure_is_a_warning(store):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 12), date(2026, 12, 18)))
    portal = FailingDownloadPortal(PortalChanged("no download offered"))
    result = run(store, portal, start=date(2026, 12, 12), end=date(2026, 12, 20))
    assert portal.downloads == [(date(2026, 12, 19), date(2026, 12, 19))]
    assert any("lag" in w for w in result["warnings"])
    assert store.recently_attempted(date(2026, 12, 19), NOW) is True


def test_old_day_download_failure_still_raises(store):
    portal = FailingDownloadPortal(PortalChanged("no download offered"))
    with pytest.raises(PortalChanged):
        run(store, portal, start=date(2026, 12, 1), end=date(2026, 12, 3))


def test_cycle_with_duplicate_labels_has_valid_range(store):
    portal = FakePortal(labels=["Oct 13", "Oct 13", "Nov 12", "Nov 12", "Dec 11", "Dec 11"])
    result = run(store, portal, cycle="previous")
    assert (result["start"], result["end"]) == ("2026-11-13", "2026-12-11")


def test_cycle_bill_ends_not_rechecked_within_12h(store):
    store.set_bill_ends([date(2026, 11, 12)], checked_at=NOW - timedelta(hours=2))
    portal = FakePortal(labels=["Nov 12"])
    run(store, portal, cycle="current", today=date(2026, 12, 20))
    assert portal.label_calls == 0


def test_unexpected_browser_error_is_reported(store, capsys):
    from playwright.sync_api import Error as PlaywrightError
    portal = FakePortal(enter_error=PlaywrightError("net::ERR_INTERNET_DISCONNECTED"))
    code, out = call_main(["usage", "--from", "2026-12-01", "--to", "2026-12-02"], store, portal, capsys)
    assert code == 1
    assert out.err.startswith("ERROR browser_error")


def test_offline_never_opens_portal_and_reports_missing_days(store):
    store.set_bill_ends([date(2026, 11, 12), date(2026, 12, 11)])
    store.add_readings("12345", complete_day_readings(date(2026, 12, 12), date(2026, 12, 16)))
    portal = FakePortal(enter_error=sdge_auth.SessionExpired("expired"))
    result = run(store, portal, cycle="current", offline=True)
    assert portal.opened == 0
    assert result["source"] == "cache"
    assert result["data_through"] == "2026-12-16"
    assert result["total_kwh"] == 5 * 1.5
    assert any("2026-12-17 – 2026-12-20" in w and "not downloaded" in w for w in result["warnings"])


def test_offline_skips_stale_bill_end_refresh(store):
    store.set_bill_ends([date(2026, 10, 13), date(2026, 11, 12)])  # stale: would normally re-read
    portal = FakePortal()
    result = run(store, portal, cycle="current", offline=True)
    assert portal.opened == 0
    assert result["start"] == "2026-11-13"


def test_offline_without_cached_bill_ends_is_bad_input(store):
    with pytest.raises(ValueError, match="billing"):
        run(store, FakePortal(), cycle="current", offline=True)


def test_offline_flag_via_main(store, capsys):
    store.add_readings("12345", complete_day_readings(date(2026, 12, 1), date(2026, 12, 2)))
    portal = FakePortal(enter_error=sdge_auth.SessionExpired("expired"))
    code, out = call_main(["usage", "--from", "2026-12-01", "--to", "2026-12-03", "--offline", "--json"],
                          store, portal, capsys)
    assert code == 0
    assert portal.opened == 0
    assert '"source": "cache"' in out.out
