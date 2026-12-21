#!/usr/bin/env bash
# Install the sdge-usage Claude Code plugin on this Mac, from scratch.
#
#   git clone https://github.com/zhen9910/sdge_usage && cd sdge_usage && ./install.sh
#
# Steps (each is skipped when already done, so re-running is safe):
#   1. check macOS, uv and a browser (Google Chrome, or Playwright's Chromium)
#   2. build the Python environment (uv, from src/sdge_cli.py's inline metadata)
#      and move state from older versions into ~/Library/Application Support/sdge-usage
#   3. register this folder as a Claude Code marketplace and install the plugin
#   4. optionally save SDGE credentials (Keychain) and sign in once
#
# Options: --skip-login   don't offer the SDGE sign-in at the end
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WRAPPER="$REPO/skills/sdge-usage/scripts/sdge"
PLUGIN_ID="sdge-usage@sdge-usage"
SKIP_LOGIN=0

for arg in "$@"; do
    case "$arg" in
        --skip-login) SKIP_LOGIN=1 ;;
        -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (try --help)" >&2; exit 1 ;;
    esac
done

step() { printf '\n==> %s\n' "$*"; }
ok()   { printf '    ✓ %s\n' "$*"; }
die()  { printf '    ✗ %s\n' "$*" >&2; exit 1; }
# Ask a yes/no question on the terminal; "no" when there is no terminal.
ask()  { local reply; read -r -p "    $1 [y/N] " reply </dev/tty 2>/dev/null || return 1; [[ "$reply" =~ ^[Yy] ]]; }

# ── 1. Prerequisites ─────────────────────────────────────────────────────────
step "Checking prerequisites"
[[ "$(uname -s)" == "Darwin" ]] || die "sdge-usage currently supports macOS only."
ok "macOS"

if ! command -v uv >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1 && ask "uv is not installed. Install it with Homebrew now?"; then
        brew install uv
    else
        die "uv is required. Install it with 'brew install uv' (see https://docs.astral.sh/uv/) and re-run."
    fi
fi
ok "uv $(uv --version | awk '{print $2}')"

command -v claude >/dev/null 2>&1 || die "Claude Code CLI ('claude') not found. Install Claude Code first."
ok "Claude Code $(claude --version 2>/dev/null | awk '{print $1}')"

if [[ -d "/Applications/Google Chrome.app" || -d "$HOME/Applications/Google Chrome.app" ]]; then
    ok "Google Chrome"
elif ask "Google Chrome not found. Download Playwright's Chromium instead (~150 MB)?"; then
    uv run --quiet --with playwright python -m playwright install chromium
    ok "Chromium (Playwright)"
else
    die "A browser is needed to sign in to SDGE. Install Google Chrome and re-run."
fi

# ── 2. Python environment + state ────────────────────────────────────────────
step "Preparing the Python environment (first run downloads dependencies)"
STATUS="$("$WRAPPER" status)" || die "src/sdge_cli.py failed to start; output above."
ok "dependencies installed; state in ~/Library/Application Support/sdge-usage"

# Older versions installed a generated personal skill with the same name.
LEGACY_SKILL="$HOME/.claude/skills/sdge-usage"
if [[ -f "$LEGACY_SKILL/SKILL.md" ]] && grep -q "sdge_cli.py" "$LEGACY_SKILL/SKILL.md"; then
    rm -rf "$LEGACY_SKILL"
    ok "removed old personal skill at ~/.claude/skills/sdge-usage (replaced by the plugin)"
fi

# ── 3. Claude Code plugin ────────────────────────────────────────────────────
step "Installing the Claude Code plugin"
# Claude Code copies a folder marketplace wholesale, ignored files included
# (.env, local settings, data). Install from an export of committed files only.
SOURCE="$REPO"
if git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1; then
    SOURCE="$HOME/Library/Application Support/sdge-usage/plugin-source"
    rm -rf "$SOURCE" && mkdir -p "$SOURCE"
    git -C "$REPO" archive HEAD | tar -x -C "$SOURCE"
    ok "exported committed files ($(git -C "$REPO" rev-parse --short HEAD)) to $SOURCE"
    if [[ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]]; then
        printf '    ! uncommitted changes in %s are not installed\n' "$REPO"
    fi
fi

CURRENT_SOURCE="$(claude plugin marketplace list 2>/dev/null | grep -A1 "❯ sdge-usage$" | sed -n 's/.*Source: [A-Za-z]* (\(.*\))$/\1/p' \
    | sed -e 's/^“//' -e 's/”$//' -e 's/^"//' -e 's/"$//')"  # paths with spaces are quoted
if [[ -n "$CURRENT_SOURCE" && "$CURRENT_SOURCE" != "$SOURCE" ]]; then
    claude plugin uninstall "$PLUGIN_ID" >/dev/null 2>&1 || true
    claude plugin marketplace remove sdge-usage >/dev/null
    ok "removed marketplace that pointed at $CURRENT_SOURCE"
    CURRENT_SOURCE=""
fi
if [[ -n "$CURRENT_SOURCE" ]]; then
    claude plugin marketplace update sdge-usage >/dev/null
    ok "marketplace 'sdge-usage' refreshed"
else
    claude plugin marketplace add "$SOURCE" >/dev/null
    ok "marketplace 'sdge-usage' added"
fi

# `plugin update` keeps the cached copy when the version number is unchanged,
# so reinstall. The plugin keeps no state of its own (that lives in
# ~/Library/Application Support/sdge-usage), so this loses nothing.
if claude plugin list 2>/dev/null | grep -q "❯ $PLUGIN_ID$"; then
    claude plugin uninstall "$PLUGIN_ID" >/dev/null
fi
claude plugin install "$PLUGIN_ID" --scope user >/dev/null
ok "plugin $PLUGIN_ID installed (commit $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo n/a))"

# ── 4. SDGE sign-in ──────────────────────────────────────────────────────────
if grep -q "^Session: *saved" <<<"$STATUS"; then
    step "SDGE session already saved"
elif [[ $SKIP_LOGIN -eq 0 ]] && ask "Save your SDGE username/password in the Keychain and sign in now?"; then
    step "Signing in to SDGE (dialogs ask for your credentials, then a Chrome window signs in)"
    "$WRAPPER" login --save-credentials || echo "    Sign-in didn't finish; Claude will offer it again on your first question."
else
    step "Skipping SDGE sign-in; Claude will open the sign-in window on your first question"
fi

cat <<EOF

Done. Start a new Claude Code session (anywhere) and ask, for example:
    "What's my SDGE usage this billing cycle?"
    "Tell me the usage from December 1 to December 19"

Update later:  cd "$REPO" && git pull && ./install.sh
Uninstall:     claude plugin uninstall $PLUGIN_ID && claude plugin marketplace remove sdge-usage
EOF
