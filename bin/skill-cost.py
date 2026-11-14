#!/usr/bin/env python3
"""What the skill system costs in tokens.

Two very different costs:
  ALWAYS-ON  every description is injected into every session's system prompt.
             169 skills x one line each is paid before the user types anything.
  ON-DEMAND  a SKILL.md body is read only when that skill is actually used.

Optimising the first matters far more than the second.
Token estimate: ~3.7 chars/token for English prose with markdown punctuation.
"""
import pathlib, re, sys

CHARS_PER_TOKEN = 3.7
REG = pathlib.Path.home()/".agents/state/.registry.tsv"


def parse(path):
    f = pathlib.Path(path)/"SKILL.md"
    try:
        t = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.match(r"^---\n(.*?)\n---\n?", t, re.S)
    fm, body = (m.group(1), t[m.end():]) if m else ("", t)
    d = re.search(r"^description:\s*(.+(?:\n\s+.+)*)$", fm, re.M)
    desc = " ".join(d.group(1).split()).strip("\"'") if d else ""
    refs = len(list(pathlib.Path(path).glob("*.md"))) - 1
    return dict(desc=desc, body=body, nrefs=max(refs, 0))


def tok(s):
    return round(len(s) / CHARS_PER_TOKEN)


def main():
    rows = []
    for line in REG.read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if len(p) != 3:
            continue
        name, origin, path = p
        d = parse(path)
        if d:
            rows.append((name, origin, d))

    desc_chars = sum(len(d["desc"]) + len(n) + 6 for n, _, d in rows)
    body_chars = sum(len(d["body"]) for _, _, d in rows)
    print(f"skills: {len(rows)}")
    print(f"ALWAYS-ON  (every session): {desc_chars:>7} chars  ~{tok(' ' * desc_chars):>5} tokens")
    print(f"ON-DEMAND  (all bodies):    {body_chars:>7} chars  ~{tok(' ' * body_chars):>5} tokens")
    print(f"  mean body {body_chars // max(len(rows),1)} chars,"
          f" mean description {desc_chars // max(len(rows),1)} chars\n")

    over = [(len(d["desc"]), n, o) for n, o, d in rows if len(d["desc"]) > 200]
    print(f"-- descriptions over 200 chars (always-on waste): {len(over)}")
    for c, n, o in sorted(over, reverse=True)[:15]:
        print(f"   {c:>4}  {n} [{o}]")

    thin = [(len(d["desc"]), n, o) for n, o, d in rows if len(d["desc"]) < 60]
    print(f"\n-- descriptions under 60 chars (routing risk): {len(thin)}")
    for c, n, o in sorted(thin)[:15]:
        print(f"   {c:>4}  {n} [{o}]")

    big = [(len(d["body"]), d["nrefs"], n, o) for n, o, d in rows if len(d["body"]) > 12000]
    print(f"\n-- bodies over 12k chars (on-demand waste): {len(big)}")
    for c, r, n, o in sorted(big, reverse=True)[:15]:
        print(f"   {c:>6} chars ~{tok(' '*c):>5} tok, {r} ref files  {n} [{o}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
