# SDGE Usage Claude Skill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the user ask Claude Code "what's my usage this billing cycle?" or "usage from A to B" and get an answer, with SDGE login handled like `claude /login`: a browser window opens, the user logs in, and the command carries on.

**Architecture:** A personal Claude Code skill (`~/.claude/skills/sdge-usage/SKILL.md`) tells Claude to call one local CLI, `sdge_cli.py`. The CLI answers from a local SQLite cache of 15-minute readings. Only days missing from the cache are downloaded from SDGE, using headless Playwright with a persistent Chrome profile and saved cookies. An expired session is reported with a dedicated exit code, so Claude can run `sdge_cli.py login` (a headed browser with Keychain autofill) and retry. The Flask dashboard, cron fetcher and Tesla code are removed. The existing `sdge_usage.py` file CLI keeps working unchanged.

**Tech Stack:** Python 3.10+ (dev machine: 3.12), Playwright (Chrome channel), SQLite (`sqlite3` stdlib), `keyring` (macOS Keychain), `holidays`, `openpyxl`, pytest.

**Spec:** No separate spec document. Requirements agreed in the 2026-12-20 conversation:
1. Claude Code skill, not a dedicated agent program. Ask "usage this billing cycle" or "usage from A to B" → Claude runs the CLI and answers with kWh per TOU period and an EV charging recommendation.
2. No Tesla integration.
3. Login experience like `claude /login`: Claude says a window is opening, runs `login`, the user signs in (reCAPTCHA and two-factor stay manual), the window closes by itself, and Claude retries.
4. Username and password stored in the macOS Keychain for autofill (opt-in via `login --save-credentials`).
5. The skill is personal (`~/.claude/skills/`), usable from any folder.
6. Remove the Flask dashboard, cron job and `fetch_usage.py`; skill-only.
7. Keep `python sdge_usage.py <file>` working exactly as before.
8. Work on branch `feature-sdge-skill` (created from `feature-ev-dashboard`).

## Global Constraints

- Python ≥ 3.10 (`match/case` already used).
- `sdge_usage.py`'s CLI (`__main__`), `process()`, `get_time_periods()`, `get_charging_recommendation()` keep their current signatures and output. Only add new functions.
- `sdge_auth.py` stays the only module that reads or writes `.sdge_session.json`, `.sdge_profile/` and the Keychain entries.
- Never try to solve or bypass reCAPTCHA. Login only autofills username and password; the user clicks.
- Keychain service name: `sdge-usage`; keys `username` and `password`.
- Local state, all gitignored: `.sdge_session.json`, `.sdge_profile/`, `data/usage.db`. Do not touch the unrelated `data/evsmart.db`.
- CLI exit codes (the SKILL.md depends on them): `0` ok, `1` bad input / unexpected error, `2` no session or session expired, `3` SDGE portal changed (selector/timeout during fetch), `4` login cancelled or timed out.
- Login waits at most 300 s for the browser to reach `https://myenergycenter.com/portal/Dashboard/**`.
- Any skill file that is committed contains no absolute user paths; they are filled in at install time.

## Review Focus

1. **SDGE data lag (1–2 days):** a range ending today must succeed with a `data_through` date and a warning, and must not hit SDGE again on every query. Retry a missing day only after 6 h, unless `--refresh` is passed. → Task 6 test `test_lagging_days_not_refetched_within_6h`.
2. **Year rollover in bill-period labels** (e.g. labels `Nov 12, Dec 11` read on Jan 5): the year must be inferred correctly. → Task 2 test `test_infer_across_new_year`.
3. **A range partly cached:** download only the min–max span of missing days, merge, and don't duplicate readings. → Task 3 test `test_add_readings_is_idempotent`, Task 6 test `test_fetches_only_missing_span`.
4. **User closes the login window:** exit 4 with a clear message, not a stack trace. → Task 4 test `test_login_maps_closed_window_to_cancelled`.
5. **Bad date input** (`--from` after `--to`, a future `--to`, malformed dates): exit 1 with a message, no browser launched; a future `--to` is clamped to today with a warning. → Task 6 tests `test_from_after_to_is_error`, `test_future_end_clamped`.

