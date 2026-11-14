#!/usr/bin/env bash
# agents-sync.sh - one skill registry for Codex, Claude Code and Hermes.
# Canonical source: ~/.agents/skills (+ native Hermes skills).
# Targets get symlinks; nothing is copied, nothing outside managed links is removed.
set -uo pipefail

ROOT="$HOME/.agents"
A="$ROOT/skills"
HROOT="$HOME/.hermes/skills"
HSHARED="$HROOT/shared"
OPT="$HOME/.hermes/hermes-agent/optional-skills"
CODEX="$HOME/.codex/skills"
CLAUDE="$HOME/.claude/skills"
STATE="$ROOT/state"
MODE="${1:-sync}"

mkdir -p "$STATE" "$CODEX" "$CLAUDE" "$HSHARED"

# single-writer lock: the launchd watcher and a manual run must never overlap,
# or they clobber the shared registry and the links flap.
LOCK="$STATE/.sync.lock"
for _ in $(seq 1 60); do
  if mkdir "$LOCK" 2>/dev/null; then break; fi
  # stale lock (older than 5 min) gets reclaimed
  if [ -d "$LOCK" ] && [ -z "$(find "$LOCK" -maxdepth 0 -mmin -5 2>/dev/null)" ]; then
    rmdir "$LOCK" 2>/dev/null
  fi
  sleep 1
done
trap 'rmdir "$LOCK" 2>/dev/null' EXIT INT TERM

LOG="$STATE/last-sync.log"
: >"$LOG"
log() { printf '%s\n' "$*" >>"$LOG"; }

REG="$STATE/.registry.tsv"
: >"$REG"

# ---------- 1. build registry ----------
# Priority: ~/.agents  >  native Hermes  >  promoted Hermes optional-skills.
# ~/.agents/exclude.txt        - names never fanned out (redundant with a better skill)
# ~/.agents/promote.txt        - optional-skills promoted into the shared registry
/usr/bin/python3 - "$A" "$HROOT" "$HSHARED" "$ROOT" "$REG" <<'PY' >>"$LOG" 2>&1
import sys, pathlib
A, HROOT, HSHARED, ROOT, REG = map(pathlib.Path, sys.argv[1:6])
OPT = pathlib.Path.home()/".hermes/hermes-agent/optional-skills"

def listfile(p):
    if not p.exists(): return set()
    out = set()
    for line in p.read_text().splitlines():
        name = line.split("#", 1)[0].strip()   # allow trailing "# why" comments
        if name: out.add(name)
    return out
exclude = listfile(ROOT/"exclude.txt")
promote = listfile(ROOT/"promote.txt")

reg, seen = [], set()
def add(name, origin, path):
    if name in seen or name in exclude: return
    seen.add(name); reg.append((name, origin, str(path)))

for d in sorted(A.glob("*/")):
    if (d/"SKILL.md").exists(): add(d.name, "agents", d)
for f in sorted(HROOT.rglob("SKILL.md")):
    if HSHARED in f.parents or "node_modules" in f.parts: continue
    add(f.parent.name, "hermes", f.parent)
for f in sorted(OPT.rglob("SKILL.md")):
    if f.parent.name in promote: add(f.parent.name, "promoted", f.parent)

missing = promote - seen
REG.write_text("".join(f"{n}\t{o}\t{p}\n" for n, o, p in sorted(reg)))
print(f"registry: {len(reg)} skills "
      f"(excluded {len(exclude & (exclude))}, promoted {sum(1 for r in reg if r[1]=='promoted')})")
if missing: print("promote.txt names not found: " + ", ".join(sorted(missing)))
PY
TOTAL=$(wc -l <"$REG" | tr -d ' ')

# ---------- 2. link helpers ----------
link_one() { # target_dir name src
  local t="$1/$2" src="$3"
  if [ -L "$t" ]; then
    [ "$(readlink "$t")" = "$src" ] && return 0
    rm -f "$t"
  elif [ -e "$t" ]; then
    log "skip (real dir, not managed): $t"
    return 0
  fi
  ln -s "$src" "$t" && log "link: $t -> $src"
}

