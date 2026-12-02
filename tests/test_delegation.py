"""CLI regressions for usage, result output, and Orchestra's fallback."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / "bin"


def orchestra_functions():
    with patch.object(sys, "path", [str(BIN), *sys.path]):
        return runpy.run_path(str(BIN / "orchestra"))

FAKE = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli 999.0.0")
    sys.exit(0)
if args == ["auth", "status"]:
    print('{"loggedIn":true}')
    sys.exit(0)
if Path(sys.argv[0]).name == "codex":
    assert "--json" in args
    if "-o" in args:
        Path(args[args.index("-o") + 1]).write_text("Stale Codex reply from a failed attempt. " * 2)
    if os.getenv("TEST_FAIL_CODEX"):
        print(json.dumps({"type": "turn.failed", "error": {"message": "engine failed"}}))
        sys.exit(7)
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Codex verified"}}))
    done = {"type": "turn.completed"}
    if not os.getenv("TEST_CODEX_NO_USAGE"):
        done["usage"] = {"input_tokens": 80, "cached_input_tokens": 30, "output_tokens": 10}
    print(json.dumps(done))
    sys.exit(0)
assert args[args.index("--output-format") + 1] == "json"
if os.getenv("TEST_CLAUDE_AUTH_FAIL"):
    print("OAuth session expired", file=sys.stderr)
    sys.exit(1)
if os.getenv("TEST_CLAUDE_EXPECT_TEXT"):
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--max-turns") + 1] == "1"
    assert "--strict-mcp-config" in args and "--no-session-persistence" in args
    assert "--disable-slash-commands" in args and Path.cwd().name.startswith("ask-claude-text-")
    assert "fixture prompt" in args[-1] and "shared contract" not in args[-1]
else:
    assert "--tools" not in args and "shared contract" in args[-1]
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": "Claude verified the complete report and accepted all fixture criteria.",
                  "usage": {"input_tokens": 5, "cache_creation_input_tokens": 20,
                            "cache_read_input_tokens": 50, "output_tokens": 12},
                  "modelUsage": {"fixture-sonnet": {}}}))
"""


class DelegationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        fake_bin = self.home / "bin"
        fake_bin.mkdir()
        for name in ("claude", "codex"):
            path = fake_bin / name
            path.write_text(FAKE)
            path.chmod(0o700)
        self.env = {"HOME": str(self.home), "PATH": f"{fake_bin}:{os.environ['PATH']}"}
        self.state = self.home / ".agents" / "state"

    def ask(self, route, **env):
        return subprocess.run([str(BIN / "ask.sh"), route, "fixture prompt"],
                              cwd=self.home, env=self.env | env,
                              capture_output=True, text=True, timeout=20)

    def records(self):
        return [json.loads(line) for line in (self.state / "delegation-usage.jsonl").read_text().splitlines()]

    def test_text_mode_and_cache_buckets(self):
        result = self.ask("claude-text", TEST_CLAUDE_EXPECT_TEXT="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Claude verified"))
        [row] = self.records()
        self.assertEqual((row["model"], row["mode"], row["input_tokens"], row["total_tokens"]),
                         ("fixture-sonnet", "text", 75, 87))
        self.assertEqual((row["uncached_input_tokens"], row["cache_read_input_tokens"],
                          row["cache_write_input_tokens"]), (5, 50, 20))
        for path in self.state.iterdir():
            saved = path.read_text()
            self.assertNotIn("fixture prompt", saved)
            self.assertNotIn("Claude verified", saved)
        self.assertFalse((self.state / "delegation.log").exists())

    def test_codex_structured_usage_and_reply(self):
        result = self.ask("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Codex verified\n")
        [row] = self.records()
        self.assertEqual((row["input_tokens"], row["cache_read_input_tokens"], row["total_tokens"]),
                         (80, 30, 90))

    def test_codex_success_does_not_require_usage(self):
        result = self.ask("codex", TEST_CODEX_NO_USAGE="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Codex verified\n")
        [row] = self.records()
        self.assertEqual(row["exit_code"], 0)
        self.assertIsNone(row["total_tokens"])

    def test_failures_have_nonzero_exit_and_unknown_usage(self):
        codex = self.ask("codex", TEST_FAIL_CODEX="1")
        claude = self.ask("claude", TEST_CLAUDE_AUTH_FAIL="1")
        self.assertEqual((codex.returncode, claude.returncode), (7, 3))
        self.assertEqual((codex.stdout, claude.stdout), ("", ""))
        rows = self.records()
        self.assertEqual([row["exit_code"] for row in rows], [7, 3])
        self.assertTrue(all(row["total_tokens"] is None for row in rows))

    def test_orchestra_retries_with_stage_usage_and_no_stale_reply(self):
        play = orchestra_functions()["play"]
        run_dir = self.home / "20261202-fixture"
        run_dir.mkdir()
        role = {"name": "scribe", "body": "fixture", "engines": ["codex", "claude"], "readonly": False}
        def pick(role, *_):
            return next(iter(role["engines"]), None), "fixture"

        fixture_env = self.env | {"TEST_FAIL_CODEX": "1", "TEST_CLAUDE_EXPECT_TEXT": "1"}
        with patch.dict(os.environ, fixture_env, clear=True):
            with patch.dict(play.__globals__, {"ASK": BIN / "ask.sh", "pick": pick}):
                report, engine = play(role, "fixture prompt", self.home, run_dir, 1, [], lambda _: None)
        self.assertEqual(engine, "claude")
        self.assertIn("Claude verified", report.read_text())
        self.assertNotIn("Stale Codex reply", report.read_text())
        self.assertFalse(list(run_dir.glob("*.prompt")))
        self.assertEqual([(r["target"], r["exit_code"], r["orchestra_run"], r["orchestra_stage"])
                          for r in self.records()],
                         [("codex", 7, run_dir.name, "01-scribe"),
                          ("claude-text", 0, run_dir.name, "01-scribe")])

    def test_scribe_gets_head_and_verdict_without_repository_diff(self):
        prompt = orchestra_functions()["build_prompt"]
        earlier = self.home / "01-reviewer.md"
        earlier.write_text("Key findings.\n" + "long output\n" * 400 + "VERDICT: PASS")
        with patch.dict(prompt.__globals__, {"repo_diff": self.fail}):
            text = prompt({"name": "scribe", "body": "fixture"}, "fixture prompt",
                          self.home, [earlier], "local")
        self.assertIn("Key findings.", text)
        self.assertIn("VERDICT: PASS", text)
        self.assertIn("[… excerpt …]", text)
        self.assertLess(len(text), 1800)

    def test_linked_worktree_ignores_orchestra_output(self):
        repo = self.home / "repo"
        checkout = self.home / "checkout"
        self.git(self.home, "init", "-q", str(repo))
        self.git(repo, "commit", "--allow-empty", "-qm", "fixture")
        self.git(repo, "worktree", "add", "-q", "--detach", str(checkout))
        (checkout / ".orchestra").mkdir()
        (checkout / ".orchestra/run.log").write_text("INTERNAL_RUN_OUTPUT")
        functions = orchestra_functions()
        prompt = functions["build_prompt"]
        self.assertNotIn("INTERNAL_RUN_OUTPUT", prompt(
            {"name": "reviewer", "body": "fixture"}, "fixture", checkout, [], "local",
        ))
        functions["ignore_run_artifacts"](checkout)
        self.assertEqual(self.git(checkout, "status", "--porcelain"), "")

    def test_diff_skips_symlink_targets_and_keeps_paths_with_spaces(self):
        self.git(self.home, "init", "-q")
        self.git(self.home, "commit", "--allow-empty", "-qm", "fixture")
        repo = self.home / "repo"
        self.git(self.home, "worktree", "add", "-q", "--detach", str(repo))
        outside = self.home / "outside.txt"
        outside.write_text("OUTSIDE_DATA")
        (repo / "linked.txt").symlink_to(outside)
        (repo / "with spaces.txt").write_text("INSIDE_CHANGE")
        prompt = orchestra_functions()["build_prompt"]
        text = prompt({"name": "reviewer", "body": "fixture"}, "fixture", repo, [], "local")
        self.assertNotIn("OUTSIDE_DATA", text)
        self.assertIn("INSIDE_CHANGE", text)

    def git(self, repo, *args):
        result = subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=fixture",
             "-c", "user.email=fixture@example.invalid", *args],
            capture_output=True, text=True, check=True,
        )
        return result.stdout


if __name__ == "__main__":
    unittest.main()
