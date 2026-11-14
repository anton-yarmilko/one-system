#!/usr/bin/env python3
"""Match registry skills to each known project and write the result where the
agents will actually see it: a stable pointer in AGENTS.md/CLAUDE.md plus a
regenerated .agents/PROJECT-SKILLS.md (kept out of git via .git/info/exclude).

Runs from agents-sync.sh, so a new skill reaches every relevant project by itself.
"""
import json, pathlib, re, sys, subprocess

HOME = pathlib.Path.home()
ROOT = HOME/".agents"
REG = ROOT/"state/.registry.tsv"
PROJECTS = ROOT/"projects.txt"
TOP_N = 14
MIN_SCORE = 2

BEGIN = "<!-- PROJECT-SKILLS:BEGIN (managed by ~/.agents/bin/project-match.py) -->"
END = "<!-- PROJECT-SKILLS:END -->"
POINTER = (f"{BEGIN}\n"
           "**Skills for this project:** read `.agents/PROJECT-SKILLS.md` — it lists the skills\n"
           "from the shared registry that match this codebase, refreshed automatically whenever\n"
           "the registry changes. Use one of them before improvising.\n"
           f"{END}")

STOP = set("""the and for with that this from into your you are was not but all any can will
have has had its it's one two use used using when what which who how why then than out get
make made new more most some such over under about after before here there also just only
very much many other others each every own same both few own via per off top end via like
project repo code file files data set setting settings run runs running build builds""".split())


def words(text):
    return [w for w in re.findall(r"[A-Za-z][A-Za-z0-9+#._-]{2,}", text.lower())
            if w not in STOP]


def load_overrides():
    """Richer descriptions for thin upstream skills — better matching, no fork."""
    p = ROOT/"overrides.tsv"
    ov = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.startswith("#") or "\t" not in line:
                continue
            k, v = line.split("\t", 1)
            if k.strip() and v.strip():
                ov[k.strip()] = v.strip()
    return ov


def load_skills():
    out = []
    ov = load_overrides()
    if not REG.exists():
        return out
    for line in REG.read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if len(p) != 3:
            continue
        name, origin, path = p
        f = pathlib.Path(path)/"SKILL.md"
        desc = ""
        try:
            t = f.read_text(encoding="utf-8", errors="replace")
            m = re.match(r"^---\n(.*?)\n---", t, re.S)
            if m:
                d = re.search(r"^description:\s*(.+(?:\n\s+.+)*)$", m.group(1), re.M)
                if d:
                    desc = " ".join(d.group(1).split()).strip("\"'")
        except OSError:
            pass
        desc = ov.get(name, desc)
        toks = set(words(name.replace("-", " ") + " " + desc))
        out.append(dict(name=name, origin=origin, desc=desc, toks=toks))
    return out


MANIFESTS = ["package.json", "pyproject.toml", "requirements.txt", "Cargo.toml",
             "go.mod", "Gemfile", "composer.json", "pom.xml", "build.gradle",
             "docker-compose.yml", "Dockerfile", "Makefile"]
EXT_LANG = {".py": "python", ".ts": "typescript", ".tsx": "typescript react",
            ".js": "javascript", ".jsx": "javascript react", ".rs": "rust",
            ".go": "golang", ".swift": "swift ios", ".kt": "kotlin android",
            ".java": "java", ".rb": "ruby", ".php": "php", ".sh": "bash shell",
            ".sql": "sql database", ".tf": "terraform", ".yml": "yaml", ".md": "markdown"}


def fingerprint(repo):
    """Cheap, mechanical: what is this project made of?"""
    bag = []
    bag += words(repo.name) * 3
    for fn in ("README.md", "readme.md", "README.rst"):
        f = repo/fn
        if f.exists():
            bag += words(f.read_text(encoding="utf-8", errors="replace")[:6000]) * 2
            break
    for mf in MANIFESTS:
        f = repo/mf
        if not f.exists():
            continue
        bag += words(mf) * 2
        try:
            if mf == "package.json":
                j = json.loads(f.read_text(encoding="utf-8", errors="replace"))
                for k in ("dependencies", "devDependencies"):
                    bag += words(" ".join(j.get(k, {}).keys())) * 2
            else:
                bag += words(f.read_text(encoding="utf-8", errors="replace")[:4000])
        except Exception:
            pass
    exts = {}
    try:
        files = subprocess.run(["git", "-C", str(repo), "ls-files"],
                               capture_output=True, text=True, timeout=25).stdout.splitlines()
    except Exception:
        files = []
    for p in files:
        e = pathlib.Path(p).suffix.lower()
        if e in EXT_LANG:
            exts[e] = exts.get(e, 0) + 1
    for e, _ in sorted(exts.items(), key=lambda kv: -kv[1])[:6]:
        bag += words(EXT_LANG[e]) * 3
    for d in (".github/workflows", "k8s", "helm", "terraform", "migrations", "tests", "e2e"):
        if (repo/d).exists():
            bag += words(d.replace("/", " ").replace(".", " ")) * 2
    counts = {}
    for w in bag:
        counts[w] = counts.get(w, 0) + 1
    return counts


# Skills that help on any codebase — always offered, never crowded out by scoring.
UNIVERSAL = ["delegate-to-agent", "local-llm", "automatic-skill-routing", "review", "diagnose", "tdd", "first-users-qa"]


