"""SDGE session management: the only module that touches login state.

State it owns (in sdge_paths.app_home(), ~/Library/Application Support/sdge-usage):
  session.json        cookies saved after each login and fetch, mode 0600.
                      SDGE's auth cookies are session cookies that Chrome
                      drops on restart, so they are carried here.
  chrome-profile/     persistent Chrome profile, so SDGE and reCAPTCHA see the
                      same trusted browser every time.
  macOS Keychain      optional username/password (service "sdge-usage"), used
                      to fill and submit the sign-in form. SDGE uses invisible
                      reCAPTCHA v3; any visible challenge or two-factor prompt
                      is left to the user.
"""

import json
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import keyring
from keyring.errors import PasswordDeleteError
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from sdge_paths import PATHS

BASE_URL = "https://myenergycenter.com/portal"
SESSION_FILE = PATHS["session"]
PROFILE_DIR = PATHS["profile"]
LOGIN_STATE_FILE = PATHS["login_state"]
LOGIN_TIMEOUT_S = 300
KEYCHAIN_SERVICE = "sdge-usage"
# SDGE throttles repeated sign-ins ("Sorry. We are unable to process your
# request at this time."). Auto-submit at most once per cooldown.
SUBMIT_COOLDOWN = timedelta(minutes=15)
_THROTTLE_TEXT = "unable to process your request"

# SDGE's sign-in form (PreLogin/Validate). The page also has hidden inputs such
# as #hdUserId, so generic fallbacks must be restricted to visible fields.
_USERNAME_FIELD = "#usernamex"
_PASSWORD_FIELD = "#passwordx"
_USERNAME_FALLBACK = "input[type=email], input[type=text][id*=user i] >> visible=true"
_PASSWORD_FALLBACK = "input[type=password] >> visible=true"
_LOGIN_BUTTON = "#btnlogin"
_REMEMBER_ME = "#rmbrmer"
_REMEMBER_ME_LABEL = "label[for=rmbrmer]"
# SDGE sets this hidden field to "3" for invisible, score-based reCAPTCHA.
_CAPTCHA_VERSION_JS = "() => document.getElementById('hdnEnabledCaptchaVersion')?.value ?? null"


class SessionExpired(Exception):
    """No saved session, or SDGE redirected to sign-in."""


class LoginCancelled(Exception):
    """The interactive login timed out or its window was closed."""


class LoginRefused(LoginCancelled):
    """SDGE refused the sign-in, typically because of too many recent attempts."""


# ── Browser context ──────────────────────────────────────────────────────────

