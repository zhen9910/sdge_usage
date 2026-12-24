# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "openpyxl",
#     "holidays",
#     "playwright",
#     "keyring",
# ]
# ///
"""Command-line entry point used by the sdge-usage Claude skill (and by hand).

    python src/sdge_cli.py usage --cycle current [--json]
    python src/sdge_cli.py usage --from 2026-11-01 --to 2026-11-15 [--json] [--refresh] [--debug]
    python src/sdge_cli.py usage --cycle current --offline [--json]   # cached data only, no SDGE
    python src/sdge_cli.py login [--save-credentials] [--manual]
    python src/sdge_cli.py status
    python src/sdge_cli.py logout [--forget-credentials]

Exit codes: 0 ok · 1 bad input / unexpected error · 2 no session or session
expired · 3 SDGE portal changed · 4 login cancelled or timed out.
Errors are printed to stderr as "ERROR <kind>: <message>".
"""

import argparse
import getpass
import io
import json
import subprocess
import sys
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from typing import Callable

from keyring.errors import KeyringError
from playwright.sync_api import Error as PlaywrightError

import sdge_auth
from billing import bill_ends_stale, cycle_range, infer_bill_end_dates
from sdge_fetch import PortalChanged
from sdge_paths import HOME, PATHS, REPO_DIR, migrate_legacy_state
from sdge_usage import get_charging_recommendation, iter_rows_csv_stream, parse_readings, summarize
from usage_store import UsageStore

DB_PATH = PATHS["db"]

EXIT_OK, EXIT_BAD_INPUT, EXIT_SESSION, EXIT_PORTAL, EXIT_LOGIN = 0, 1, 2, 3, 4

# Days this recent may simply not be published yet; a failed download for
# only such days is reported as lag, not as a portal change.
_LAG_DAYS = 3

_PERIOD_ROWS = (
    ("Super Off-Peak", "super_off_peak_kwh"),
    ("Off-Peak", "off_peak_kwh"),
    ("On-Peak", "on_peak_kwh"),
    ("Total", "total_kwh"),
)


# ── Orchestration ────────────────────────────────────────────────────────────

def get_usage(
    store: UsageStore,
    start: date | None,
    end: date | None,
    cycle: str | None,
    today: date,
    now: datetime,
    portal_factory: Callable,
    refresh: bool = False,
    offline: bool = False,
) -> dict:
    """Answer a usage query from the cache, downloading only missing days.

    With offline=True SDGE is never contacted (for when the session has expired
    and SDGE is refusing sign-ins): the answer covers whatever is cached.
    """
    warnings: list[str] = []
    source = "cache"

    with ExitStack() as stack:
        portal = None

        def open_portal():
            nonlocal portal
            if portal is None:
                portal = stack.enter_context(portal_factory())
            return portal

        # 1. Resolve the date range.
        if cycle:
            bill_ends = store.bill_ends()
            if offline and not bill_ends:
                raise ValueError("No cached billing dates yet; the billing cycle can't be worked out offline")
            if not offline and bill_ends_stale(bill_ends, today, store.bill_ends_checked_at(), now):
                bill_ends = infer_bill_end_dates(open_portal().bill_end_labels(), today)
                store.set_bill_ends(bill_ends, checked_at=now)
            start, end = cycle_range(bill_ends, cycle, today)
            if start > end:
                raise ValueError(f"The {cycle} billing cycle ({start} – {end}) has no days yet")
        else:
            if start is None or end is None:
                raise ValueError("Give either --cycle or both --from and --to")
            if start > end:
                raise ValueError(f"--from {start} is after --to {end}")
            if start > today:
                raise ValueError(f"--from {start} is in the future")
            if end > today:
                warnings.append(f"End date {end} is in the future; clamped to today ({today}).")
                end = today

        # 2. Download days that are missing (today is never complete yet).
        fetch_end = min(end, today - timedelta(days=1))
        need = [
            d for d in store.missing_days(start, fetch_end)
            if refresh or not store.recently_attempted(d, now)
        ]
        if need and not offline:
            try:
                csv_bytes = open_portal().download_csv(min(need), max(need))
                try:
                    meter, readings = parse_readings(iter_rows_csv_stream(io.BytesIO(csv_bytes)))
                except ValueError as e:
                    raise PortalChanged(f"Downloaded file is not a usage CSV: {e}") from None
                store.add_readings(meter, readings)
                source = "sdge"
            except PortalChanged:
                # SDGE may offer no file for days it hasn't published yet.
                if min(need) < today - timedelta(days=_LAG_DAYS):
                    raise
            store.record_attempts(need, now)

    # 3. Summarise from the cache.
    still_missing = store.missing_days(start, end)
    if still_missing and offline:
        warnings.append(
            f"No cached data for {still_missing[0]} – {still_missing[-1]}; not downloaded "
            "because SDGE wasn't contacted (offline)."
        )
    elif still_missing:
        warnings.append(
            f"No complete data yet for {still_missing[0]} – {still_missing[-1]} "
            "(SDGE usually publishes usage with a 1–2 day lag)."
        )
    readings = store.readings(start, end)
    summary = summarize(readings)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "meter_number": store.meter(),
        "data_through": readings[-1][0].date().isoformat() if readings else None,
        "source": source,
        **summary,
        "recommendation": get_charging_recommendation(summary),
        "warnings": warnings,
    }