def idf_table(skills):
    """A word shared by half the catalog says nothing about a project.
    Weight each token by how rare it is across skills."""
    import math
    df = {}
    for s in skills:
        for w in s["toks"]:
            df[w] = df.get(w, 0) + 1
    n = max(len(skills), 1)
    return {w: math.log(1 + n / c) for w, c in df.items()}


def match(fp, skills, idf):
    scored = []
    for s in skills:
        # sorted(): set iteration order varies per process (hash randomisation),
        # which would rewrite every file on every run.
        hits = [(w, fp[w], idf.get(w, 1.0)) for w in sorted(s["toks"]) if w in fp]
        # a single shared word is a coincidence, not a match
        strong = [h for h in hits if h[2] >= 1.2]
        if len(strong) < 2:
            continue
        score = sum(min(c, 6) * wt for _, c, wt in strong)
        why = [w for w, _, _ in sorted(strong, key=lambda x: (-(x[1] * x[2]), x[0]))][:4]
        scored.append((round(score, 1), why, s))
    scored.sort(key=lambda x: (-x[0], x[2]["name"]))
    return [(sc, why, s) for sc, why, s in scored if sc >= MIN_SCORE][:TOP_N]


def render(repo, rows, skills):
    by = {s["name"]: s for s in skills}
    out = [f"# Skills for {repo.name}",
           "",
           "Generated by `~/.agents/bin/project-match.py` from the shared registry.",
           "Do not edit by hand — it is rewritten whenever the registry changes.",
           "",
           "## Matched to this codebase", ""]
    if rows:
        for sc, why, s in rows:
            out.append(f"- **{s['name']}** — {s['desc'][:150]}")
            out.append(f"  <sub>matched on: {', '.join(why)}</sub>")
    else:
        out.append("- nothing scored above the threshold yet")
    pins = repo/".agents"/"PINNED.txt"
    if pins.exists():
        names = [l.split("#",1)[0].strip() for l in pins.read_text(encoding="utf-8").splitlines()]
        names = [n for n in names if n and n in by]
        if names:
            out += ["", "## Pinned for this project", ""]
            for n in names:
                out.append(f"- **{n}** — {by[n]['desc'][:150]}")
    out += ["", "## Always applicable", ""]
    for n in UNIVERSAL:
        if n in by:
            out.append(f"- **{n}** — {by[n]['desc'][:150]}")
    out += ["", "Full catalog: `~/.agents/state/SKILLS.md`", ""]
    return "\n".join(out)


def ensure_pointer(repo):
    """One stable line in the files the agents already read. Written once."""
    for fn in ("AGENTS.md", "CLAUDE.md"):
        f = repo/fn
        old = f.read_text(encoding="utf-8") if f.exists() else ""
        if BEGIN in old and END in old:
            head, rest = old.split(BEGIN, 1)
            _, tail = rest.split(END, 1)
            new = head + POINTER + tail
        else:
            new = POINTER + "\n\n" + old.lstrip() if old.strip() else POINTER + "\n"
        if new != old:
            f.write_text(new, encoding="utf-8")
            print(f"    pointer -> {fn}")


def untracked(repo, rel):
    """True when git does not track this path — i.e. we created it."""
    r = subprocess.run(["git", "-C", str(repo), "ls-files", "--error-unmatch", rel],
                       capture_output=True, text=True)
    return r.returncode != 0


def git_local_ignore(repo, rels):
    """Keep generated files out of git without touching a tracked .gitignore.
    Listing an already-tracked path here is a no-op, so this is safe everywhere."""
    ex = repo/".git/info/exclude"
    if not ex.parent.exists():
        return
    cur = ex.read_text(encoding="utf-8") if ex.exists() else ""
    add = [r for r in rels if r not in cur]
    if add:
        ex.write_text(cur.rstrip("\n") + "\n" + "\n".join(add) + "\n", encoding="utf-8")


def main():
    if not PROJECTS.exists():
        print("no projects.txt — nothing to do")
        return 0
    skills = load_skills()
    if not skills:
        print("empty registry — skipped")
        return 0
    idf = idf_table(skills)
    changed = 0
    for line in PROJECTS.read_text(encoding="utf-8").splitlines():
        p = line.split("#", 1)[0].strip()
        if not p:
            continue
        repo = pathlib.Path(p.replace("~", str(HOME))).expanduser()
        if not repo.is_dir():
            print(f"  missing: {repo}")
            continue
        rows = match(fingerprint(repo), skills, idf)
        body = render(repo, rows, skills)
        outdir = repo/".agents"
        outdir.mkdir(exist_ok=True)
        out = outdir/"PROJECT-SKILLS.md"
        if not out.exists() or out.read_text(encoding="utf-8") != body:
            out.write_text(body, encoding="utf-8")
            changed += 1
            print(f"  {repo.name}: {len(rows)} matched -> {out}")
        ensure_pointer(repo)
        ignore = [".agents/PROJECT-SKILLS.md", ".agents/skills"]
        # A pointer file this tool created itself stays untracked, so an upstream
        # clone keeps a clean `git status` and pulls without conflicts.
        for fn in ("AGENTS.md", "CLAUDE.md"):
            if (repo/fn).exists() and untracked(repo, fn):
                ignore.append(fn)
        git_local_ignore(repo, ignore)
    print(f"project-match: {changed} project(s) updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