---

## File Structure

| File | Status | Responsibility |
|---|---|---|
| `sdge_usage.py` | modify | add `parse_readings()` and `summarize()`; existing code untouched |
| `billing.py` | create | pure date logic: bill-end label → date inference, cycle → date range |
| `usage_store.py` | create | SQLite cache of readings, bill-end dates and fetch attempts |
| `sdge_auth.py` | rewrite | session cookies, persistent Chrome profile, Keychain credentials, interactive `login()` |
| `sdge_fetch.py` | create (replaces `fetch_usage.py`) | `SdgePortal`: headless portal session that reads bill-end labels and downloads a CSV for a range |
| `sdge_cli.py` | create | argparse entry point and orchestration: `usage`, `login`, `status`, `logout`, `install-skill` |
| `skill/SKILL.md.template` | create | skill instructions, with `{{PYTHON}}` and `{{CLI}}` placeholders |
| `requirements.txt` | create | `openpyxl holidays playwright keyring pytest` |
| `test_billing.py`, `test_usage_store.py`, `test_sdge_auth.py`, `test_sdge_cli.py` | create | unit tests (Playwright is always faked) |
| `app.py`, `templates/`, `fetch_usage.py`, `tesla_charge.py`, `save_tesla_session.py` | delete | out of scope now |
| `CLAUDE.md`, `README.md`, `.gitignore` | modify | docs and ignore rules |

---

### Task 1: Reading-level parsing and summaries in `sdge_usage.py`

**Files:**
- Modify: `sdge_usage.py` (add after `process()`)
- Test: `sdge_usage_test.py`

**Interfaces:**
- Produces:
  - `parse_readings(rows) -> tuple[str, list[tuple[datetime.datetime, float]]]`: returns `(meter_number, [(interval_start, kwh), ...])` from CSV/XLSX rows. Same meter detection as `process()` (leading zeros stripped); raises `ValueError("Could not find Meter Number in file")`.
  - `summarize(readings: list[tuple[datetime.datetime, float]]) -> dict` with keys `super_off_peak_kwh, off_peak_kwh, on_peak_kwh, total_kwh` (rounded to 4 places) and `daily: list[dict]` (each `{date: "YYYY-MM-DD", super_off_peak_kwh, off_peak_kwh, on_peak_kwh, total_kwh}`, sorted by date). Its output can be passed straight to `get_charging_recommendation()`.

- [ ] **Step 1: Write failing tests** in `sdge_usage_test.py`, class `TestReadings`, using an inline fixture with the real CSV layout (metadata rows `Meter Number`, `Reading Start`, `Reading End`, `Total Usage`, a header row whose `row[1] == "Date"`, then data rows `["0012345", "12/16/2026", "11:00 AM", "", "", "", "-1.5"]`):
  - `test_parse_readings_strips_meter_zeros`: `meter == "12345"`, 3 readings, first is `(datetime(2026,12,16,11,0), -1.5)`.
  - `test_summarize_buckets_by_period`: readings at Wed 12/16 11:00 (−1.5, Super Off-Peak), 17:00 (2.0, On-Peak), 22:00 (0.5, Off-Peak) → `super_off_peak_kwh == -1.5`, `on_peak_kwh == 2.0`, `off_peak_kwh == 0.5`, `total_kwh == 1.0`, and `len(daily) == 1`.
  - `test_summarize_empty`: `summarize([])` → all totals `0.0`, `daily == []`.
- [ ] **Step 2: Run** `python -m pytest sdge_usage_test.py -v` → the new tests FAIL with ImportError.
- [ ] **Step 3: Implement** both functions, reusing `parse_date`, `parse_time` and `get_time_periods`.
- [ ] **Step 4: Run** `python -m pytest sdge_usage_test.py -v` → all PASS (the existing 10 tests included).
- [ ] **Step 5: Commit** `feat: add reading-level parse and summarize to sdge_usage`

---

### Task 2: Billing-cycle date logic (`billing.py`)