prune() { # target_dir  [origin-filter]
  local t="$1" filter="${2:-}"
  for l in "$t"/*; do
    [ -L "$l" ] || continue
    local n tgt
    n="$(basename "$l")"; tgt="$(readlink "$l")"
    case "$tgt" in "$A"/*|"$HROOT"/*|"$OPT"/*) ;; *) continue ;; esac
    if [ ! -e "$l" ]; then rm -f "$l"; log "prune broken: $l"; continue; fi
    local row; row="$(grep -m1 "^$n	" "$REG")"
    if [ -z "$row" ]; then rm -f "$l"; log "prune gone: $l"; continue; fi
    if [ -n "$filter" ]; then
      case " $filter " in
        *" $(printf '%s' "$row" | cut -f2) "*) ;;
        *) rm -f "$l"; log "prune wrong-origin: $l" ;;
      esac
    fi
  done
}

# ---------- 3. fan out ----------
while IFS=$'\t' read -r n origin path; do
  [ -n "$n" ] || continue
  link_one "$CODEX"  "$n" "$path"
  link_one "$CLAUDE" "$n" "$path"
  # Hermes already owns its native skills; it needs the ~/.agents ones and the promoted ones.
  case "$origin" in agents|promoted) link_one "$HSHARED" "$n" "$path" ;; esac
done <"$REG"

prune "$CODEX"
prune "$CLAUDE"
prune "$HSHARED" "agents promoted"

# ---------- 4. change report ----------
MAN="$STATE/manifest.tsv"
NEW="$STATE/.manifest.new"
: >"$NEW"
while IFS=$'\t' read -r n origin path; do
  h="$(shasum -a 1 "$path/SKILL.md" 2>/dev/null | cut -c1-12)"
  printf '%s\t%s\t%s\n' "$n" "$origin" "$h" >>"$NEW"
done <"$REG"

CH="$STATE/changes.md"
{
  echo "# skill changes since last sync"
  echo "generated: $(date '+%Y-%m-%d %H:%M')  total: $TOTAL"
  echo
} >"$CH"
if [ -f "$MAN" ]; then
  /usr/bin/python3 - "$MAN" "$NEW" >>"$CH" <<'PY'
import sys
def load(p):
    d = {}
    for line in open(p, encoding="utf-8"):
        parts = line.rstrip("\n").split("\t")
        if len(parts) == 3: d[parts[0]] = (parts[1], parts[2])
    return d
old, new = load(sys.argv[1]), load(sys.argv[2])
for n in sorted(set(new) - set(old)):   print(f"- NEW: {n} ({new[n][0]})")
for n in sorted(set(old) - set(new)):   print(f"- REMOVED: {n} ({old[n][0]})")
for n in sorted(set(old) & set(new)):
    if old[n][1] != new[n][1]: print(f"- CHANGED: {n} ({new[n][0]})")
PY
else
  echo "- first run: baseline recorded, no diff" >>"$CH"
fi
grep -q '^- ' "$CH" || echo "- no changes" >>"$CH"
mv "$NEW" "$MAN"

# rolling queue the periodic reviewer drains
PEND="$STATE/pending-review.md"
grep '^- ' "$CH" | grep -v -e 'no changes' -e 'first run' >>"$PEND" 2>/dev/null
if [ -s "$PEND" ]; then sort -u -o "$PEND" "$PEND"; fi

# ---------- 4b. routing catalog ----------
CAT="$STATE/SKILLS.md"
/usr/bin/python3 - "$REG" "$CAT" <<'PY' >>"$LOG" 2>&1
import sys, re, os
reg, out = sys.argv[1], sys.argv[2]
# richer descriptions for skills whose upstream one-liner is too thin to route on
ov = {}
ovp = os.path.expanduser("~/.agents/overrides.tsv")
if os.path.exists(ovp):
    for line in open(ovp, encoding="utf-8"):
        if line.startswith("#") or "\t" not in line: continue
        k, v = line.rstrip("\n").split("\t", 1)
        if k.strip() and v.strip(): ov[k.strip()] = v.strip()
rows = []
for line in open(reg, encoding="utf-8"):
    parts = line.rstrip("\n").split("\t")
    if len(parts) != 3: continue
    n, origin, p = parts
    f = os.path.join(p, "SKILL.md")
    d = ""
    try:
        t = open(f, encoding="utf-8", errors="replace").read()
        m = re.match(r"^---\n(.*?)\n---", t, re.S)
        if m:
            dm = re.search(r"^description:\s*(.+(?:\n\s+.+)*)$", m.group(1), re.M)
            if dm: d = " ".join(dm.group(1).split()).strip('"\'')
    except OSError: pass
    rows.append((n, origin, ov.get(n, d)[:260]))
with open(out, "w", encoding="utf-8") as fh:
    fh.write("# Skill catalog (%d) - generated, grep this instead of scanning dirs\n\n" % len(rows))
    for n, o, d in rows:
        fh.write("- **%s** [%s] - %s\n" % (n, o, d))
print("catalog: %d skills -> %s" % (len(rows), out))
PY

# ---------- 4c. efficiency lint ----------
# Descriptions are injected into every session of every agent. Too long wastes
# that budget forever; too short breaks routing. Only ~/.agents skills are
# actionable — upstream trees would be overwritten on update.
/usr/bin/python3 - "$REG" "$STATE" <<'PY' >>"$LOG" 2>&1
import sys, re, pathlib
REG, STATE = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
MAXC, MINC = 220, 60
# a thin upstream description that has a catalog override is already handled
ovp = pathlib.Path.home()/".agents/overrides.tsv"
OV = set()
if ovp.exists():
    for l in ovp.read_text(encoding="utf-8").splitlines():
        if not l.startswith("#") and "\t" in l:
            OV.add(l.split("\t", 1)[0].strip())
bloated, thin, total = [], [], 0
for line in REG.read_text(encoding="utf-8").splitlines():
    p = line.split("\t")
    if len(p) != 3:
        continue
    name, origin, path = p
    try:
        t = (pathlib.Path(path)/"SKILL.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        continue
    m = re.match(r"^---\n(.*?)\n---", t, re.S)
    if not m:
        continue
    d = re.search(r"^description:\s*(.+(?:\n\s+.+)*)$", m.group(1), re.M)
    if not d:
        continue
    c = len(" ".join(d.group(1).split()).strip("\"'"))
    total += c + len(name) + 6
    if c > MAXC: bloated.append((c, name, origin))
    elif c < MINC and name not in OV: thin.append((c, name, origin))
lines = [f"# description lint (always-on cost ~{round(total/3.7)} tokens per session)", ""]
for c, n, o in sorted(bloated, reverse=True):
    lines.append(f"- BLOATED {c} chars: {n} ({o}) - trim toward {MAXC}")
for c, n, o in sorted(thin):
    lines.append(f"- THIN {c} chars: {n} ({o}) - add a 'use when' trigger")
(STATE/"lint.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
# only what this machine can actually fix goes to the reviewer's queue
act = [l for l in lines if l.startswith("- ") and "(agents)" in l]
if act:
    with (STATE/"pending-review.md").open("a", encoding="utf-8") as fh:
        fh.write("\n".join(act) + "\n")
print(f"lint: {len(bloated)} bloated, {len(thin)} thin, {len(act)} actionable")
PY

# ---------- 5. propagate shared contract ----------
CORE="$ROOT/AGENTS.md"
if [ -f "$CORE" ]; then
  for tgt in "$HOME/.codex/AGENTS.md" "$HOME/.claude/CLAUDE.md" "$HOME/.hermes/SOUL.md"; do
    /usr/bin/python3 - "$CORE" "$tgt" <<'PY' >>"$LOG" 2>&1
import sys, os, io
core_p, tgt_p = sys.argv[1], sys.argv[2]
BEG = "<!-- AGENTS-CORE:BEGIN (managed by ~/.agents/bin/agents-sync.sh) -->"
END = "<!-- AGENTS-CORE:END -->"
core = open(core_p, encoding="utf-8").read().strip()
block = f"{BEG}\n{core}\n{END}"
old = open(tgt_p, encoding="utf-8").read() if os.path.exists(tgt_p) else ""
if BEG in old and END in old:
    head, rest = old.split(BEG, 1)
    _, tail = rest.split(END, 1)
    new = head + block + tail
else:
    new = (block + "\n\n" + old.lstrip()) if old.strip() else block + "\n"
if new != old:
    os.makedirs(os.path.dirname(tgt_p), exist_ok=True)
    open(tgt_p, "w", encoding="utf-8").write(new)
    print(f"contract: updated {tgt_p}")
PY
  done
fi

# ---------- 5b. attach skills to known projects ----------
# Re-matches the registry against every repo in ~/.agents/projects.txt, so a new
# skill reaches the projects it can help without anyone asking for it.
if [ -f "$ROOT/projects.txt" ] && [ -f "$ROOT/bin/project-match.py" ]; then
  /usr/bin/python3 "$ROOT/bin/project-match.py" >>"$LOG" 2>&1
fi

# Refreshes the orchestra's performer list from OpenRouter's live catalog (free call, no tokens),
# so new free and cheap models reach the conductor without anyone wiring them in.
[ -x "$ROOT/bin/or" ] && "$ROOT/bin/or" candidates >>"$LOG" 2>&1

# Regenerates the orchestra line-up as native subagents for Claude Code (~/.claude/agents) and
# Codex (~/.codex/agents) from ~/.agents/orchestra/roles, so every project gets the same roles.
[ -x "$ROOT/bin/orchestra" ] && "$ROOT/bin/orchestra" gen >>"$LOG" 2>&1

# ---------- 6. output ----------
case "$MODE" in
  review)
    # token-minimal: print queued changes since the last review, then drain
    if [ -s "$STATE/pending-review.md" ]; then
      echo "REVIEW: $(wc -l <"$STATE/pending-review.md" | tr -d ' ') skill change(s)"
      cat "$STATE/pending-review.md"
      : >"$STATE/pending-review.md"
    else
      echo "REVIEW: none ($TOTAL skills in sync)"
    fi
    ;;
  status)
    printf 'skills=%s codex=%s claude=%s hermes-shared=%s\n' "$TOTAL" \
      "$(ls -1 "$CODEX" | wc -l | tr -d ' ')" \
      "$(ls -1 "$CLAUDE" | wc -l | tr -d ' ')" \
      "$(ls -1 "$HSHARED" | wc -l | tr -d ' ')"
    ;;
  *)
    printf 'synced %s skills -> codex, claude, hermes\n' "$TOTAL"
    grep -c '^- ' "$CH" | xargs -I{} printf 'changes: {} (see %s)\n' "$CH"
    ;;
esac
exit 0
