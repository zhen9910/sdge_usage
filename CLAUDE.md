# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

SDGE Usage answers questions about a solar + EV household's electricity usage on SDGE's EV-TOU-5 rate plan. It ships as a Claude Code plugin (`sdge-usage`, installed by `install.sh`): the user asks "what's my usage this billing cycle?" or "usage from Nov 1 to Nov 15", and Claude runs `sdge_cli.py`, which returns net kWh per TOU period plus an EV charging recommendation. Negative kWh = net solar export (more produced than consumed in that period).

Data comes from SDGE's portal (myenergycenter.com) through Playwright, using a saved browser session. It is cached locally in SQLite, so only missing days are downloaded.

## Commands

```bash
# Install as a Claude Code plugin (end users; see README)
./install.sh [--skip-login]

# Dev environment for tests
pip install -r requirements.txt

# Tests
python -m pytest -q
python -m pytest tests/test_sdge_cli.py::test_fetches_only_missing_span -v

# Skill CLI (skills/sdge-usage/scripts/sdge runs the same thing via `uv run --script`)
python src/sdge_cli.py login [--save-credentials]        # headed Chrome sign-in; auto-submits with Keychain credentials
python src/sdge_cli.py login --manual                    # same window, no auto-fill/submit; for when SDGE refuses the automatic sign-in
python src/sdge_cli.py usage --cycle current|previous [--json]
python src/sdge_cli.py usage --from 2026-11-01 --to 2026-11-15 [--json] [--refresh] [--debug]
python src/sdge_cli.py usage --cycle current --offline [--json]   # cached data only; the skill's fallback when sign-in fails
python src/sdge_cli.py status
python src/sdge_cli.py logout [--forget-credentials]

# Original manual CLI (unchanged): analyse an exported file
python src/sdge_usage.py ./data/Electric_15_Minute_<date-range>.csv
```

## Architecture

Code lives in `src/` (flat modules that import each other; `tests/conftest.py` puts `src/` on `sys.path`), tests in `tests/`.

