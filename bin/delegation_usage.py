"""Run Claude or Codex and persist usage without storing prompts or replies."""
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import nullcontext

STATE = Path.home() / ".agents" / "state"
AUTH_ERROR = re.compile(
    r"Failed to authenticate|OAuth session expired|Not logged in|"
    r"Invalid API key|Please run /login", re.I
)


def number(value):
    return value if type(value) is int and value >= 0 else None


def codex_result(stdout):
    reply, usage, model, errors = "", {}, None, []
    completed, failed = False, False
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            errors.append(line)
            continue
        if not isinstance(event, dict):
            continue
        model = event.get("model") or model
        if event.get("type") == "turn.completed":
            completed = True
            if isinstance(event.get("usage"), dict):
                usage = event["usage"]
        elif event.get("type") == "turn.failed":
            failed = True
            error = event.get("error") or {}
            errors.append(str(error.get("message") if isinstance(error, dict) else error))
        elif event.get("type") == "error":
            errors.append(str(event.get("message", "")))
        elif event.get("type") == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message":
                reply = item.get("text", "")
    return reply, usage, model, failed or not completed, "\n".join(errors)


def claude_result(stdout):
    try:
        result = json.loads(stdout)
    except ValueError:
        return "", {}, None, True, stdout
    if isinstance(result, list):
        result = next((e for e in reversed(result)
                       if isinstance(e, dict) and e.get("type") == "result"), None)
    if not isinstance(result, dict) or result.get("type") != "result":
        return "", {}, None, True, "Claude did not return a result event."
    reply = result.get("result") or ""
    failed = bool(result.get("is_error")) or result.get("subtype") != "success"
    models = ",".join(result.get("modelUsage") or {}) or None
    errors = [str(e) for e in result.get("errors") or []]
    if failed and reply:
        errors.append(str(reply))
    return reply if not failed else "", result.get("usage") or {}, models, failed, "\n".join(errors)


def token_counts(provider, usage):
    supplied = number(usage.get("input_tokens"))
    if provider == "claude":
        read = number(usage.get("cache_read_input_tokens"))
        write = number(usage.get("cache_creation_input_tokens"))
        input_total = None if supplied is None else supplied + (read or 0) + (write or 0)
        uncached = supplied
    else:
        read = number(usage.get("cached_input_tokens"))
        write = number(usage.get("cache_write_input_tokens"))
        input_total = supplied
        uncached = None if supplied is None or read is None else max(0, supplied - read - (write or 0))
    output = number(usage.get("output_tokens"))
    return {
        "input_tokens": input_total,
        "uncached_input_tokens": uncached,
        "cache_read_input_tokens": read,
        "cache_write_input_tokens": write,
        "output_tokens": output,
        "total_tokens": None if input_total is None or output is None else input_total + output,
    }


def append_record(record):
    def append(name, line, header=""):
        fd = os.open(STATE / name, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", newline="") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            prefix = header if os.fstat(f.fileno()).st_size == 0 else ""
            f.write(prefix + line)
            f.flush()

    STATE.mkdir(parents=True, exist_ok=True)
    append("delegation-usage.jsonl", json.dumps(record, ensure_ascii=False) + "\n")
    tokens = record["total_tokens"]
    append("delegation-cost.tsv",
           f"{record['when']}\t{record['target']}\t{tokens if tokens is not None else '?'}\t\n",
           "when\tagent\ttokens\tprompt\n")


def run(provider, target, mode, command):
    start = time.monotonic()
    stderr = ""
    with tempfile.TemporaryDirectory(prefix="ask-claude-text-") if mode == "text" else nullcontext(None) as cwd:
        try:
            proc = subprocess.run(
                command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, encoding="utf-8", errors="replace", check=False,
            )
            stderr = proc.stderr
            parse = claude_result if provider == "claude" else codex_result
            reply, usage, model, failed, diagnostics = parse(proc.stdout)
            code = proc.returncode if proc.returncode >= 0 else 128 - proc.returncode
            if code == 0 and failed:
                code = 1
            if provider == "claude" and code and AUTH_ERROR.search(stderr + "\n" + diagnostics):
                code = 3
        except OSError as error:
            reply, usage, model, diagnostics, code = "", {}, None, str(error), 127
    if reply:
        print(reply)
    for message in (stderr.strip(), diagnostics.strip()):
        if message:
            print(message, file=sys.stderr)
    if code == 3 and provider == "claude":
        print("ask.sh: Claude authentication failed. Run claude auth login.", file=sys.stderr)

    record = {
        "when": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "run_id": uuid.uuid4().hex,
        "target": target,
        "mode": mode,
        "model": model,
        "orchestra_run": os.getenv("ASK_ORCHESTRA_RUN"),
        "orchestra_stage": os.getenv("ASK_ORCHESTRA_STAGE"),
        "exit_code": code,
        "duration_ms": round((time.monotonic() - start) * 1000),
        **token_counts(provider, usage),
    }
    try:
        append_record(record)
    except OSError as error:
        print(f"ask.sh: could not save usage: {error}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(run(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]))
