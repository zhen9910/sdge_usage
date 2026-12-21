"""Headless SDGE portal session: bill-period labels and Green Button CSV download.

    with SdgePortal() as portal:
        labels = portal.bill_end_labels()        # ["Nov 12", "Dec 11", ...]
        csv_bytes = portal.download_csv(start, end)

Selectors were taken from the live portal and break when SDGE changes the page.
Run `python sdge_cli.py usage ... --debug` for a headed browser that pauses in the
Playwright Inspector at each step.
"""

import datetime
import re
from datetime import date
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from sdge_auth import BASE_URL, SessionExpired, open_context, save_cookies

_DEFAULT_TIMEOUT_MS = 30_000
_MAX_MONTH_CLICKS = 36

_LABELS_JS = """() => {
    const pattern = /^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\\s+\\d{1,2}$/;
    const nodes = Array.from(document.querySelectorAll(
        'text, [class*="x-axis"], [class*="tick"], [class*="label"]'));
    return nodes.map(n => n.textContent.trim()).filter(t => pattern.test(t));
}"""

_CAL_HEADER = ".datepicker-switch, .ui-datepicker-title, [class*='month-year']"


class PortalChanged(Exception):
    """The SDGE page no longer matches the expected structure."""


def parse_calendar_header(text: str) -> date:
    """'April 2026' or 'April\\n2026' -> date(2026, 4, 1)."""
    parts = text.split()
    try:
        return datetime.datetime.strptime(f"{parts[0]} {parts[-1]}", "%B %Y").date()
    except (IndexError, ValueError):
        raise PortalChanged(f"Unrecognised calendar header: {text!r}") from None


def _visible(selector: str) -> str:
    return f"{selector} >> visible=true"


class SdgePortal:
    def __init__(self, debug: bool = False):
        self.debug = debug
        self._pw = None
        self._context = None
        self.page = None

    # ── lifecycle ────────────────────────────────────────────────────────────

    def __enter__(self) -> "SdgePortal":
        self._pw = sync_playwright().start()
        try:
            self._context = open_context(self._pw, headless=not self.debug)
            self._context.set_default_timeout(_DEFAULT_TIMEOUT_MS)
            self.page = self._context.pages[0] if self._context.pages else self._context.new_page()
            self.page.goto(f"{BASE_URL}/Usage/Index")
            self.page.wait_for_load_state("networkidle")
        except PlaywrightTimeoutError as e:
            self._shutdown()
            raise PortalChanged(f"SDGE portal did not load: {e}") from None
        except BaseException:
            self._shutdown()
            raise
        if "/portal/Usage" not in self.page.url:
            self._shutdown()
            raise SessionExpired("SDGE session expired; run `sdge_cli.py login`.")
        self._pause("Loaded Usage/Index.")
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            save_cookies(self._context)
        self._shutdown()
        return False

    def _shutdown(self) -> None:
        for close in (getattr(self._context, "close", None), getattr(self._pw, "stop", None)):
            if close:
                try:
                    close()
                except PlaywrightError:
                    pass
        self._context = self._pw = None

    def _pause(self, message: str) -> None:
        if self.debug:
            print(f"[debug] {message} Inspect the page, then resume.")
            self.page.pause()

    # ── queries ──────────────────────────────────────────────────────────────

    def bill_end_labels(self) -> list[str]:
        """Bill-period end labels from the Month chart, oldest first."""
        try:
            self.page.click("text=Month")
            self.page.wait_for_load_state("networkidle")
        except PlaywrightTimeoutError as e:
            raise PortalChanged(f"Could not open the Month chart: {e}") from None
        labels = self.page.evaluate(_LABELS_JS)
        self._pause(f"Bill-period labels: {labels}.")
        if not labels:
            raise PortalChanged("No bill-period date labels found in the Month chart.")
        return labels

    def download_csv(self, start: date, end: date) -> bytes:
        """Download the Green Button CSV for [start, end]."""
        page = self.page
        try:
            page.click("text=Green Button Download")
            page.wait_for_selector("text=Select Format")
            self._pause("Green Button Download dialog open.")

            self._pick_date(0, start)
            self._pick_date(1, end)
            self._pause(f"Dates set to {start} – {end}.")

            csv_radio = page.locator("input[type='radio']").first
            if not csv_radio.is_checked():
                csv_radio.click()

            with page.expect_download() as dl_info:
                page.click("button:has-text('Download')")
            return Path(dl_info.value.path()).read_bytes()
        except PlaywrightTimeoutError as e:
            raise PortalChanged(f"Green Button download failed: {e}") from None

    def _pick_date(self, field_index: int, target: date) -> None:
        """Open the field's calendar popup, move to target's month, click the day."""
        page = self.page
        page.locator(".calText").nth(field_index).click()
        target_month = target.replace(day=1)
        for _ in range(_MAX_MONTH_CLICKS):
            shown = parse_calendar_header(page.locator(_visible(_CAL_HEADER)).first.inner_text())
            if shown == target_month:
                break
            nav = ".prev" if shown > target_month else ".next"
            page.locator(_visible(nav)).first.click()
        else:
            raise PortalChanged(f"Calendar never reached {target_month:%B %Y}")

        day_re = re.compile(rf"^\s*{target.day}\s*$")
        cell = page.locator(_visible("td.day:not(.old):not(.new)")).filter(has_text=day_re)
        if cell.count() == 0:
            cell = page.locator(_visible("td")).filter(has_text=day_re)
        cell.first.click()
