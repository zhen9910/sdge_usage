"""SDGE session management: the only module that touches login state.

State it owns (all gitignored / local):
  .sdge_session.json  cookies saved after each login and fetch, mode 0600.
                      SDGE's auth cookies are session cookies that Chrome
                      drops on restart, so they are carried here.
  .sdge_profile/      persistent Chrome profile, so SDGE and reCAPTCHA see the
                      same trusted browser every time.
  macOS Keychain      optional username/password (service "sdge-usage"), used
                      only to pre-fill the sign-in form. reCAPTCHA and any
                      two-factor prompt are always left to the user.
"""

import json
import os
import shutil
from pathlib import Path

import keyring
from keyring.errors import PasswordDeleteError
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

BASE_URL = "https://myenergycenter.com/portal"
SESSION_FILE = Path(__file__).parent / ".sdge_session.json"
PROFILE_DIR = Path(__file__).parent / ".sdge_profile"
LOGIN_TIMEOUT_S = 300
KEYCHAIN_SERVICE = "sdge-usage"

# SDGE's sign-in form (PreLogin/Validate). The page also has hidden inputs such
# as #hdUserId, so generic fallbacks must be restricted to visible fields.
_USERNAME_FIELD = "#usernamex"
_PASSWORD_FIELD = "#passwordx"
_USERNAME_FALLBACK = "input[type=email], input[type=text][id*=user i] >> visible=true"
_PASSWORD_FALLBACK = "input[type=password] >> visible=true"


class SessionExpired(Exception):
    """No saved session, or SDGE redirected to sign-in."""


class LoginCancelled(Exception):
    """The interactive login timed out or its window was closed."""


# ── Browser context ──────────────────────────────────────────────────────────

def open_context(p, headless: bool):
    """Launch the persistent profile (real Chrome if installed) with saved cookies."""
    PROFILE_DIR.mkdir(exist_ok=True)
    kwargs = {"headless": headless, "accept_downloads": True}
    try:
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), channel="chrome", **kwargs)
    except PlaywrightError:
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), **kwargs)
    if SESSION_FILE.exists():
        context.add_cookies(json.loads(SESSION_FILE.read_text()))
    return context


def save_cookies(context) -> None:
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

def _type_into(page, selectors: tuple[str, str], value: str, wait_ms: int) -> None:
    """Type value into the first selector that becomes visible."""
    for selector in selectors:
        field = page.locator(selector).first
        try:
            field.wait_for(state="visible", timeout=wait_ms)
        except PlaywrightTimeoutError:
            continue
        # Type key by key so the page's own input handlers see the value.
        field.press_sequentially(value, delay=20)
        return


def _autofill(page, username: str, password: str) -> None:
    """Best-effort pre-fill of the sign-in form. Never submits."""
    try:
        _type_into(page, (_USERNAME_FIELD, _USERNAME_FALLBACK), username, 10_000)
        _type_into(page, (_PASSWORD_FIELD, _PASSWORD_FALLBACK), password, 3_000)
    except PlaywrightError:
        pass


def login(timeout_s: int = LOGIN_TIMEOUT_S) -> None:
    """Open a Chrome window on the SDGE sign-in page and wait for the user.

    Returns once the browser reaches the portal Dashboard (cookies saved).

    Raises:
        LoginCancelled: timed out, or the user closed the window.
    """
    with sync_playwright() as p:
        context = open_context(p, headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(BASE_URL)
            page.wait_for_load_state("domcontentloaded")
            creds = load_credentials()
            if creds and "/Dashboard" not in page.url:
                _autofill(page, *creds)
            page.wait_for_url(f"{BASE_URL}/Dashboard/**", timeout=timeout_s * 1000)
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