def _real_portal_factory(debug: bool) -> Callable:
    def factory():
        if not sdge_auth.session_exists():
            raise sdge_auth.SessionExpired("No SDGE session yet; run `sdge_cli.py login`.")
        from sdge_fetch import SdgePortal  # noqa: PLC0415
        return SdgePortal(debug=debug)
    return factory


# ── Output ───────────────────────────────────────────────────────────────────

def _print_usage_text(result: dict) -> None:
    print(f"SDGE usage {result['start']} → {result['end']} (data through {result['data_through']}, meter {result['meter_number']})")
    for label, key in _PERIOD_ROWS:
        print(f"  {label:<15} {result[key]:>10.1f} kWh")
    print("  (negative = net solar export)")
    print(f"\nRecommendation: {result['recommendation']['reason']}")
    for w in result["warnings"]:
        print(f"Warning: {w}")


# ── Commands ─────────────────────────────────────────────────────────────────

def _cmd_usage(args, store, today, now, portal_factory) -> int:
    result = get_usage(
        store, args.start, args.end, args.cycle, today, now,
        portal_factory or _real_portal_factory(args.debug), refresh=args.refresh,
        offline=args.offline,
    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        _print_usage_text(result)
    return EXIT_OK


def _dialog(prompt: str, hidden: bool = False) -> str:
    """Ask via a native macOS dialog (works without a terminal, e.g. from Claude's `!`)."""
    script = (
        f'text returned of (display dialog "{prompt}" default answer "" '
        f'{"with hidden answer " if hidden else ""}with title "SDGE Usage" '
        'buttons {"Cancel", "OK"} default button "OK")'
    )
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        raise sdge_auth.LoginCancelled("Credential entry was cancelled")
    return result.stdout.rstrip("\n")


def _prompt_credentials() -> tuple[str, str]:
    if sys.stdin.isatty():
        return input("SDGE username: ").strip(), getpass.getpass("SDGE password: ")
    return _dialog("SDGE username:").strip(), _dialog("SDGE password:", hidden=True)


def _cmd_login(args) -> int:
    if args.save_credentials:
        username, password = _prompt_credentials()
        if not username or not password:
            raise ValueError("Username and password are both required")
        sdge_auth.save_credentials(username, password)
        print("Saved to macOS Keychain (service 'sdge-usage').")
    hint = ("type your username and password there and click Log in" if args.manual else
            "it signs in automatically with saved credentials; finish any extra step there")
    print(f"Opening SDGE sign-in window… ({hint})", flush=True)
    sdge_auth.login(manual=args.manual)
    print("✓ Logged in to SDGE")
    return EXIT_OK


def _cmd_status(store) -> int:
    first, last, count = store.coverage()
    bill_ends = store.bill_ends()
    print(f"Session:      {'saved' if sdge_auth.session_exists() else 'none (run login)'}")
    print(f"Credentials:  {'saved in Keychain' if sdge_auth.load_credentials() else 'not saved'}")
    print(f"Cache:        {f'{first} – {last} ({count} readings)' if count else 'empty'}")
    print(f"Last bill end: {bill_ends[-1] if bill_ends else 'unknown'}")
    return EXIT_OK


def _cmd_logout(args) -> int:
    sdge_auth.clear_session()
    print("SDGE session cleared.")
    if args.forget_credentials:
        sdge_auth.delete_credentials()
        print("Keychain credentials removed.")
    return EXIT_OK


# ── Argument parsing ─────────────────────────────────────────────────────────

class _BadInput(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _BadInput(message)


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid date {value!r}, expected YYYY-MM-DD") from None


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="sdge_cli.py", description="SDGE usage for the sdge-usage Claude skill.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    usage = sub.add_parser("usage", help="usage for a billing cycle or a date range")
    usage.add_argument("--cycle", choices=["current", "previous"])
    usage.add_argument("--from", dest="start", type=_iso_date)
    usage.add_argument("--to", dest="end", type=_iso_date)
    usage.add_argument("--refresh", action="store_true", help="re-download days SDGE had no data for")
    usage.add_argument("--offline", action="store_true", help="answer from cached data only; never contact SDGE")
    usage.add_argument("--debug", action="store_true", help="headed browser with Inspector pauses")
    usage.add_argument("--json", action="store_true")

    login = sub.add_parser("login", help="open a browser window to sign in to SDGE")
    login.add_argument("--save-credentials", action="store_true", help="store username/password in Keychain first")
    login.add_argument("--manual", action="store_true",
                       help="sign in by hand: no auto-fill or auto-submit (use when SDGE refuses the automatic sign-in)")

    sub.add_parser("status", help="session, credentials and cache state")

    logout = sub.add_parser("logout", help="forget the SDGE session")
    logout.add_argument("--forget-credentials", action="store_true")

    return parser


def main(argv: list[str] | None = None, *, store: UsageStore | None = None, today: date | None = None,
         now: datetime | None = None, portal_factory: Callable | None = None) -> int:
    try:
        args = _build_parser().parse_args(argv)
        if args.command == "usage" and not args.cycle and not (args.start and args.end):
            raise _BadInput("give --cycle, or both --from and --to")
        now = now or datetime.now()
        today = today or now.date()
        if store is None:
            migrate_legacy_state(REPO_DIR, HOME)
            store = UsageStore(DB_PATH)

        if args.command == "usage":
            return _cmd_usage(args, store, today, now, portal_factory)
        if args.command == "login":
            return _cmd_login(args)
        if args.command == "status":
            return _cmd_status(store)
        if args.command == "logout":
            return _cmd_logout(args)
    except (_BadInput, ValueError) as e:
        return _fail(EXIT_BAD_INPUT, "bad_input", e)
    except sdge_auth.SessionExpired as e:
        return _fail(EXIT_SESSION, "session_expired", e)
    except PortalChanged as e:
        return _fail(EXIT_PORTAL, "portal_changed", e)
    except sdge_auth.LoginCancelled as e:
        return _fail(EXIT_LOGIN, "login_cancelled", e)
    except PlaywrightError as e:
        return _fail(EXIT_BAD_INPUT, "browser_error", e)
    except KeyringError as e:
        return _fail(EXIT_BAD_INPUT, "keychain_error", e)
    return EXIT_BAD_INPUT


def _fail(code: int, kind: str, error: Exception) -> int:
    print(f"ERROR {kind}: {error}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
