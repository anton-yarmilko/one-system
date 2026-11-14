#!/usr/bin/env bash
# Claude Code statusLine tap: saves the rate_limits block Claude Code sends on stdin to
# ~/.agents/state/claude-limits.json (read by agents-limits), then hands the same JSON to the
# real statusline (Weave). Never prints anything of its own, never fails the statusline.
IN="$(cat)"
OUT="$HOME/.agents/state/claude-limits.json"
printf '%s' "$IN" | /usr/bin/python3 -c '
import json, sys, time
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
rl = d.get("rate_limits")
if not rl:
    sys.exit(0)
out = {"rate_limits": rl, "model": (d.get("model") or {}).get("display_name"),
       "context": d.get("context_window"), "cost": d.get("cost"), "seen_at": int(time.time())}
p = sys.argv[1]
open(p + ".tmp", "w").write(json.dumps(out))
import os; os.replace(p + ".tmp", p)
' "$OUT" 2>/dev/null
printf '%s' "$IN" | "$HOME/.weave/cc-statusline.sh"
