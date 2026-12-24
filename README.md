# SDGE Usage — Claude skill for EV-TOU-5 solar + EV owners

Ask Claude Code about your SDGE electricity usage and get an answer with real data:

> "What's my usage this billing cycle?"
> "How much did I export from Nov 1 to Nov 15?"
> "When should I charge the car?"

Claude runs a local CLI that downloads your 15-minute interval data from SDGE, caches it, splits net kWh into EV-TOU-5 periods (Super Off-Peak / Off-Peak / On-Peak), and recommends an EV charging window.

> **Negative kWh = net solar export** (you produced more than you consumed).

---

## Install (new Mac, from scratch)

Requirements: macOS, [Claude Code](https://claude.com/claude-code), Google Chrome (recommended), an SDGE account. The installer offers to install `uv` with Homebrew if it's missing.

```bash
git clone https://github.com/zhen9910/sdge_usage
cd sdge_usage
./install.sh
```

`install.sh`:
1. checks macOS, `uv`, Claude Code and a browser (offers Playwright's Chromium if Chrome is missing)
2. builds the Python environment with `uv` (dependencies are declared inside `sdge_cli.py`)
3. installs the **sdge-usage** Claude Code plugin from a clean export of the committed files
4. offers to save your SDGE username/password in the macOS Keychain and sign in once

Re-running it is safe. Update with `git pull && ./install.sh`. Uninstall with
`claude plugin uninstall sdge-usage@sdge-usage && claude plugin marketplace remove sdge-usage`.

Your session, browser profile and usage cache live in `~/Library/Application Support/sdge-usage/` (override with `SDGE_USAGE_HOME`), so reinstalling or updating keeps them.

## Using it

In Claude Code (any folder), just ask. When your SDGE session expires, Claude opens the sign-in window, which signs in by itself with your saved credentials, and carries on. SDGE limits repeated sign-ins; if it says it is "unable to process your request", Claude answers from the data already saved on your Mac and tells you which days are missing. Try again in a few hours.

You can also run the CLI yourself through the plugin's wrapper:

```bash
skills/sdge-usage/scripts/sdge usage --cycle current
skills/sdge-usage/scripts/sdge usage --from 2026-11-01 --to 2026-11-15 --json
skills/sdge-usage/scripts/sdge status
skills/sdge-usage/scripts/sdge logout [--forget-credentials]
```

SDGE publishes usage with a 1–2 day lag; the output says how far the data goes.

## Manual file analysis (original CLI)

```bash
python src/sdge_usage.py ./Electric_15_Minute_*.csv
```

---

## Release Notes

### v0.8.0 (2026-12-20)
- **Claude Code plugin** — `.claude-plugin/` manifests, `skills/sdge-usage/` with a `uv` wrapper; replaces `install-skill`
- **`install.sh`** — from-scratch setup: prerequisites, Python env, plugin install, first sign-in
- **Per-user state** — session, profile and cache moved to `~/Library/Application Support/sdge-usage/` (migrated automatically)
- **Auto sign-in** — fills and submits the SDGE form (invisible reCAPTCHA v3), detects SDGE's sign-in throttling

### v0.7.0 (2026-12-20)
- **Claude skill** — `sdge-usage` skill + `sdge_cli.py`; ask Claude for a billing cycle or any date range
- **Claude-style login** — persistent Chrome profile, Keychain autofill, cookies refreshed on every fetch; Claude opens the sign-in window when the session expires
- **Local cache** — SQLite cache of 15-minute readings; only missing days are downloaded
- **Removed** — Flask dashboard, cron fetcher and Tesla integration

### v0.6.0 (2026-04-26)
- **Rate plan correction** — updated all references from TOU-DR1 to EV-TOU-5; midday 10 AM–2 PM window is Super Off-Peak year-round on weekdays (not seasonal)

### v0.5.0 (2026-04-12)
- **EV Charging Dashboard** — full web UI replacing the single upload-and-display flow
- **In-app SDGE connect** — one-click browser login flow; no terminal commands needed
- **Automated SDGE fetch** — Playwright headless scraper downloads current billing period CSV via Green Button Download
- **Charging recommendation** — surplus-aware logic recommends Super Off-Peak (midnight–6 AM) or Off-Peak (9 PM–midnight) based on real billing data
- **Tesla integration** — `save_tesla_session.py` + `tesla_charge.py`; one-click charge scheduling from dashboard
- **Staleness warning** — yellow banner when `data/current.json` is older than 48 hours
- **Loading states** — spinner feedback during SDGE login (~60s) and data fetch (~30s)

### v0.1.0 (2023-04-07)
- Initial CLI tool — parse SDGE 15-minute interval XLSX/CSV exports
- Categorise usage into EV-TOU-5 periods: Super Off-Peak, Off-Peak, On-Peak
- Print net kWh per period to stdout