**Files:**
- Create: `billing.py`
- Test: `test_billing.py`

**Interfaces:**
- Produces:
  - `infer_bill_end_dates(labels: list[str], today: datetime.date) -> list[datetime.date]`: labels are the chart's x-axis strings in chronological order (`"Mar 12"`). Assign years backwards from the last label: the last label gets `today.year`, or `today.year - 1` if that date would be after `today`. Walking backwards, subtract a year whenever a label's month is greater than the next label's month. Returns dates in ascending order. Raises `ValueError` on an unparseable label.
  - `cycle_range(bill_ends: list[datetime.date], which: str, today: datetime.date) -> tuple[datetime.date, datetime.date]`: `which="current"` → `(bill_ends[-1] + 1 day, today)`; `which="previous"` → `(bill_ends[-2] + 1 day, bill_ends[-1])`. Raises `ValueError` if there are too few dates.
  - `bill_ends_stale(bill_ends: list[datetime.date], today: datetime.date) -> bool`: True if the list is empty or `today > bill_ends[-1] + 33 days` (a newer bill has probably closed).

- [ ] **Step 1: Write failing tests:**
  - `test_infer_same_year`: `["Oct 13","Nov 12","Dec 11"]`, today 2026-12-20 → `[2026-10-13, 2026-11-12, 2026-12-11]`.
  - `test_infer_across_new_year`: `["Nov 12","Dec 11","Jan 12"]`, today 2027-01-20 → `[2026-11-12, 2026-12-11, 2027-01-12]`; and `["Nov 12","Dec 11"]`, today 2027-01-05 → `[2026-11-12, 2026-12-11]`.
  - `test_infer_bad_label`: `["Foo 1"]` → `ValueError`.
  - `test_cycle_current_and_previous`: ends `[2026-11-12, 2026-12-11]`, today 2026-12-20 → current `(2026-12-12, 2026-12-20)`, previous `(2026-11-13, 2026-12-11)`.
  - `test_cycle_previous_needs_two`: one end date, `"previous"` → `ValueError`.
  - `test_bill_ends_stale`: `[]` → True; last end 2026-12-11 with today 2027-01-14 → True; with today 2026-12-20 → False.
- [ ] **Step 2: Run** `python -m pytest test_billing.py -v` → FAIL (module missing).
- [ ] **Step 3: Implement** `billing.py`, standard library only.
- [ ] **Step 4: Run** `python -m pytest test_billing.py -v` → PASS.
- [ ] **Step 5: Commit** `feat: add billing-cycle date inference`

---

### Task 3: SQLite usage cache (`usage_store.py`)

**Files:**
- Create: `usage_store.py`
- Test: `test_usage_store.py`

**Interfaces:**
- Produces class `UsageStore(path: pathlib.Path)` (creates parent dir and schema on init):
  - Schema: `readings(meter TEXT, ts TEXT, kwh REAL, PRIMARY KEY(meter, ts))` with ISO local `ts`; `bill_ends(end_date TEXT PRIMARY KEY)`; `fetch_attempts(day TEXT PRIMARY KEY, attempted_at TEXT)`.
  - `add_readings(meter: str, readings: list[tuple[datetime, float]]) -> None`: `INSERT OR REPLACE`.
  - `readings(start: date, end: date) -> list[tuple[datetime, float]]`: inclusive on both dates, sorted.
  - `missing_days(start: date, end: date) -> list[date]`: days in the range with no reading at hour 23 (a complete day ends with a 23:xx interval).
  - `record_attempts(days: list[date], at: datetime) -> None` and `recently_attempted(day: date, now: datetime, hours: int = 6) -> bool`.
  - `set_bill_ends(dates: list[date]) -> None` (replaces all) and `bill_ends() -> list[date]` (ascending).
  - `coverage() -> tuple[date | None, date | None, int]`: (first day, last day, reading count), used by `status`.

