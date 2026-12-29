"""
Tests for the automated smoke test (tale.smoketest) and the dummy LLM backend.

The full story run is executed in a subprocess so the game driver's global
state (mud_context, object registry, sys.modules, cwd) doesn't leak into
the other tests.

'Tale' mud driver, mudlib and interactive fiction framework
Copyright by Irmen de Jong (irmen@razorvine.net)
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from tale.llm.llm_io import DummyIoUtil
from tale.llm.schemas import ActionListSchema, DialogueSchema
from tale.smoketest import SmokeTestError, _check_crash_log, load_script, load_steps


class TestDummyBackend(unittest.TestCase):
    def test_canned_responses_are_used_in_order(self):
        io_util = DummyIoUtil(responses=["first", "second"])
        self.assertEqual("first", io_util.synchronous_request({}, prompt="p1"))
        self.assertEqual("second", io_util.asynchronous_request({}, prompt="p2"))
        self.assertEqual(DummyIoUtil.DEFAULT_RESPONSE, io_util.stream_request({}, prompt="p3"))
        self.assertEqual(["p1", "p2", "p3"], io_util.requests)

    def test_default_response(self):
        io_util = DummyIoUtil(default_response="canned")
        self.assertEqual("canned", io_util.synchronous_request({}, prompt="x"))

    def test_structured_request_uses_valid_canned_json(self):
        io_util = DummyIoUtil(responses=['{"response": "hello there", "sentiment": "wary"}'])
        model = io_util.structured_request({}, prompt="p", model=DialogueSchema)
        self.assertEqual("hello there", model.response)
        self.assertEqual("wary", model.sentiment)

    def test_structured_request_falls_back_to_schema_defaults(self):
        # a canned answer that is not valid JSON for the model still yields a valid model
        io_util = DummyIoUtil(responses=["not json at all"])
        model = io_util.structured_request({}, prompt="p", model=DialogueSchema)
        self.assertTrue(model.response)   # required field got a non-empty canned default
        actions = io_util.structured_request({}, prompt="p", model=ActionListSchema)
        self.assertEqual([], actions.actions)


class TestSmokeTestHelpers(unittest.TestCase):
    def test_load_script_skips_comments_and_blank_lines(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("# comment\n\nlook\n  north  \n# another\nquit\ny\n")
            path = f.name
        try:
            self.assertEqual(["look", "north", "quit", "y"], load_script(path))
        finally:
            os.unlink(path)

    def test_load_steps_parses_expect_directives(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("# comment\nlook\n# expect: Entrance\n# expect-not: rat\n"
                    "hide\n# expect: You hide yourself.\nquit\ny\n")
            path = f.name
        try:
            self.assertEqual(
                ["look", ("expect", "Entrance"), ("expect_not", "rat"),
                 "hide", ("expect", "You hide yourself."), "quit", "y"],
                load_steps(path))
        finally:
            os.unlink(path)

    def test_load_steps_directive_before_any_command_is_kept_for_runner_to_reject(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("# expect: nope\nlook\n")
            path = f.name
        try:
            self.assertEqual([("expect", "nope"), "look"], load_steps(path))
        finally:
            os.unlink(path)

    def test_crash_log_check_raises_when_log_grew(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tale_crash.log")
            with open(path, "w") as f:
                f.write("old crash\n")
            with open(path, "rb") as f:
                before = f.read()
            _check_crash_log(path, before)   # unchanged: no error
            with open(path, "a") as f:
                f.write("new crash\n")
            with self.assertRaises(SmokeTestError) as cm:
                _check_crash_log(path, before)
            message = str(cm.exception)
            self.assertIn("new crash", message)
            self.assertNotIn("old crash", message.split("changed during the smoke test:")[-1])

    def test_crash_log_check_raises_when_log_appeared(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tale_crash.log")
            _check_crash_log(path, None)   # file did not exist before and still doesn't: no error
            with open(path, "w") as f:
                f.write("crash\n")
            with self.assertRaises(SmokeTestError):
                _check_crash_log(path, None)


class TestPrancingLlamaSmokeTest(unittest.TestCase):
    """Run the prancingllama story end-to-end with the dummy backend and the smoke scripts.
    Fails if any step times out, if an '# expect:' assertion fails, or if the crash log
    changes during the run."""

    def _run_smoke_script(self, script_name: str, extra_args=()):
        repo_root = pathlib.Path(__file__).parent.parent.resolve()
        game = repo_root / "stories" / "prancingllama"
        script = game / script_name
        self.assertTrue(script.exists(), "smoke script missing: %s" % script)
        with tempfile.TemporaryDirectory() as tmp:
            # run in a temp cwd so the crash log and other artifacts don't pollute the repo
            env = dict(os.environ, PYTHONPATH=str(repo_root) + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run(
                [sys.executable, "-m", "tale.smoketest",
                 "--game", str(game), "--script", str(script), "--timeout", "60", *extra_args],
                cwd=tmp, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(0, result.returncode,
                         msg="smoke test failed.\nstdout:\n%s\nstderr:\n%s" % (result.stdout, result.stderr))
        self.assertIn("SMOKE TEST OK", result.stdout)

    def test_prancingllama_smoke_test(self):
        self._run_smoke_script("smoke_test.txt")

    def test_prancingllama_stealth_smoke_test(self):
        # exercises the stealth rework (hide stance, concealment, perception contests):
        # wizard mode for !set/!set_concealment/!perceive, fixed seed for reproducible rolls
        self._run_smoke_script("smoke_test_stealth.txt", extra_args=["--wizard", "--seed", "42"])


class TestBeatsStorySmokeTest(unittest.TestCase):
    """Run the beats_test story (authored beats, advanced by player actions: dialogue,
    quest completion, kill) end-to-end with the dummy backend: it must not crash the driver."""

    def test_beats_story_smoke_test(self):
        repo_root = pathlib.Path(__file__).parent.parent.resolve()
        game = repo_root / "stories" / "beats_test"
        script = game / "smoke_test.txt"
        self.assertTrue(script.exists(), "smoke script missing: %s" % script)
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PYTHONPATH=str(repo_root) + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run(
                [sys.executable, "-m", "tale.smoketest",
                 "--game", str(game), "--script", str(script), "--timeout", "90"],
                cwd=tmp, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(0, result.returncode,
                         msg="smoke test failed.\nstdout:\n%s\nstderr:\n%s" % (result.stdout, result.stderr))
        self.assertIn("SMOKE TEST OK", result.stdout)


class TestNonlethalArenaSmokeTest(unittest.TestCase):
    """Run the non-lethal arena story end-to-end with the dummy backend and its smoke script.
    Verifies non-lethal combat (StoryConfig combat_type/lethal): the story config sets
    combat_type "non-lethal" without an explicit lethal flag, so lethal=False is derived
    from the combat tone. Attacking the training dummy must floor its hp at 1
    ("knocked out and yields"), never kill it. Fails on timeouts, crashes, or wrong narration."""

    def test_nonlethal_arena_smoke_test(self):
        repo_root = pathlib.Path(__file__).parent.parent.resolve()
        game = repo_root / "stories" / "nonlethal_arena"
        script = game / "smoke_test.txt"
        self.assertTrue(script.exists(), "smoke script missing: %s" % script)
        with tempfile.TemporaryDirectory() as tmp:
            # run in a temp cwd so the crash log and other artifacts don't pollute the repo
            env = dict(os.environ, PYTHONPATH=str(repo_root) + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run(
                [sys.executable, "-m", "tale.smoketest",
                 "--game", str(game), "--script", str(script), "--timeout", "60"],
                cwd=tmp, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(0, result.returncode,
                         msg="smoke test failed.\nstdout:\n%s\nstderr:\n%s" % (result.stdout, result.stderr))
        self.assertIn("SMOKE TEST OK", result.stdout)
        # non-lethal combat: the dummy is knocked out at the hp floor of 1, never killed
        self.assertIn("is knocked out and yields.", result.stdout)
        self.assertNotIn("dies from their injuries", result.stdout)


class TestJsonOnlyStorySmokeTest(unittest.TestCase):
    """A JSON-only story folder (world.json + story_config.json, no story.py) must
    launch and play end-to-end. Regression: the resources VFS and the zones loading
    assumed a 'story'/'zones' package exists, so such stories (e.g. story packs
    installed into stories/) crashed at driver startup."""

    def test_json_only_story_launches(self):
        repo_root = pathlib.Path(__file__).parent.parent.resolve()
        fixture = repo_root / "tests" / "files" / "world_story"
        with tempfile.TemporaryDirectory() as tmp:
            game = pathlib.Path(tmp) / "json_only_story"
            shutil.copytree(fixture, game, ignore=shutil.ignore_patterns("__pycache__"))
            (game / "story.py").unlink()   # turn the fixture into a JSON-only story
            # adapt the config for a standalone launch: no zones package to load,
            # a preset player so no creation dialog is needed, and epoch 0 (the
            # value save_story_config writes; the fixture's legacy epoch 100 is
            # not a valid game clock start)
            config_path = game / "story_config.json"
            config = json.loads(config_path.read_text())
            config["zones"] = []
            config["player_name"] = "tester"
            config["player_gender"] = "m"
            config["epoch"] = 0
            config_path.write_text(json.dumps(config))
            script = pathlib.Path(tmp) / "script.txt"
            script.write_text("look\nquit\ny\n")
            # run in a temp cwd so the crash log and other artifacts don't pollute the repo
            env = dict(os.environ, PYTHONPATH=str(repo_root) + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run(
                [sys.executable, "-m", "tale.smoketest",
                 "--game", str(game), "--script", str(script), "--timeout", "60"],
                cwd=tmp, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(0, result.returncode,
                         msg="smoke test failed.\nstdout:\n%s\nstderr:\n%s" % (result.stdout, result.stderr))
        self.assertIn("SMOKE TEST OK", result.stdout)
        # the player actually arrived at the configured start location
        self.assertIn("Cave entrance", result.stdout)


if __name__ == '__main__':
    unittest.main()
