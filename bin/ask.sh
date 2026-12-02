#!/usr/bin/env bash
# ask.sh - hand a task to another agent on this machine and get the answer back.
#   ask.sh codex  "<prompt>"     -> OpenAI Codex CLI (non-interactive)
#   ask.sh claude "<prompt>"     -> Claude Code CLI (headless)
#   ask.sh claude-text "<prompt>" -> one self-contained text task with tools disabled
#   ask.sh hermes "<prompt>"     -> Hermes Agent (one-shot)
#   ask.sh local  "<prompt>"     -> local 9B model on llama.cpp (free, offline, text only)
#   ask.sh doctor                -> report which agents are reachable
# Claude and Codex usage is recorded in ~/.agents/state/delegation-usage.jsonl.
set -uo pipefail

STATE="$HOME/.agents/state"
mkdir -p "$STATE"
USAGE_HELPER="$(dirname "$0")/delegation_usage.py"

# codex ships inside the ChatGPT app; the npm copy is the fallback
# The app has moved its CLI between releases, and a stale copy cannot run the account's current
# model ("requires a newer version of Codex"). So: collect every copy, keep the highest version.
CODEX_BIN=""; best=""
for c in "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex" \
         "/Applications/ChatGPT.app/Contents/Resources/codex" \
         "$HOME/.npm-global/bin/codex" "$(command -v codex 2>/dev/null)"; do
  [ -n "$c" ] && [ -x "$c" ] || continue
  v="$("$c" --version 2>/dev/null | awk '{print $NF}')"
  if [ -z "$best" ] || [ "$(printf '%s\n%s\n' "$best" "$v" | sort -V | tail -1)" = "$v" ] && [ "$v" != "$best" ]; then
    best="$v"; CODEX_BIN="$c"
  fi
done

CLAUDE_BIN="$(command -v claude 2>/dev/null)"
HERMES_BIN="$(command -v hermes 2>/dev/null)"

# The default reachability check only checks binaries and authentication.
# Use --live when a model response is needed.
doctor() {
  live=""; [ "${1:-}" = "--live" ] && live=1
  printf '%-8s %-58s %s\n' AGENT BINARY STATUS

  if [ -n "$CODEX_BIN" ]; then
    if [ -s "$HOME/.codex/auth.json" ]; then st="ready (auth present)"; else st="NO AUTH - open the ChatGPT app and sign in"; fi
    [ -n "$live" ] && { case "$("$CODEX_BIN" exec --skip-git-repo-check "say OK" </dev/null 2>&1)" in
        *OK*) st="reachable (live)" ;; *limit*) st="QUOTA EXHAUSTED" ;; *) st="FAILS (live)" ;; esac; }
    printf '%-8s %-58s %s\n' codex "$CODEX_BIN" "$st"
  else printf '%-8s %-58s %s\n' codex - "not installed"; fi

  if [ -n "$CLAUDE_BIN" ]; then
    if "$CLAUDE_BIN" auth status >/dev/null 2>&1; then st="ready (logged in)"
    else st="NOT LOGGED IN - run: claude  then  /login"; fi
    [ -n "$live" ] && { case "$("$CLAUDE_BIN" -p "say OK" </dev/null 2>&1 | tail -3)" in
        *OK*) st="reachable (live)" ;; *login*|*Not\ logged*) st="NOT LOGGED IN" ;; *) st="FAILS (live)" ;; esac; }
    printf '%-8s %-58s %s\n' claude "$CLAUDE_BIN" "$st"
  else printf '%-8s %-58s %s\n' claude - "not installed"; fi

  if [ -n "$HERMES_BIN" ]; then
    [ -s "$HOME/.hermes/auth.json" ] && st="ready (auth present)" || st="installed (no auth file)"
    printf '%-8s %-58s %s\n' hermes "$HERMES_BIN" "$st"
  else printf '%-8s %-58s %s\n' hermes - "not installed"; fi

  if command -v gemini >/dev/null 2>&1; then
    if [ -n "${GEMINI_API_KEY:-}" ] || security find-generic-password -s gemini -a key >/dev/null 2>&1; then st="ready (API key, free tier)"; else st="NO API KEY - free key: aistudio.google.com/apikey, then: security add-generic-password -s gemini -a key -w"; fi
    printf '%-8s %-58s %s\n' gemini "$(command -v gemini)" "$st"
  else printf '%-8s %-58s %s\n' gemini - "not installed"; fi

  if security find-generic-password -s jevrouter -a key >/dev/null 2>&1; then
    printf '%-8s %-58s %s\n' openrtr "$HOME/.agents/bin/or" "ready (key in Keychain) - see: or limits"
  else printf '%-8s %-58s %s\n' openrtr - "NO KEY - run: jevrouter-key openrouter"; fi

  if "$HOME/.agents/bin/llm-local" --available; then
    "$HOME/.agents/bin/llm-local" status >/dev/null && st="$("$HOME/.agents/bin/llm-local" status | awk '{print $1}')"
    printf '%-8s %-58s %s\n' local "$HOME/.agents/bin/llm-local" "ready ($st; free, offline, 9B)"
  else printf '%-8s %-58s %s\n' local - "not installed (brew install llama.cpp, then: llm-local start)"; fi

  if [ -s "$STATE/delegation-cost.tsv" ]; then
    printf '\nlast delegations (tokens):\n'
    tail -5 "$STATE/delegation-cost.tsv" | awk -F'\t' '{printf "  %s  %-7s %8s  %s\n",$1,$2,$3,$4}'
  fi
}

