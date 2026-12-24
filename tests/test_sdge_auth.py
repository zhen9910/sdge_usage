import json

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

import sdge_auth


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, service, key):
        return self.store.get((service, key))

    def set_password(self, service, key, value):
        self.store[(service, key)] = value

    def delete_password(self, service, key):
        self.store.pop((service, key), None)


DASHBOARD = "https://myenergycenter.com/portal/Dashboard/index"


class FakeTextMatch:
    def __init__(self, n):
        self.n = n

    def count(self):
        return self.n


class FakePage:
    """Login page that reaches the Dashboard after `reach_after` one-second ticks."""

    def __init__(self, wait_error=None, reach_after=1, throttled=False):
        self.wait_error = wait_error
        self.reach_after = reach_after
        self.throttled = throttled
        self.url = "https://myenergycenter.com/portal/PreLogin/Validate"
        self.visited = []
        self.ticks = 0

    def goto(self, url):
        self.visited.append(url)
        self.url = "https://myenergycenter.com/portal/PreLogin/Validate"
        self.ticks = 0

    def wait_for_load_state(self, *args, **kwargs):
        pass

    def wait_for_timeout(self, ms):
        if self.wait_error:
            raise self.wait_error
        self.ticks += 1
        if self.reach_after is not None and self.ticks >= self.reach_after:
            self.url = DASHBOARD

    def get_by_text(self, text):
        return FakeTextMatch(1 if self.throttled else 0)


class FakeContext:
    def __init__(self, page):
        self.pages = [page]
        self.closed = False

    def cookies(self):
        return [{"name": "sid", "value": "abc"}]

    def close(self):
        self.closed = True


class FakePlaywrightCM:
    def __enter__(self):
        return object()

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(sdge_auth, "SESSION_FILE", tmp_path / ".sdge_session.json")
    monkeypatch.setattr(sdge_auth, "PROFILE_DIR", tmp_path / ".sdge_profile")
    monkeypatch.setattr(sdge_auth, "keyring", FakeKeyring())
    monkeypatch.setattr(sdge_auth, "LOGIN_STATE_FILE", tmp_path / ".sdge_login_state.json")


def _fake_browser(monkeypatch, page):
    context = FakeContext(page)
    monkeypatch.setattr(sdge_auth, "sync_playwright", lambda: FakePlaywrightCM())
    monkeypatch.setattr(sdge_auth, "open_context", lambda p, headless: context)
    return context


def test_credentials_roundtrip():
    assert sdge_auth.load_credentials() is None
    sdge_auth.save_credentials("u", "p")
    assert sdge_auth.load_credentials() == ("u", "p")
    sdge_auth.delete_credentials()
    assert sdge_auth.load_credentials() is None


def test_save_cookies_writes_0600():
    sdge_auth.save_cookies(FakeContext(FakePage()))
    assert json.loads(sdge_auth.SESSION_FILE.read_text()) == [{"name": "sid", "value": "abc"}]
    assert sdge_auth.SESSION_FILE.stat().st_mode & 0o777 == 0o600
    assert sdge_auth.session_exists() is True


def test_clear_session_removes_file_and_profile():
    sdge_auth.SESSION_FILE.write_text("[]")
    sdge_auth.PROFILE_DIR.mkdir()
    (sdge_auth.PROFILE_DIR / "Cookies").write_text("x")
    sdge_auth.clear_session()
    assert not sdge_auth.SESSION_FILE.exists()
    assert not sdge_auth.PROFILE_DIR.exists()


def test_login_maps_timeout_to_cancelled(monkeypatch):
    _fake_browser(monkeypatch, FakePage(reach_after=None))
    with pytest.raises(sdge_auth.LoginCancelled, match="timed out"):
        sdge_auth.login(timeout_s=0)
    assert not sdge_auth.SESSION_FILE.exists()


def test_login_maps_closed_window_to_cancelled(monkeypatch):
    _fake_browser(monkeypatch, FakePage(wait_error=PlaywrightError("Target page, context or browser has been closed")))
    with pytest.raises(sdge_auth.LoginCancelled, match="closed"):
        sdge_auth.login()


def test_login_success_saves_cookies(monkeypatch):
    context = _fake_browser(monkeypatch, FakePage())
    sdge_auth.login()
    assert json.loads(sdge_auth.SESSION_FILE.read_text()) == [{"name": "sid", "value": "abc"}]
    assert context.closed is True


def test_login_autofills_saved_credentials(monkeypatch):
    page = FakePage()
    _fake_browser(monkeypatch, page)
    filled = []
    monkeypatch.setattr(sdge_auth, "_autofill", lambda pg, u, p, submit: filled.append((u, p)))
    sdge_auth.login()
    assert filled == []
    sdge_auth.save_credentials("me", "secret")
    sdge_auth.login()
    assert filled == [("me", "secret")]


class FakeLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    def count(self):
        return 1 if self.selector in self.page.present else 0

    def wait_for(self, state, timeout):
        if self.selector not in self.page.present:
            raise PlaywrightTimeoutError("not visible")

    def fill(self, value, timeout=None):
        self.page.typed.append((self.selector, "fill", value))

    def press_sequentially(self, value, delay=None, timeout=None):
        self.page.typed.append((self.selector, "type", value))

    def is_checked(self, timeout=None):
        if self.selector not in self.page.present:
            raise PlaywrightTimeoutError("no such checkbox")
        return False

    def click(self, timeout=None):
        if self.selector not in self.page.present:
            raise PlaywrightTimeoutError("no such element")
        self.page.typed.append((self.selector, "click", True))