| Module | Responsibility |
|---|---|
| `sdge_usage.py` | Core TOU logic. `get_time_periods(date, time)`, `process(rows)` (file totals, used by its own CLI), `parse_readings(rows) -> (meter, [(datetime, kwh)])`, `summarize(readings)` (totals + `daily`), `get_charging_recommendation(summary)`. |
| `billing.py` | Pure date logic: `infer_bill_end_dates(labels, today)` (chart labels like "Dec 11" → dates, handles year rollover and Feb 29), `cycle_range(bill_ends, "current"/"previous", today)`, `bill_ends_stale(...)` (re-read the chart from day 27 after the last bill end, at most every 12 h). |
| `sdge_paths.py` | Per-user state folder: `app_home()` (`~/Library/Application Support/sdge-usage`, or `$SDGE_USAGE_HOME`), `state_paths()`, `migrate_legacy_state()` (moves pre-plugin files from the repo; never overwrites). |
| `usage_store.py` | `UsageStore` (SQLite `usage.db` in the state folder): `readings`, `bill_ends`, `fetch_attempts`. A day counts as complete once it has a 23:xx reading. Duplicate timestamps in one batch (DST fall-back hour) are summed. |
| `sdge_auth.py` | The only owner of login state: `session.json` (cookies, 0600), `chrome-profile/` (persistent Chrome profile), Keychain service `sdge-usage`. `open_context()`, `save_cookies()`, `login()` (headed; types into `#usernamex`/`#passwordx`, clicks `#btnlogin` when `hdnEnabledCaptchaVersion` is `3`, at most once per 15 min (`login_state.json`), polls up to 300 s for `/portal/Dashboard`; SDGE's "unable to process your request" refusal page → `LoginRefused`; `login(manual=True)` never touches the form), `SessionExpired`, `LoginCancelled`. |
| `sdge_fetch.py` | `SdgePortal` context manager (headless): goes to `Usage/Index` (a redirect away → `SessionExpired`), `bill_end_labels()`, `download_csv(start, end)` via the Green Button dialog's From/To calendars. Raises `PortalChanged` when selectors stop matching. Saves refreshed cookies on a clean exit. |
| `sdge_cli.py` | argparse entry point. `get_usage()` resolves the range, downloads only missing days (a day SDGE had no data for is retried at most every 6 h unless `--refresh`; a failed download covering only the last 3 days is reported as lag, not exit 3), summarises from the cache. `--offline` never contacts SDGE (no bill-end refresh, no downloads). |
| `skills/sdge-usage/SKILL.md` | Plugin skill. Static: commands go through `<skill base directory>/scripts/sdge`, a bash wrapper that runs `uv run --script src/sdge_cli.py` (dependencies come from the PEP 723 block at the top of `src/sdge_cli.py`). |
| `.claude-plugin/` | `plugin.json` + `marketplace.json` (the repo is its own marketplace). |
| `install.sh` | Prerequisites, uv env, legacy-state migration, plugin install from a `git archive HEAD` export (Claude Code copies folder marketplaces wholesale, `.env` included), optional first sign-in. Always uninstalls/reinstalls the plugin, because `plugin update` keeps the cache when the version is unchanged. |

### Exit codes (the skill depends on these)

`0` ok · `1` bad input (`bad_input`) or other error (`browser_error`, `keychain_error`) · `2` no session or expired → Claude runs `login` then retries · `3` portal changed · `4` login cancelled/timed out. Errors go to stderr as `ERROR <kind>: <message>`.

### Data flow

```
Claude (skill) → sdge_cli.py usage --cycle current --json
   ├─ range: cached bill ends, or SdgePortal.bill_end_labels() if stale
   ├─ missing days? → SdgePortal.download_csv(min, max) → parse_readings → UsageStore
   └─ summarize(store.readings) + get_charging_recommendation → JSON
exit 2 → Claude announces a sign-in window → sdge_cli.py login → retry
```

## Input File Format

SDGE 15-minute interval export (Green Button CSV, UTF-8 BOM) or XLSX:
- metadata rows: `row[0]` is `Meter Number`, `Reading Start`, `Reading End`, `Total Usage`
- data rows: `row[0]` meter number (leading zeros stripped before matching), `row[1]` `M/DD/YYYY`, `row[2]` `H:MM AM/PM`, `row[6]` net kWh (negative = export)

## EV-TOU-5 TOU Schedule

| Hours | Weekday | Weekend / Holiday |
|---|---|---|
| 12 AM – 6 AM | Super Off-Peak | Super Off-Peak |
| 6 AM – 10 AM | Off-Peak | Super Off-Peak |
| 10 AM – 2 PM | Super Off-Peak | Super Off-Peak |
| 2 PM – 4 PM | Off-Peak | Off-Peak |
| 4 PM – 9 PM | On-Peak | On-Peak |
| 9 PM – 12 AM | Off-Peak | Off-Peak |

Holidays come from `holidays.US()`. Python 3.10+ is required (`match/case`).

## Key Files (gitignored, never commit)

State lives in `~/Library/Application Support/sdge-usage/` (not in the repo):
- `session.json`: SDGE cookies
- `chrome-profile/`: persistent Chrome profile
- `login_state.json`: time of the last automatic sign-in submit (cooldown)
- `usage.db`: readings cache
- `plugin-source/`: the export `install.sh` installs the plugin from

In the repo, `.env` and `data/evsmart.db` are unrelated legacy files; leave them alone and never ship them.

## Key Details

- SDGE throttles repeated sign-ins; avoid running `login` repeatedly while testing. Sessions are reused and refreshed by every fetch, so logins should be rare.
- SDGE login uses invisible reCAPTCHA v3, so `login()` submits the form once after filling it. Never automate a visible reCAPTCHA challenge or a two-factor code; those stay with the user. `login --save-credentials` prompts in the terminal, or with macOS `osascript` dialogs when there is no TTY (Claude Code `!` commands and the skill have no stdin).
- When SDGE changes its portal, run `python src/sdge_cli.py usage --from ... --to ... --debug` (headed + Playwright Inspector pauses) and fix the selectors in `sdge_fetch.py` (or the autofill selectors in `sdge_auth.py`).
- After changing the skill or code, commit and re-run `./install.sh --skip-login` (it installs `HEAD`, not the working tree). Keep `skills/sdge-usage/SKILL.md` free of absolute paths (`test_plugin.py` checks).
