#!/usr/bin/env bash
# agents-bootstrap.sh - install / repair / verify the one-system layer.
# Safe to re-run: it only creates what is missing and never deletes real files.
set -uo pipefail

ROOT="$HOME/.agents"
BIN="$ROOT/bin"
STATE="$ROOT/state"
BUS="$ROOT/bus"
PLIST="$HOME/Library/LaunchAgents/com.anton.agents-sync.plist"
SYNC="$BIN/agents-sync.sh"
ok()   { printf '  \033[32mok\033[0m   %s\n' "$*"; }
warn() { printf '  \033[33mwarn\033[0m %s\n' "$*"; }
fail() { printf '  \033[31mFAIL\033[0m %s\n' "$*"; RC=1; }
RC=0

echo "==> 1/6 layout"
mkdir -p "$BIN" "$STATE" "$BUS" "$ROOT/skills" "$HOME/.codex/skills" "$HOME/.claude/skills" "$HOME/.hermes/skills/shared"
[ -f "$BUS/TASKS.md" ]     || printf '# Task log\n<!-- YYYY-MM-DD | harness | what | status -->\n' >"$BUS/TASKS.md"
[ -f "$BUS/HANDOFF.md" ]   || printf '# Handoff log\n<!-- newest at the bottom: date | harness | changed | left | next step -->\n' >"$BUS/HANDOFF.md"
[ -f "$BUS/DECISIONS.md" ] || printf '# Decisions\n' >"$BUS/DECISIONS.md"
ok "dirs and bus files"

echo "==> 2/6 sync engine"
if [ -f "$SYNC" ]; then
  chmod +x "$SYNC"; ok "$SYNC"
  bash -n "$SYNC" && ok "syntax clean" || fail "syntax error in agents-sync.sh"
else
  fail "missing $SYNC - restore it before continuing"; exit 1
fi
[ -f "$ROOT/AGENTS.md" ] && ok "shared contract present" || fail "missing $ROOT/AGENTS.md"

echo "==> 3/6 backups of harness prompts"
for f in "$HOME/.codex/AGENTS.md" "$HOME/.claude/CLAUDE.md" "$HOME/.hermes/SOUL.md"; do
  b="$STATE/$(basename "$(dirname "$f")")-$(basename "$f").bak"
  [ -f "$f" ] && [ ! -f "$b" ] && cp "$f" "$b" && ok "backed up $f"
done
ok "backups in $STATE"

echo "==> 4/6 launchd watcher"
if [ -f "$PLIST" ]; then
  launchctl unload "$PLIST" >/dev/null 2>&1
  if launchctl load -w "$PLIST" >/dev/null 2>&1; then ok "com.anton.agents-sync loaded"
  else fail "could not load $PLIST"; fi
else
  fail "missing $PLIST"
fi

echo "==> 5/6 full sync"
rm -rf "$STATE/.sync.lock"
"$SYNC" sync | sed 's/^/  /'

echo "==> 6/6 verify"
STAT="$("$SYNC" status)"
echo "  $STAT"
n_reg=$(echo "$STAT" | sed -n 's/.*skills=\([0-9]*\).*/\1/p')
n_cdx=$(echo "$STAT" | sed -n 's/.*codex=\([0-9]*\).*/\1/p')
n_cld=$(echo "$STAT" | sed -n 's/.*claude=\([0-9]*\).*/\1/p')
[ "$n_reg" = "$n_cdx" ] && ok "codex in sync ($n_cdx)"  || fail "codex $n_cdx != registry $n_reg"
[ "$n_reg" = "$n_cld" ] && ok "claude in sync ($n_cld)" || fail "claude $n_cld != registry $n_reg"
broken=$(find "$HOME/.codex/skills" "$HOME/.claude/skills" "$HOME/.hermes/skills/shared" -maxdepth 1 -type l ! -exec test -e {} \; -print 2>/dev/null | wc -l | tr -d ' ')
[ "$broken" = "0" ] && ok "no broken symlinks" || fail "$broken broken symlinks"
for f in "$HOME/.codex/AGENTS.md" "$HOME/.claude/CLAUDE.md" "$HOME/.hermes/SOUL.md"; do
  grep -q 'AGENTS-CORE:BEGIN' "$f" 2>/dev/null && ok "contract in $(basename "$f")" || fail "contract missing in $f"
done
if command -v hermes >/dev/null 2>&1; then
  h="$(hermes skills list 2>/dev/null | grep -m1 'hub-installed')"
  [ -n "$h" ] && ok "hermes: $h" || warn "hermes CLI did not report (harmless)"
fi
echo
[ "$RC" = "0" ] && echo "ALL GOOD - watcher is live, skills propagate automatically." \
                || echo "FINISHED WITH PROBLEMS - see FAIL lines above."
exit $RC
