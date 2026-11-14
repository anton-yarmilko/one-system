#!/usr/bin/env python3
"""Find exact name collisions and near-duplicate skills across all sources."""
import pathlib, re, itertools
from collections import defaultdict

INV = pathlib.Path.home()/".agents/state/INVENTORY.tsv"
rows = []
for line in INV.read_text(encoding="utf-8").splitlines():
    p = line.split("\t")
    if len(p) == 4:
        rows.append(dict(name=p[0], bucket=p[1], path=p[2], desc=p[3]))

STOP = set("""a an the and or to of for in on with use used using when your you this that
it its is are be as by from at into via if then than do does can will not no any all
skill skills task tasks user users agent agents claude codex hermes run runs make made
new one two more most other others each every some such over under out up down""".split())

def toks(s):
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 2 and w not in STOP}

print("=== EXACT NAME COLLISIONS ACROSS BUCKETS ===")
byname = defaultdict(list)
for r in rows:
    byname[r["name"]].append(r["bucket"])
n_coll = 0
for name, buckets in sorted(byname.items()):
    if len(set(buckets)) > 1:
        n_coll += 1
        print(f"{name:36} {', '.join(sorted(set(buckets)))}")
print(f"-- {n_coll} colliding names\n")

print("=== NEAR-DUPLICATES (different names, same job) ===")
for r in rows:
    r["t"] = toks(r["name"].replace("-", " ") + " " + r["desc"])
pairs = []
for a, b in itertools.combinations(rows, 2):
    if a["name"] == b["name"]:
        continue
    if not a["t"] or not b["t"]:
        continue
    j = len(a["t"] & b["t"]) / len(a["t"] | b["t"])
    na, nb = toks(a["name"].replace("-", " ")), toks(b["name"].replace("-", " "))
    nshare = bool(na & nb)
    if j >= 0.34 or (nshare and j >= 0.26):
        pairs.append((round(j, 2), a, b))
for j, a, b in sorted(pairs, reverse=True, key=lambda x: x[0])[:60]:
    print(f"{j}  {a['name']} [{a['bucket']}]  <->  {b['name']} [{b['bucket']}]")
print(f"-- {len(pairs)} candidate pairs")