TARGET="${1:-}"; shift 2>/dev/null
case "$TARGET" in
  doctor|"") doctor "${1:-}"; exit 0 ;;
esac
PROMPT="${*:-}"
[ -n "$PROMPT" ] || { echo "usage: ask.sh <codex|claude|claude-text|hermes> \"<prompt>\"" >&2; exit 2; }

# the receiving agent shares the same contract, so point it at the bus
PREAMBLE="You are being called by another agent on Anton's machine. The shared contract is in ~/.agents/AGENTS.md and the skill catalog in ~/.agents/state/SKILLS.md. Answer the task directly and end with a one-line summary of what you changed, if anything."

case "$TARGET" in
  codex|codex@*)
    [ -n "$CODEX_BIN" ] || { echo "codex CLI not found" >&2; exit 1; }
    # A codex@ target uses OpenRouter credits.
    CARGS=()
    if [ "${TARGET#codex@}" != "$TARGET" ]; then
      OPENROUTER_API_KEY="$(security find-generic-password -s jevrouter -a key -w 2>/dev/null)"; export OPENROUTER_API_KEY
      CARGS=(-p openrouter -m "${TARGET#codex@}")
    fi
    # orchestra hooks (all optional): sandbox per role, last message to a file, reasoning effort
    [ -n "${ASK_CODEX_SANDBOX:-}" ] && CARGS+=(-s "$ASK_CODEX_SANDBOX")
    [ -n "${ASK_CODEX_LAST:-}" ] && CARGS+=(-o "$ASK_CODEX_LAST")
    [ -n "${ASK_CODEX_EFFORT:-}" ] && CARGS+=(-c "model_reasoning_effort=\"$ASK_CODEX_EFFORT\"")
    exec python3 "$USAGE_HELPER" codex "$TARGET" agent "$CODEX_BIN" exec --json --skip-git-repo-check ${CARGS[@]+"${CARGS[@]}"} -- "$PREAMBLE

$PROMPT"
    ;;
  claude|claude@*|claude-text)
    [ -n "$CLAUDE_BIN" ] || { echo "claude CLI not found" >&2; exit 1; }
    # claude@<openrouter-model> runs Claude Code through OpenRouter's Anthropic-compatible
    # endpoint on OpenRouter credits; plain claude uses the subscription.
    LARGS=()
    if [[ "$TARGET" == claude@* ]]; then
      export ANTHROPIC_BASE_URL="https://openrouter.ai/api" ANTHROPIC_API_KEY=""
      ANTHROPIC_AUTH_TOKEN="$(security find-generic-password -s jevrouter -a key -w 2>/dev/null)"; export ANTHROPIC_AUTH_TOKEN
      LARGS=(--model "${TARGET#claude@}")
    fi
    # orchestra hooks: permission mode and model per role
    [ -n "${ASK_CLAUDE_MODE:-}" ] && LARGS+=(--permission-mode "$ASK_CLAUDE_MODE")
    [ -n "${ASK_CLAUDE_MODEL:-}" ] && [[ "$TARGET" != claude@* ]] && LARGS+=(--model "$ASK_CLAUDE_MODEL")
    if [ "$TARGET" = claude-text ]; then
      exec python3 "$USAGE_HELPER" claude "$TARGET" text "$CLAUDE_BIN" -p ${LARGS[@]+"${LARGS[@]}"} \
        --output-format json --tools '' --strict-mcp-config --disable-slash-commands \
        --no-session-persistence --effort low --max-turns 1 -- "$PROMPT"
    fi
    exec python3 "$USAGE_HELPER" claude "$TARGET" agent "$CLAUDE_BIN" -p ${LARGS[@]+"${LARGS[@]}"} \
      --output-format json -- "$PREAMBLE

