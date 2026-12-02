"""Prepare bounded context for Orchestra stages."""
import subprocess
from pathlib import Path


def family(engine):
    """codex@x -> codex, or:a/b -> or, claude -> claude"""
    return engine.split("@")[0].split(":")[0]


def sh(args, cwd, **kw):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, **kw)


def report_excerpt(text, limit):
    if len(text) <= limit:
        return text
    marker = "\n[… excerpt …]\n"
    if limit <= len(marker):
        return text[:limit]
    prefix = (limit - len(marker)) // 2
    return text[:prefix] + marker + text[-(limit - len(marker) - prefix):]


def build_prompt(role, task, repo, inputs, engine, extra=""):
    head = (f"# ORCHESTRA STAGE: {role['name'].upper()}\n\n{role['body']}\n\n"
            f"## Task (from Anton)\n{task}\n\n## Repository\n{repo}\n")
    if extra:
        head += f"\n## Note from the conductor\n{extra}\n"
    if role["name"] == "scribe":
        head += ("\nUse the earlier reports as evidence for changes, tests, and repository state. "
                 "If evidence is missing, say it was not reported.\n")
        if inputs:
            limit = min(1200, 6000 // len(inputs))
            excerpts = []
            for source in map(Path, inputs):
                body = source.read_text(encoding="utf-8", errors="replace")
                excerpts.append(f"### {source.name}\n{report_excerpt(body, limit)}")
            head += "\n## Earlier stage excerpts\n" + "\n\n".join(excerpts) + "\n"
        else:
            head += "\nNo earlier stage reports were provided.\n"
    elif family(engine) in ("or", "local"):   # bare model, no file access: inline what came before
        small = family(engine) == "local"   # 16K-token window: keep the inlined context tight
        parts, budget = [], (10000 if small else 24000)
        for p in reversed(inputs):
            txt = report_excerpt(Path(p).read_text(encoding="utf-8", errors="ignore"),
                                 4000 if small else 8000)
            if budget - len(txt) < 0:
                break
            budget -= len(txt)
            parts.insert(0, f"### {Path(p).name}\n{txt}")
        if parts:
            head += "\n## Earlier stages\n" + "\n\n".join(parts) + "\n"
        diff = repo_diff(repo, 12000 if small else 20000)
        if diff:
            head += ("\n## Current changes in the repo (you cannot open files - this IS the code to judge)\n"
                     "You have NO shell: never claim you ran a command or show invented output. Where a step "
                     "says run something, write the command for a human to run instead.\n"
                     f"```diff\n{diff}\n```\n")
    elif inputs:
        head += "\n## Earlier stages - read these files first\n" + "\n".join(f"- {p}" for p in inputs) + "\n"
    head += ("\n## Output\nYour FINAL message is saved verbatim as this stage's report and handed to the next "
             "stage. Make it the report itself, in the shape described above - no preamble.\n")
    return head


def repo_diff(repo, limit=20000):
    paths = ("--", ".", ":(exclude,top).orchestra")
    d = sh(["git", "diff", "HEAD", *paths], repo).stdout
    untracked = sh(["git", "ls-files", "-z", "--others", "--exclude-standard", *paths], repo)
    for name in untracked.stdout.rstrip("\0").split("\0"):
        if len(d) >= limit:
            break
        path = Path(repo) / name
        if not path.is_file() or path.is_symlink():
            continue
        try:
            with path.open(encoding="utf-8") as source:
                body = source.read(4000)
        except (OSError, UnicodeError):
            continue
        d += f"\n--- /dev/null\n+++ b/{name} (new file)\n" + "".join("+" + line + "\n" for line in body.splitlines())
    return d[:limit]