- [ ] **Step 1: Write failing tests** (use `tmp_path`):
  - `test_add_readings_is_idempotent`: adding the same 2 readings twice → `readings()` returns 2.
  - `test_readings_range_inclusive`: readings on 12/1, 12/2, 12/3 → `readings(12/2, 12/3)` returns the last two.
  - `test_missing_days`: 12/1 has 00:00 and 23:45, 12/2 has only 00:00 → `missing_days(12/1, 12/3) == [12/2, 12/3]`.
  - `test_recently_attempted`: attempt at 10:00 → True at 15:59, False at 16:01.
  - `test_bill_ends_roundtrip`: `set_bill_ends([d2, d1])` → `bill_ends() == [d1, d2]`; a second `set_bill_ends([d3])` → `[d3]`.
- [ ] **Step 2: Run** `python -m pytest test_usage_store.py -v` → FAIL.
- [ ] **Step 3: Implement** with stdlib `sqlite3`, one connection per call (simple and safe).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: add SQLite usage cache`

---

### Task 4: Session, credentials and interactive login (`sdge_auth.py` rewrite)

**Files:**
- Rewrite: `sdge_auth.py`
- Test: `test_sdge_auth.py`
- Modify: `.gitignore` (add `.sdge_profile/`), create `requirements.txt`

**Interfaces:**
- Produces:
  - Constants `BASE_URL = "https://myenergycenter.com/portal"`, `SESSION_FILE`, `PROFILE_DIR = Path(__file__).parent / ".sdge_profile"`, `LOGIN_TIMEOUT_S = 300`.
  - Exceptions `SessionExpired(Exception)` and `LoginCancelled(Exception)`.
  - `open_context(p, headless: bool)`: returns a Playwright `BrowserContext` from `p.chromium.launch_persistent_context(PROFILE_DIR, channel="chrome", headless=headless, accept_downloads=True)`. Falls back to the bundled Chromium (no `channel`) if Chrome is missing. Adds saved cookies when `SESSION_FILE` exists.
  - `save_cookies(context) -> None`: writes `context.cookies()` to `SESSION_FILE` with mode `0o600`. Session cookies don't survive a Chrome restart, so this is what carries the login between runs.
  - `session_exists() -> bool`, `clear_session() -> None` (deletes `SESSION_FILE` and `PROFILE_DIR`).
  - `save_credentials(username: str, password: str) -> None`, `load_credentials() -> tuple[str, str] | None`, `delete_credentials() -> None`, via `keyring` with service `sdge-usage`.
  - `login(timeout_s: int = LOGIN_TIMEOUT_S) -> None`: headed `open_context`, goto `BASE_URL`. If credentials exist, fill the first visible `input[type=email], input[name*=user i], input[id*=user i]` and `input[type=password]`, best effort (skip silently if not found within 10 s; never submit). Then `page.wait_for_url(f"{BASE_URL}/Dashboard/**", timeout=timeout_s*1000)`, `save_cookies`, close. Map Playwright `TimeoutError` → `LoginCancelled("Login timed out after 300 s")`, and a closed window/target (`playwright` `Error` whose message contains "closed") → `LoginCancelled("Login window was closed")`.

- [ ] **Step 1: Write failing tests** (monkeypatch `keyring` with an in-memory dict, and `sdge_auth.sync_playwright` / `open_context` with fakes):
  - `test_credentials_roundtrip`: save → load returns `("u","p")`; delete → load returns `None`.
  - `test_save_cookies_writes_0600` (tmp `SESSION_FILE`): file contents equal the fake cookies and `stat().st_mode & 0o777 == 0o600`.
  - `test_login_maps_timeout_to_cancelled`: fake page whose `wait_for_url` raises `playwright.sync_api.TimeoutError` → `LoginCancelled`, message contains "timed out".
  - `test_login_maps_closed_window_to_cancelled`: raises `playwright.sync_api.Error("Target page, context or browser has been closed")` → `LoginCancelled`, message contains "closed".
  - `test_login_success_saves_cookies`: `wait_for_url` returns → `SESSION_FILE` written.
- [ ] **Step 2: Run** `python -m pytest test_sdge_auth.py -v` → FAIL.
- [ ] **Step 3: Implement** the rewrite; `pip install keyring`; write `requirements.txt`; add `.sdge_profile/` to `.gitignore` next to `.sdge_session.json`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: persistent-profile SDGE login with Keychain autofill`