def open_context(p, headless: bool):
    """Launch the persistent profile (real Chrome if installed) with saved cookies."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    kwargs = {"headless": headless, "accept_downloads": True}
    try:
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), channel="chrome", **kwargs)
    except PlaywrightError:
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), **kwargs)
    if SESSION_FILE.exists():
        context.add_cookies(json.loads(SESSION_FILE.read_text()))
    return context


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)


def save_cookies(context) -> None:
    _ensure_parent(SESSION_FILE)
    fd = os.open(SESSION_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(context.cookies(), f)
    os.chmod(SESSION_FILE, 0o600)


def session_exists() -> bool:
    return SESSION_FILE.exists()


def clear_session() -> None:
    SESSION_FILE.unlink(missing_ok=True)
    shutil.rmtree(PROFILE_DIR, ignore_errors=True)


# ── Keychain credentials ─────────────────────────────────────────────────────

def save_credentials(username: str, password: str) -> None:
    keyring.set_password(KEYCHAIN_SERVICE, "username", username)
    keyring.set_password(KEYCHAIN_SERVICE, "password", password)


def load_credentials() -> tuple[str, str] | None:
    username = keyring.get_password(KEYCHAIN_SERVICE, "username")
    password = keyring.get_password(KEYCHAIN_SERVICE, "password")
    if username and password:
        return username, password
    return None


def delete_credentials() -> None:
    for key in ("username", "password"):
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, key)
        except PasswordDeleteError:
            pass


# ── Interactive login ────────────────────────────────────────────────────────

def _type_into(page, selectors: tuple[str, str], value: str, wait_ms: int) -> bool:
    """Type value into the first selector that becomes visible; True on success."""
    for selector in selectors:
        field = page.locator(selector).first
        try:
            field.wait_for(state="visible", timeout=wait_ms)
        except PlaywrightTimeoutError:
            continue
        # Type key by key so the page's own input handlers see the value.
        field.press_sequentially(value, delay=20)
        return True
    return False


def _tick_remember_me(page) -> None:
    """Tick SDGE's "Remember me" box, hoping for a longer-lived session.

    The real checkbox is styled away by MDL (Playwright reports it outside the
    viewport), so click its label, as a person would.
    """
    try:
        if not page.locator(_REMEMBER_ME).first.is_checked(timeout=2_000):
            page.locator(_REMEMBER_ME_LABEL).first.click(timeout=2_000)
    except PlaywrightError:
        pass


def _autofill(page, username: str, password: str, submit: bool = True) -> None:
    """Best-effort fill of the sign-in form, then submit once.

    Submits only when the page uses invisible reCAPTCHA v3 (nothing for the
    user to solve). With a visible challenge, or a two-factor step after
    submitting, the window stays open for the user to finish.
    """
    try:
        filled = _type_into(page, (_USERNAME_FIELD, _USERNAME_FALLBACK), username, 10_000)
        filled = filled and _type_into(page, (_PASSWORD_FIELD, _PASSWORD_FALLBACK), password, 3_000)
        if filled:
            _tick_remember_me(page)
        if submit and filled and page.evaluate(_CAPTCHA_VERSION_JS) == "3":
            page.click(_LOGIN_BUTTON, timeout=5_000)
    except PlaywrightError:
        pass


def _submit_allowed(now: datetime) -> bool:
    try:
        last = datetime.fromisoformat(json.loads(LOGIN_STATE_FILE.read_text())["last_submit"])
    except (FileNotFoundError, KeyError, ValueError):
        return True
    return now - last >= SUBMIT_COOLDOWN


def _record_submit(now: datetime) -> None:
    _ensure_parent(LOGIN_STATE_FILE)
    LOGIN_STATE_FILE.write_text(json.dumps({"last_submit": now.isoformat()}))


def _on_dashboard(page) -> bool:
    return urlparse(page.url).path.startswith("/portal/Dashboard")


def _wait_for_dashboard(page, timeout_s: int, manual: bool = False) -> None:
    """Poll once a second until the Dashboard URL appears (no waiting for its
    slow "load" event), SDGE shows its refusal message, or time runs out."""
    deadline = time.monotonic() + timeout_s
    while not _on_dashboard(page):
        if page.get_by_text(_THROTTLE_TEXT).count():
            advice = (
                "It limits repeated sign-ins; try again in a few hours."
                if manual else
                "It may be refusing the automatic sign-in; run `login --manual` to sign in by hand."
            )
            raise LoginRefused(f"SDGE says it is 'unable to process your request'. {advice}")
        if time.monotonic() >= deadline:
            raise LoginCancelled(f"Login timed out after {timeout_s} s")
        page.wait_for_timeout(1000)


def login(timeout_s: int = LOGIN_TIMEOUT_S, manual: bool = False) -> None:
    """Open a Chrome window on the SDGE sign-in page and sign in.

    With Keychain credentials the form is filled and submitted (at most once
    per SUBMIT_COOLDOWN); otherwise the user signs in. With manual=True the form
    is never touched, because SDGE sometimes refuses the automatic sign-in while
    accepting the user's own. Returns once the browser reaches the portal
    Dashboard (cookies saved).

    Raises:
        LoginRefused: SDGE showed its "unable to process your request" message.
        LoginCancelled: timed out, or the user closed the window.
    """
    with sync_playwright() as p:
        context = open_context(p, headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(BASE_URL)
            page.wait_for_load_state("domcontentloaded")
            creds = None if manual else load_credentials()
            if creds and not _on_dashboard(page):
                now = datetime.now()
                submit = _submit_allowed(now)
                _autofill(page, *creds, submit=submit)
                if submit:
                    _record_submit(now)
            _wait_for_dashboard(page, timeout_s, manual)
            save_cookies(context)
        except PlaywrightTimeoutError:
            raise LoginCancelled(f"Login timed out after {timeout_s} s") from None
        except PlaywrightError as e:
            if "closed" in str(e).lower():
                raise LoginCancelled("Login window was closed") from None
            raise
        finally:
            try:
                context.close()
            except PlaywrightError:
                pass
