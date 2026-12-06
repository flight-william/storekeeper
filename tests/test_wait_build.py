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
        page = self.pages[min(self.reads, len(self.pages) - 1)]
        self.reads += 1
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
    argv = ["wait-build", APP, "--build", "29", "--live", "--json", *extra]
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

    def test_reads_only_this_apps_build_number(self):
        api = Answers([build("VALID")])
        wait(api, "--platform", "mac_os")
        platform = {"filter[preReleaseVersion.platform]": "MAC_OS"}
        self.assertEqual(api.params[0], {"filter[app]": APP, "filter[version]": "29", **platform})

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
        self.assertIn("--platform", doc["error"]["fix"])


class DryRunAndUsage(Case):
    def test_a_dry_run_reads_nothing_and_never_exits_0(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["wait-build", APP, "--build", "29", "--json"])
        doc = json.loads(out.getvalue())
        self.assertEqual(code, 4, doc)
        self.assertEqual(doc["error"]["code"], "cannot_tell")
        self.assertEqual(doc["result"]["plan"][0]["path"], BUILDS)

    def test_a_build_number_that_is_not_numbers_and_dots_is_usage(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            argv = ["wait-build", APP, "--build", "29&x=1", "--live", "--json"]
            code = cli.main(argv, api=Answers([]))
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