---

### Task 5: Portal session and range download (`sdge_fetch.py`)

**Files:**
- Create: `sdge_fetch.py` (port the logic from `fetch_usage.py`; that file is deleted in Task 8)
- Test: `test_sdge_fetch.py` (pure helpers only; the live portal is checked in Task 9)

**Interfaces:**
- Consumes: `sdge_auth.open_context`, `save_cookies`, `SessionExpired`, `BASE_URL`.
- Produces:
  - `PortalChanged(Exception)`.
  - `class SdgePortal`, a context manager: `SdgePortal(debug: bool = False)`. `__enter__` starts Playwright, calls `open_context(p, headless=not debug)`, goes to `f"{BASE_URL}/Usage/Index"` and waits for `networkidle`. If the final `page.url` doesn't contain `/portal/Usage` → raise `SessionExpired`. `__exit__` calls `save_cookies` only when no exception occurred, then closes.
    - `bill_end_labels() -> list[str]`: clicks `text=Month`, returns all matching `"Mon D"` labels in DOM order (same JS as `fetch_usage.py`). Raises `PortalChanged` if there are none.
    - `download_csv(start: date, end: date) -> bytes`: opens `text=Green Button Download`, sets the From date (first `.calText`) and To date (second `.calText`) with `_pick_date`, makes sure the CSV radio is checked, captures the download. Wraps Playwright `TimeoutError` as `PortalChanged`.
  - `_pick_date(page, field_index: int, target: date)`: opens the calendar and moves `.prev`/`.next` until the shown month equals the target month (at most 36 clicks). Clicks `td.day:not(.old):not(.new)` with exact text `target.day`, falling back to the existing `td` filter.
  - `parse_calendar_header(text: str) -> date`: `"April 2026"` or `"April\n2026"` → `date(2026, 4, 1)`; raises `PortalChanged` otherwise.
  - `--debug` keeps the `page.pause()` points from `fetch_usage.py` (after load, after labels, after the dialog opens, after the dates are set).

- [ ] **Step 1: Write failing tests:** `test_parse_calendar_header_variants` (`"April 2026"`, `"April\n2026"`, `" December 2026 "`) and `test_parse_calendar_header_bad` → `PortalChanged`.
- [ ] **Step 2: Run** `python -m pytest test_sdge_fetch.py -v` → FAIL.
- [ ] **Step 3: Implement** `sdge_fetch.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: SdgePortal with arbitrary date-range download`

---

### Task 6: CLI and orchestration (`sdge_cli.py`)