$PROMPT"
    ;;
  hermes|hermes@*)
    [ -n "$HERMES_BIN" ] || { echo "hermes CLI not found" >&2; exit 1; }
    # hermes@<openrouter-model> runs Hermes on OpenRouter; plain hermes keeps its own default
    HARGS=()
    if [ "${TARGET#hermes@}" != "$TARGET" ]; then
      OPENROUTER_API_KEY="$(security find-generic-password -s jevrouter -a key -w 2>/dev/null)"; export OPENROUTER_API_KEY
      HARGS=(--provider openrouter -m "${TARGET#hermes@}")
    fi
    "$HERMES_BIN" ${HARGS[@]+"${HARGS[@]}"} -z "$PREAMBLE

$PROMPT" </dev/null
    ;;
  gemini|gemini@*)
    # Gemini CLI on the free Google-account tier (sign in once by running: gemini).
    # ASK_GEMINI_MODE: plan (read-only) | auto_edit | yolo (edits + commands). Default yolo.
    GEMINI_BIN="$(command -v gemini 2>/dev/null)"
    [ -n "$GEMINI_BIN" ] || { echo "gemini CLI not found (npm i -g @google/gemini-cli)" >&2; exit 1; }
    # Google ended the free Code Assist (OAuth) tier on 2026-06-18; the free route left is a
    # Gemini API key from aistudio.google.com, kept in the Keychain (service "gemini", account "key").
    if [ -z "${GEMINI_API_KEY:-}" ]; then
      GEMINI_API_KEY="$(security find-generic-password -s gemini -a key -w 2>/dev/null)"; export GEMINI_API_KEY
    fi
    [ -n "$GEMINI_API_KEY" ] && export GEMINI_DEFAULT_AUTH_TYPE=gemini-api-key
    GARGS=(--skip-trust --approval-mode "${ASK_GEMINI_MODE:-yolo}")
    [ "${TARGET#gemini@}" != "$TARGET" ] && GARGS+=(-m "${TARGET#gemini@}")
    TMPOUT="$(mktemp)" || exit 1
    trap 'rm -f "$TMPOUT"' EXIT
    "$GEMINI_BIN" ${GARGS[@]+"${GARGS[@]}"} -p "$PREAMBLE

$PROMPT" </dev/null 2>&1 | tee "$TMPOUT"
    rc=${PIPESTATUS[0]}
    if [ "$rc" -ne 0 ] && grep -qiE "login required|Please set an Auth method|Error authenticating|IneligibleTierError|API key not valid" "$TMPOUT"; then
      echo "ask.sh: Gemini CLI is not signed in. Reroute this step." >&2
      exit 3
    fi
    exit "$rc"
    ;;
  local)
    # the local llama.cpp model (DeepSeek-V4-Pro-Qwen3.5-9B heretic): no tools, no files - text in,
    # text out. Free, offline, private, no quota. Starts the server on demand. Logs its own tokens.
    exec "$HOME/.agents/bin/llm-local" ask "$PROMPT"
    ;;
  or:*)
    # a bare OpenRouter model: no tools, no files - text in, text out. Logged with real USD cost.
    exec "$HOME/.agents/bin/or" ask -m "${TARGET#or:}" "$PROMPT"
    ;;
  *) echo "unknown agent: $TARGET (use codex, claude, claude-text, gemini, hermes, local, hermes@<model> or or:<model>)" >&2; exit 2 ;;
esac