class FormPage:
    def __init__(self, present):
        self.present = present
        self.typed = []

    def locator(self, selector):
        return FakeLocator(self, selector)

    def evaluate(self, script):
        return None  # page exposes no captcha version


def test_autofill_types_into_sdge_login_fields():
    page = FormPage(present={"#usernamex", "#passwordx"})
    sdge_auth._autofill(page, "me@example.com", "secret")
    assert ("#usernamex", "type", "me@example.com") in page.typed
    assert ("#passwordx", "type", "secret") in page.typed


def test_autofill_never_targets_hidden_user_fields():
    assert "visible=true" in sdge_auth._USERNAME_FALLBACK
    assert "visible=true" in sdge_auth._PASSWORD_FALLBACK


class SubmitPage(FormPage):
    def __init__(self, captcha_version):
        super().__init__(present={"#usernamex", "#passwordx", "#btnlogin"})
        self.captcha_version = captcha_version
        self.clicked = []

    def evaluate(self, script):
        return self.captcha_version

    def click(self, selector, timeout=None):
        self.clicked.append(selector)


def test_autofill_submits_when_recaptcha_is_invisible_v3():
    page = SubmitPage(captcha_version="3")
    sdge_auth._autofill(page, "me@example.com", "secret")
    assert page.clicked == ["#btnlogin"]


def test_autofill_does_not_submit_for_visible_captcha():
    page = SubmitPage(captcha_version="2")
    sdge_auth._autofill(page, "me@example.com", "secret")
    assert page.clicked == []


def test_autofill_does_not_submit_if_fields_missing():
    page = SubmitPage(captcha_version="3")
    page.present = {"#btnlogin"}
    sdge_auth._autofill(page, "me@example.com", "secret")
    assert page.clicked == []


def test_login_returns_as_soon_as_dashboard_url_appears(monkeypatch):
    # No waiting for the Dashboard's slow "load" event.
    page = FakePage(reach_after=2)
    _fake_browser(monkeypatch, page)
    sdge_auth.login()
    assert page.ticks == 2


def test_login_stops_when_sdge_refuses(monkeypatch):
    _fake_browser(monkeypatch, FakePage(reach_after=None, throttled=True))
    with pytest.raises(sdge_auth.LoginRefused, match="unable to process"):
        sdge_auth.login()


def test_login_refused_is_a_cancellation():
    assert issubclass(sdge_auth.LoginRefused, sdge_auth.LoginCancelled)


def test_auto_submit_has_15_minute_cooldown(monkeypatch):
    from datetime import datetime, timedelta
    submits = []
    monkeypatch.setattr(sdge_auth, "_autofill", lambda pg, u, p, submit: submits.append(submit))
    sdge_auth.save_credentials("me", "secret")
    _fake_browser(monkeypatch, FakePage())
    sdge_auth.login()
    sdge_auth.login()
    assert submits == [True, False]
    sdge_auth.LOGIN_STATE_FILE.write_text(json.dumps({"last_submit": (datetime.now() - timedelta(minutes=16)).isoformat()}))
    sdge_auth.login()
    assert submits[-1] is True


def test_autofill_respects_submit_false():
    page = SubmitPage(captcha_version="3")
    sdge_auth._autofill(page, "me@example.com", "secret", submit=False)
    assert page.clicked == []


def test_autofill_ticks_remember_me_before_submitting():
    page = SubmitPage(captcha_version="3")
    page.present |= {"#rmbrmer", "label[for=rmbrmer]"}
    sdge_auth._autofill(page, "me@example.com", "secret")
    assert ("label[for=rmbrmer]", "click", True) in page.typed
    assert page.clicked == ["#btnlogin"]


def test_autofill_submits_even_without_remember_me_checkbox():
    page = SubmitPage(captcha_version="3")  # no #rmbrmer on the page
    sdge_auth._autofill(page, "me@example.com", "secret")
    assert page.clicked == ["#btnlogin"]


def test_manual_login_leaves_the_form_to_the_user(monkeypatch):
    # FakePage has no locator(), so also fail loudly if autofill is attempted.
    monkeypatch.setattr(sdge_auth, "_autofill", lambda *a, **k: pytest.fail("manual login must not autofill"))
    sdge_auth.save_credentials("me", "secret")
    _fake_browser(monkeypatch, FakePage())
    sdge_auth.login(manual=True)
    assert sdge_auth.session_exists()
    assert not sdge_auth.LOGIN_STATE_FILE.exists()  # no automatic submit to cool down from


def test_refused_automatic_login_suggests_manual(monkeypatch):
    _fake_browser(monkeypatch, FakePage(reach_after=None, throttled=True))
    with pytest.raises(sdge_auth.LoginRefused, match="login --manual"):
        sdge_auth.login()


def test_refused_manual_login_says_to_wait(monkeypatch):
    _fake_browser(monkeypatch, FakePage(reach_after=None, throttled=True))
    with pytest.raises(sdge_auth.LoginRefused, match="few hours") as e:
        sdge_auth.login(manual=True)
    assert "--manual" not in str(e.value)