**Files:**
- Create: `sdge_cli.py`
- Test: `test_sdge_cli.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces:
  - `get_usage(store: UsageStore, start: date | None, end: date | None, cycle: str | None, today: date, now: datetime, portal_factory: Callable[[], SdgePortal], refresh: bool = False) -> dict`.
    - Resolve the range: if `cycle` is given and `bill_ends_stale(store.bill_ends(), today)`, open a portal, then `store.set_bill_ends(infer_bill_end_dates(portal.bill_end_labels(), today))`, then `cycle_range`. Otherwise validate the explicit dates: `start > end` → `ValueError`; `end > today` → clamp to `today` and add a warning.
    - `need = [d for d in store.missing_days(start, min(end, today - 1 day)) if refresh or not store.recently_attempted(d, now)]`. If `need` is non-empty: in one portal session (reusing the one opened for labels, if any), `download_csv(min(need), max(need))` → `parse_readings` → `store.add_readings`, then `store.record_attempts(need, now)`.
    - Return `summarize(store.readings(start, end))`, plus `start`, `end` (ISO), `meter_number`, `data_through` (date of the last reading in range, or `None`), `source` (`"sdge"` if downloaded, else `"cache"`), `warnings: list[str]` (includes `"No data yet for <first>–<last> (SDGE usually lags 1–2 days)"` for days still missing), and `recommendation = get_charging_recommendation(summary)`.
  - `main(argv: list[str] | None = None) -> int`, with subcommands:
    - `usage (--cycle {current,previous} | --from YYYY-MM-DD --to YYYY-MM-DD) [--refresh] [--debug] [--json]`: `--json` prints `json.dumps(result, indent=2)`; otherwise a short table like the `sdge_usage.py` CLI.
    - `login [--save-credentials]`: with the flag, prompt with `input("SDGE username: ")` and `getpass.getpass()`, then `save_credentials`. Prints `Opening SDGE sign-in window…` and, on success, `✓ Logged in to SDGE`.
    - `status`: whether a session exists, whether Keychain credentials exist, cache coverage, last bill end date.
    - `logout [--forget-credentials]`.
    - `install-skill` (Task 7).
  - Map exceptions to exit codes: `ValueError`/argparse → 1, `SessionExpired`/`FileNotFoundError` from auth → 2, `PortalChanged` → 3, `LoginCancelled` → 4. Each prints `ERROR <kind>: <message>` to stderr; `<kind>` ∈ `bad_input, session_expired, portal_changed, login_cancelled`.
  - DB path: `Path(__file__).parent / "data" / "usage.db"`.

- [ ] **Step 1: Write failing tests** with a `FakePortal` (records calls; returns canned labels and a CSV built from the Task 1 fixture style) and a tmp `UsageStore`:
  - `test_cycle_current_uses_cached_bill_ends`: store has bill ends `[11/12, 12/11]`, today 12/20 → range `12/12–12/20`, `bill_end_labels` not called.
  - `test_fetches_only_missing_span`: cache has complete 12/12–12/15, query 12/12–12/18 with today 12/20 → `download_csv(12/16, 12/18)` called once.
  - `test_all_cached_no_portal`: everything cached → `portal_factory` never called, `source == "cache"`.
  - `test_lagging_days_not_refetched_within_6h`: the portal returns no data for 12/18–12/19; the first call downloads and warns; a second call 1 h later doesn't open the portal and still warns; with `refresh=True` it downloads again.
  - `test_from_after_to_is_error`: `main(["usage","--from","2026-12-10","--to","2026-12-01"])` → returns 1, no portal.
  - `test_future_end_clamped`: `--to` tomorrow → `end == today` and a warning present.
  - `test_session_expired_exit_2`: `FakePortal.__enter__` raises `SessionExpired` → `main` returns 2 and stderr starts with `ERROR session_expired`.
  - `test_portal_changed_exit_3` and `test_login_cancelled_exit_4` (monkeypatch `sdge_auth.login`).
- [ ] **Step 2: Run** `python -m pytest test_sdge_cli.py -v` → FAIL.
- [ ] **Step 3: Implement** `sdge_cli.py`. `portal_factory` and `today`/`now` are injectable for tests; `main` wires in the real ones.
- [ ] **Step 4: Run** `python -m pytest -v` → all PASS.
- [ ] **Step 5: Commit** `feat: sdge_cli with cached usage queries and exit codes`

---

### Task 7: The skill (`skill/SKILL.md.template` + `install-skill`)

**Files:**
- Create: `skill/SKILL.md.template`
- Modify: `sdge_cli.py` (add `install_skill(dest_dir: Path) -> Path`)
- Test: `test_sdge_cli.py`

**Interfaces:**
- Produces: `install_skill(dest_dir=Path.home()/".claude"/"skills"/"sdge-usage") -> Path` renders the template, replacing `{{PYTHON}}` with `sys.executable` and `{{CLI}}` with the absolute path of `sdge_cli.py`, writes `dest_dir/SKILL.md`, and returns its path. `main(["install-skill"])` prints the path.

**Template content (the decisions it must encode):**
- Frontmatter: `name: sdge-usage`; `description:` *Use when the user asks about their SDGE electricity usage, solar export, net kWh, TOU periods, their billing cycle, or when to charge their EV. Fetches real 15-minute data from SDGE.*
- Map the question to a command: "this billing cycle" → `usage --cycle current --json`; "last bill" → `--cycle previous`; explicit or relative dates ("last week", "Nov 1 to 15") → resolve to absolute `YYYY-MM-DD` using today's date, then `--from/--to`.
- Run every command as `{{PYTHON}} {{CLI}} ...`. `usage` may take up to 2 min on a cache miss (set the Bash timeout to 180000).
- Exit codes: `2` → tell the user "Your SDGE session has expired, so I'm opening a sign-in window. Please log in there." → run `login` with Bash timeout 360000 → on 0, retry the original command once. `4` → ask whether to try again. `3` → say the SDGE portal layout probably changed and suggest `usage ... --debug` in this repo. If no Keychain credentials exist (`status`), suggest once that the user run `! {{PYTHON}} {{CLI}} login --save-credentials` (it's interactive, so Claude can't run it).
- Answer format: date range and `data_through`, a table of Super Off-Peak / Off-Peak / On-Peak / Total kWh; negative = net solar export; the recommendation's `reason`; any `warnings`. The `daily` data is only for follow-up questions. Include the EV-TOU-5 schedule table from CLAUDE.md for reference.

- [ ] **Step 1: Write failing test** `test_install_skill_renders_paths`: `install_skill(tmp_path)` → the file exists, contains `sys.executable` and the absolute `sdge_cli.py` path, and contains no `{{`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Write the template and implement `install_skill`.**
- [ ] **Step 4: Run** `python -m pytest -v` → PASS.
- [ ] **Step 5: Commit** `feat: sdge-usage Claude skill template and installer`

---

### Task 8: Remove the dashboard, Tesla code and cron; update docs

**Files:**
- Delete: `app.py`, `templates/`, `fetch_usage.py`, `tesla_charge.py`, `save_tesla_session.py`
- Modify: `CLAUDE.md`, `README.md` (new v0.7.0 release note)

- [ ] **Step 1:** `git rm -r app.py templates fetch_usage.py tesla_charge.py save_tesla_session.py`
- [ ] **Step 2:** `grep -rn "flask\|tesla\|fetch_usage\|app.py" --include=*.py --include=*.md . | grep -v docs/superpowers` → nothing left except intended history notes in README release notes.
- [ ] **Step 3:** Rewrite CLAUDE.md (commands, architecture of the 6 modules, exit codes, skill install, file list) and README (setup: `pip install -r requirements.txt`, `playwright install chromium`, `python sdge_cli.py install-skill`, `python sdge_cli.py login --save-credentials`; example questions; the manual `sdge_usage.py` CLI kept).
- [ ] **Step 4:** `python -m pytest -v` → all PASS; `python sdge_usage.py --help`-style smoke test: `python sdge_usage.py` prints the usage line and exits 1, as before.
- [ ] **Step 5: Commit** `chore: remove Flask dashboard, Tesla and cron; document skill workflow`

---

### Task 9: Live check with the user (needs a real SDGE login)

- [ ] **Step 1:** `python sdge_cli.py install-skill` → prints `~/.claude/skills/sdge-usage/SKILL.md`.
- [ ] **Step 2:** The user runs `! python sdge_cli.py login --save-credentials` → a Chrome window opens with fields filled in; after sign-in it closes and prints `✓ Logged in to SDGE`. If autofill selectors miss, inspect the page and fix them in `sdge_auth.login`.
- [ ] **Step 3:** `python sdge_cli.py usage --cycle current --json` → exit 0, sensible `start`, `data_through` within 1–3 days of today, and the categorized total matches SDGE's portal. If it exits 3, rerun with `--debug` and fix the selectors in `sdge_fetch.py`.
- [ ] **Step 4:** `python sdge_cli.py usage --from <30 days ago> --to <20 days ago> --json` → exit 0. Run again → `source == "cache"`, under 1 s.
- [ ] **Step 5:** In a fresh Claude Code session in another folder, ask "what's my SDGE usage this billing cycle?" → the skill triggers and answers. Then `python sdge_cli.py logout`, ask again → Claude announces the login window, the user signs in, Claude answers.
- [ ] **Step 6:** Commit any selector fixes: `fix: adjust SDGE portal selectors after live check`
