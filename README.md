# SDGE Usage — Claude skill for EV-TOU-5 solar + EV owners

Ask Claude Code about your SDGE electricity usage and get an answer with real data:

> "What's my usage this billing cycle?"
> "How much did I export from Nov 1 to Nov 15?"
> "When should I charge the car?"

Claude runs a local CLI that downloads your 15-minute interval data from SDGE, caches it, splits net kWh into EV-TOU-5 periods (Super Off-Peak / Off-Peak / On-Peak), and recommends an EV charging window.

> **Negative kWh = net solar export** (you produced more than you consumed).

---

## Setup

Requirements: Python 3.10+, Google Chrome (recommended), an SDGE account.

```bash
pip install -r requirements.txt
playwright install chromium                    # fallback if Chrome isn't installed
python sdge_cli.py install-skill               # installs ~/.claude/skills/sdge-usage
python sdge_cli.py login --save-credentials    # one-time: saves username/password in the macOS Keychain
```

`login` opens a Chrome window, fills in your saved details and signs in; the window closes by itself. If SDGE asks for a two-factor code or shows a reCAPTCHA challenge, complete it in that window.

## Using it

In Claude Code (any folder), just ask. When your SDGE session expires, Claude opens the sign-in window, which signs in by itself, and carries on.

You can also run the CLI yourself:

```bash
python sdge_cli.py usage --cycle current
python sdge_cli.py usage --from 2026-11-01 --to 2026-11-15 --json
python sdge_cli.py status
python sdge_cli.py logout [--forget-credentials]
```

SDGE publishes usage with a 1–2 day lag; the output says how far the data goes.

## Manual file analysis (original CLI)

```bash
python sdge_usage.py ./Electric_15_Minute_*.csv
```

---

## Release Notes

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
