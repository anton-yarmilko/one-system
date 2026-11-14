#!/usr/bin/env python3
"""Inventory every skill on disk: name, source bucket, path, description."""
import os, re, sys, pathlib

HOME = pathlib.Path.home()
SOURCES = [
    ("registry-agents", HOME/".agents/skills"),
    ("registry-hermes", HOME/".hermes/skills"),
    ("hermes-optional", HOME/".hermes/hermes-agent/optional-skills"),
    ("agent-native",    HOME/"agent-native/.agents/skills"),
    ("agent-native2",   HOME/"agent-native/skills"),
    ("opencti",         HOME/"opencti/.github/skills"),
]

def desc(p):
    try:
        t = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.match(r"^---\n(.*?)\n---", t, re.S)
    if not m:
        return ""
    d = re.search(r"^description:\s*(.+(?:\n\s+.+)*)$", m.group(1), re.M)
    return " ".join(d.group(1).split()).strip("\"'") if d else ""

rows, seen = [], set()
for bucket, root in SOURCES:
    if not root.exists():
        continue
    for f in sorted(root.rglob("SKILL.md")):
        if "node_modules" in f.parts or "/shared/" in str(f):
            continue
        # skip the symlinked mirror inside hermes
        if "shared" in f.parts:
            continue
        d = f.parent
        key = (bucket, str(d.resolve()))
        if key in seen:
            continue
        seen.add(key)
        rows.append((d.name, bucket, str(d), desc(f)))

out = HOME/".agents/state/INVENTORY.tsv"
with out.open("w", encoding="utf-8") as fh:
    for n, b, p, d in rows:
        fh.write(f"{n}\t{b}\t{p}\t{d[:200]}\n")
print(f"{len(rows)} skills -> {out}")
from collections import Counter
for b, c in Counter(r[1] for r in rows).most_common():
    print(f"  {b:16} {c}")
