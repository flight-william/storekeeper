"""Tests that a read command's dry run shows every read a live run can make, not
only the first, so the owner approves the whole plan; and that the declared
reads cover every path the command really reads.

python3 -I tests/test_reads.py
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE), str(HERE.parent / "testkit")]
cli = importlib.import_module("storekeeper.cli")
fake = importlib.import_module("submission_fake")
status_tests = importlib.import_module("test_status")
APP, Case, FakeAPI = fake.APP, fake.Case, fake.FakeAPI


def dry(*argv) -> tuple[dict, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        cli.main([*argv, "--json"])
    text = io.StringIO()  # the text report: lines on stdout, the error on stderr
    with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
        cli.main(list(argv))
    return json.loads(out.getvalue()), text.getvalue()


def matches(path: str, reads: list[str], query: dict | None = None) -> bool:
    """The path fits a declared read, and every query name sent is named in it."""
    for read in reads:
        plain = re.sub(r"\{[^}]*\}", "{}", read)  # "{each version}" has spaces
        method, pattern = plain.split(" ")[0], plain.split(" ")[1].split("?")[0]
        regex = re.escape(pattern).replace(r"\{\}", "[A-Za-z0-9_-]+")
        if method == "GET" and re.fullmatch(regex, path):
            return all(f"{name}=" in read for name in (query or {}))
    return False


def asked(command: str, table: dict) -> list[tuple[str, dict | None]]:
    api = FakeAPI(table)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        cli.main([command, APP, "--live", "--json"], api=api)
    return [(path, api.params.get(path)) for path in api.asked]


class TheWholePlan(Case):
    def test_each_dry_run_lists_every_read_and_says_so_in_the_text(self):
        wait = ["wait-build", APP, "--build", "2", "--version", "1.0", "--platform", "IOS"]
        for argv in (["status", APP], ["check-submission", APP], wait):
            with self.subTest(argv=argv[0]):
                doc, text = dry(*argv)
                reads = doc["result"]["reads"]
                self.assertTrue(reads and all(r.startswith("GET /v") for r in reads), reads)
                first = reads[0].split(" ")[1].split("?")[0].replace("{app}", APP)
                self.assertEqual(doc["result"]["plan"][0]["path"], first)
                self.assertIn("a live run reads", text)
                for read in reads:
                    self.assertIn(read, text)

    def test_the_declared_reads_cover_every_path_check_submission_reads(self):
        doc, _ = dry("check-submission", APP)
        for path, query in asked("check-submission", fake.complete()):
            # the limit on manualPrices is paging, not a filter
            named = {k: v for k, v in (query or {}).items() if k != "limit"}
            self.assertTrue(matches(path, doc["result"]["reads"], named), path)

    def test_the_declared_reads_cover_every_path_status_reads(self):
        doc, _ = dry("status", APP)
        for path, query in asked("status", status_tests.on_sale_with_update_in_review()):
            self.assertTrue(matches(path, doc["result"]["reads"], query), (path, query))

    def test_the_declared_read_names_every_filter_wait_build_sends(self):
        doc, _ = dry("wait-build", APP, "--build", "2", "--version", "1.0", "--platform", "IOS")
        self.assertTrue(
            matches("/v1/builds", doc["result"]["reads"], doc["result"]["plan"][0]["query"])
        )


class NotCheckedInText(Case):
    def test_the_text_names_what_is_not_checked_on_a_dry_run(self):
        _, text = dry("check-submission", APP)
        self.assertIn("not checked, look at it before you submit: app privacy", text)

    def test_and_when_the_submission_is_incomplete(self):
        table = fake.complete()
        table[fake.VERSIONS]["data"][0]["attributes"]["copyright"] = ""
        text = io.StringIO()
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            code = cli.main(["check-submission", APP, "--live"], api=FakeAPI(table))
        self.assertEqual(code, 1)
        self.assertIn("not checked, look at it before you submit: app privacy", text.getvalue())


class Help(Case):
    def test_help_says_where_the_text_goes_with_json(self):
        """Also in each command's own --help, where a reader of --json looks."""
        for argv in (["--help"], ["status", "--help"], ["check-submission", "--help"],
                     ["wait-build", "--help"], ["api", "--help"]):  # fmt: skip
            with self.subTest(argv=argv):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    with contextlib.suppress(SystemExit):  # --help exits after printing
                        cli.main(argv)
                self.assertIn("the text report goes to stderr", " ".join(out.getvalue().split()))


if __name__ == "__main__":
    import unittest

    unittest.main()
