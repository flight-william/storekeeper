"""Tests for `storekeeper wait-build`: wait until Apple has processed an
uploaded build, instead of a polling script copied for every build.

python3 -I tests/test_wait_build.py
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE), str(HERE.parent / "testkit")]
cli = importlib.import_module("storekeeper.cli")
fake = importlib.import_module("submission_fake")
APP, Case = fake.APP, fake.Case
ASCError = importlib.import_module("storekeeper.errors").ASCError
WHICH = ["--version", "1.5", "--platform", "MAC_OS"]  # train and platform: one build per number
BUILDS = "/v1/builds"


def build(state, number="29", expired=False):
    attrs = {"version": number, "processingState": state, "expired": expired}
    return {"type": "builds", "id": f"b-{number}", "attributes": attrs}


class Answers:
    """Apple's answers to the builds read, one per poll; the last one repeats."""

    def __init__(self, *pages):
        self.pages = [{"data": p} for p in pages]
        self.reads = 0
        self.params: list = []
        self.plan: list = []

    def get_all(self, path, params=None):
        assert path == BUILDS, path
        self.params.append(params)
        if self.reads >= 50:  # a wait past its deadline fails the test instead of hanging
            raise AssertionError("still reading after 50 polls")
        page = self.pages[min(self.reads, len(self.pages) - 1)]
        self.reads += 1
        if page["data"] == "lost":  # the network dropped on this read
            raise ASCError("no response", code="no_response", fix="try again")
        return list(page["data"])


class Clock:
    def __init__(self):
        self.now = 0.0
        self.slept: list = []

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def wait(api, *extra, clock=None) -> tuple[int, dict]:
    clock = clock or Clock()
    out = io.StringIO()
    argv = ["wait-build", APP, "--build", "29", *WHICH, "--live", "--json", *extra]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(argv, api=api, sleep=clock.sleep, clock=lambda: clock.now)
    return code, json.loads(out.getvalue())


class Waiting(Case):
    def test_waits_through_processing_until_valid(self):
        api = Answers([], [build("PROCESSING")], [build("VALID")])  # not listed yet at first
        code, doc = wait(api)
        self.assertEqual(code, 0, doc)
        self.assertEqual(doc["result"]["build"], {"version": "29", "processingState": "VALID",
                                                  "expired": False})  # fmt: skip
        self.assertEqual(api.reads, 3)

    def test_reads_only_this_build_of_this_train_and_platform(self):
        """Review H1: a number repeats across trains and platforms; all three
        together name one build, so an older build can never answer."""
        api = Answers([build("VALID")])
        wait(api, "--platform", "ios")
        which = {"filter[preReleaseVersion.version]": "1.5",
                 "filter[preReleaseVersion.platform]": "IOS"}  # fmt: skip
        self.assertEqual(api.params[0], {"filter[app]": APP, "filter[version]": "29", **which})

    def test_train_and_platform_are_required(self):
        for left_out in ("--version", "--platform"):
            with self.subTest(left_out=left_out):
                i = WHICH.index(left_out)
                argv = ["wait-build", APP, "--build", "29", *(WHICH[:i] + WHICH[i + 2:]),
                        "--live", "--json"]  # fmt: skip
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    code = cli.main(argv, api=Answers([build("VALID")]))
                self.assertEqual(code, 2)

    def test_a_dropped_read_is_waited_through(self):
        """Review M1: one lost connection in a long wait is not the answer."""
        code, doc = wait(Answers("lost", [build("PROCESSING")], "lost", [build("VALID")]))
        self.assertEqual(code, 0, doc)

    def test_still_dropped_at_the_deadline_cannot_be_told(self):
        code, doc = wait(Answers("lost"), "--timeout", "60", "--every", "30")
        self.assertEqual(code, 4, doc)
        self.assertEqual(doc["error"]["code"], "no_response")

    def test_a_failed_build_is_a_finding(self):
        for state in ("FAILED", "INVALID"):
            with self.subTest(state=state):
                code, doc = wait(Answers([build("PROCESSING")], [build(state)]))
                self.assertEqual(code, 1, doc)
                self.assertEqual(doc["error"]["code"], "build_not_valid")
                self.assertIn(state, doc["error"]["message"])

    def test_an_expired_build_is_a_finding(self):
        code, doc = wait(Answers([build("VALID", expired=True)]))
        self.assertEqual(code, 1, doc)
        self.assertEqual(doc["error"]["code"], "build_not_valid")

    def test_not_processed_in_time_cannot_be_told(self):
        clock = Clock()
        code, doc = wait(Answers([build("PROCESSING")]), "--timeout", "120", "--every", "30",
                         clock=clock)  # fmt: skip
        self.assertEqual(code, 4, doc)
        self.assertEqual(doc["error"]["code"], "cannot_tell")
        self.assertEqual(doc["result"]["build"]["processingState"], "PROCESSING")
        self.assertLessEqual(clock.now, 120)
        self.assertEqual(clock.slept, [30, 30, 30, 30])

    def test_two_builds_with_one_number_cannot_be_told(self):
        two = [build("VALID"), {**build("PROCESSING"), "id": "b-other"}]
        code, doc = wait(Answers(two))
        self.assertEqual(code, 4, doc)
        self.assertIn("App Store Connect", doc["error"]["fix"])


class DryRunAndUsage(Case):
    def test_a_dry_run_reads_nothing_and_never_exits_0(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["wait-build", APP, "--build", "29", *WHICH, "--json"])
        doc = json.loads(out.getvalue())
        self.assertEqual(code, 4, doc)
        self.assertEqual(doc["error"]["code"], "cannot_tell")
        self.assertEqual(doc["result"]["plan"][0]["path"], BUILDS)

    def test_bad_values_are_usage(self):
        """Review M2 and L3: --every 0 would loop into Apple's rate limit; a
        platform typo would wait out the whole timeout."""
        bad_values = (
            ["--build", "29&x=1"], ["--every", "0"], ["--every", "4"],
            ["--timeout", "-1"], ["--platform", "MACOS"], ["--version", "1/5"],
        )  # fmt: skip
        for bad in bad_values:
            with self.subTest(bad=bad):
                argv = ["wait-build", APP, "--build", "29", *WHICH, *bad, "--live", "--json"]
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    code = cli.main(argv, api=Answers([build("VALID")]))
                self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
