---
name: sdge-usage
description: Use when the user asks about their SDGE electricity usage, solar export, net kWh, TOU periods (Super Off-Peak / Off-Peak / On-Peak), their current or previous billing cycle, usage between two dates, or when to charge their EV. Fetches real 15-minute interval data from their SDGE account.
---

# SDGE usage

Answer questions about the user's SDGE electricity usage (EV-TOU-5 rate plan, rooftop solar) by running a local CLI. Every command is:

```bash
"<base directory>/scripts/sdge" <subcommand> ...
```

`<base directory>` is the "Base directory for this skill" shown when this skill loaded; use that absolute path. The wrapper runs the CLI with `uv`, which installs its Python dependencies on first use. If it reports that `uv` is missing, tell the user to run `install.sh` from the sdge-usage repo (or `brew install uv`).

## 1. Pick the command

| The user asks about | Command |
|---|---|
| this / the current billing cycle (or nothing more specific) | `usage --cycle current --json` |
| the last / previous bill | `usage --cycle previous --json` |
| specific or relative dates ("Nov 1 to 15", "last week", "yesterday", "this month") | `usage --from YYYY-MM-DD --to YYYY-MM-DD --json` |

- Turn relative dates into absolute `YYYY-MM-DD` dates using today's date. "Last week" means the previous Monday–Sunday. A single day means `--from` and `--to` are the same.
- Run `usage` with a Bash timeout of 180000 ms. Cached ranges return instantly; anything not cached is downloaded from SDGE by a headless browser (20–60 s).
- Run `usage` commands one at a time, never in parallel: they share one browser profile.
- Add `--refresh` only if the user asks for the latest numbers again after you reported missing recent days.
- `--offline` answers from cached data only and never contacts SDGE. Use it only as the fallback in section 2.

## 2. Handle the exit code

| Exit | Meaning | What to do |
|---|---|---|
| 0 | OK | Answer (section 3). |
| 1 | Bad input or other error | `ERROR bad_input:` → fix the dates and run again. Any other kind (`browser_error`, `keychain_error`, or a traceback) → tell the user the message and don't retry. |
| 2 | No session or session expired | Tell the user: "I need to sign in to SDGE, so I'm opening a sign-in window. With saved credentials it signs in by itself; otherwise please log in there." Run `login` with a Bash timeout of 360000 ms. If it exits 0, run the original `usage` command again (once). If `login` fails, follow the exit 4 row. |
| 3 | SDGE portal changed | Tell the user the SDGE website layout seems to have changed and the downloader needs updating; they can inspect it by running `usage ... --debug` with the same wrapper. Don't retry. |
| 4 | Login cancelled, timed out, or refused | If the message suggests `login --manual`, SDGE refused the automatic sign-in but may accept the user's own. Tell the user: "SDGE refused the automatic sign-in, so I'm opening the window again. Please type your login and click Log in yourself; you have 5 minutes." Run `login --manual` once (Bash timeout 360000 ms). If it exits 0, run the original `usage` command again (once). If it is refused too, use the fallback below and tell the user to try again in a few hours. For a cancelled or timed-out login, use the fallback below and ask whether to open the sign-in window again. Per user request, never run plain `login` or `login --manual` more than once each. |

**Fallback when sign-in fails.** Run the original `usage` command with `--offline` added. It answers from cached data without contacting SDGE. Answer as in section 3, say plainly that the numbers come from saved data, and name the missing days from `warnings`. If it fails too (for example, no cached billing dates yet), just explain the sign-in problem.

Login notes:
- With credentials saved in the Keychain, the window fills them in and clicks Log in by itself (SDGE uses invisible reCAPTCHA v3). If SDGE shows a visible reCAPTCHA challenge or asks for a two-factor code, the user completes it in the window. Never try to solve those yourself.
- `login --manual` never fills in or submits the form, even with saved credentials. Go straight to it if the user asks to sign in by hand.
- If `status` shows `Credentials: not saved`, offer once to save them for auto-fill. If the user agrees, run `login --save-credentials` (Bash timeout 360000 ms): macOS dialogs ask for the username and password (stored in the Keychain, never seen by you), then the sign-in window opens.

## 3. Answer

From the JSON:
- Say the date range (`start` – `end`) and `data_through` (the last day with data).
- Show a small table: Super Off-Peak, Off-Peak, On-Peak and Total, in kWh to one decimal place. **Negative kWh = net solar export** (more produced than used in that period). Positive = drawn from the grid.
- Give the EV charging advice from `recommendation.reason`.
- Mention every entry in `warnings`, in plain words. SDGE usually publishes with a 1–2 day lag, so the most recent days are often missing.
- Keep `daily` for follow-up questions (best or worst day, trend, a specific date). Don't dump it unprompted.

Other commands: `status` (session, Keychain credentials, cached date range, last bill end) and `logout` (clears the session; `--forget-credentials` also removes the Keychain entries).

## EV-TOU-5 schedule (for explaining periods)

| Hours | Weekday | Weekend / holiday |
|---|---|---|
| 12 AM – 6 AM | Super Off-Peak | Super Off-Peak |
| 6 AM – 10 AM | Off-Peak | Super Off-Peak |
| 10 AM – 2 PM | Super Off-Peak | Super Off-Peak |
| 2 PM – 4 PM | Off-Peak | Off-Peak |
| 4 PM – 9 PM | On-Peak | On-Peak |
| 9 PM – 12 AM | Off-Peak | Off-Peak |
