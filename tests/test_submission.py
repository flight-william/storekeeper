"""Tests for the submission check (storekeeper check-submission): a complete
app, what is private, the dry run, narrowing, ids, and no editable version.
The gaps App Review refuses, one at a time, are in test_submission_gaps.py.

python3 -I tests/test_submission.py
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE), str(HERE.parent / "testkit")]
cli = importlib.import_module("storekeeper.cli")
fake = importlib.import_module("submission_fake")
APP, VERSIONS, V, LOC = fake.APP, fake.VERSIONS, fake.V, fake.LOC
Case, FakeAPI, attrs, check, complete, rows = (
    fake.Case,
    fake.FakeAPI,
    fake.attrs,
    fake.check,
    fake.complete,
    fake.rows,
)
version = fake.version


class Complete(Case):
    def test_a_complete_submission_is_ready(self):
        code, doc = check(complete())
        self.assertEqual(code, 0, doc)
        self.assertTrue(doc["result"]["ready"])
        self.assertTrue(all(r["ok"] is True for r in doc["result"]["rows"]))
        self.assertEqual(
            set(rows(doc)),
            {
                "an editable version exists",
                "IOS 1.0 build attached and VALID",
                "IOS 1.0 encryption declared on the build",
                "IOS 1.0 copyright",
                "IOS 1.0 has localizations",
                "IOS 1.0 en-US listing text",
                "IOS 1.0 en-US screenshots delivered",
                "IOS 1.0 review details",
                "primary category set",
                "privacy policy URL in every language",
                "age rating answered",
                "content rights declared",
                "a price is set",
                "available in at least one territory",
            },
        )
        self.assertEqual(
            doc["result"]["not_checked"],
            [
                "app privacy (no API to read it)",
                "the iPad screenshot set, when the app runs on iPad",
                "required screenshot sizes on platforms other than IOS and MAC_OS",
            ],
        )


class Private(Case):
    def test_no_review_contact_value_reaches_the_output(self):
        table = complete()
        attrs(table, f"{V}/appStoreReviewDetail").update(
            demoAccountRequired=True, demoAccountName="demo-user", demoAccountPassword="s3cret-pw"
        )
        self.assert_not_shown(table)

    def test_nor_when_the_review_details_fail(self):
        """Review S2: the failing path is where the detail is built from the fields."""
        table = complete()
        attrs(table, f"{V}/appStoreReviewDetail").update(
            contactLastName="", demoAccountRequired=True, demoAccountName="demo-user",
            demoAccountPassword="", notes="Tap Play. " * 401,
        )  # fmt: skip
        code, doc = check(table)
        self.assertFalse(rows(doc)["IOS 1.0 review details"]["ok"])
        self.assert_not_shown(table)

    def assert_not_shown(self, table: dict):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            cli.main(["check-submission", APP, "--live", "--json"], api=FakeAPI(table))
            cli.main(["check-submission", APP, "--live"], api=FakeAPI(table))
        text = out.getvalue() + err.getvalue()
        for value in ("Ada", "Reviewer", "+10000000000", "ada@example.com", "demo-user",
                      "s3cret-pw", "Tap Play."):  # fmt: skip
            self.assertNotIn(value, text)


class DryRun(Case):
    def test_without_live_nothing_is_read_and_the_first_request_is_planned(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["check-submission", APP, "--json"])  # no key, no settings
        doc = json.loads(out.getvalue())
        # Never exit 0: 0 means "ready", and a dry run has read nothing (review C1).
        self.assertEqual(code, 4, doc)
        self.assertEqual(doc["error"]["code"], "cannot_tell")
        self.assertIn("--live", doc["error"]["fix"])
        self.assertEqual(doc["command"], "check-submission")
        self.assertIs(doc["result"]["live"], False)
        self.assertIsNone(doc["result"]["ready"])
        self.assertEqual(doc["result"]["rows"], [])
        self.assertEqual(
            doc["result"]["plan"], [{"method": "GET", "path": VERSIONS, "query": {}, "body": None}]
        )

    def test_live_without_settings_is_env_missing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            env = {k: v for k, v in __import__("os").environ.items() if not k.startswith("ASC_")}
            with unittest.mock.patch.dict("os.environ", env, clear=True):
                code = cli.main(["check-submission", APP, "--live", "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["error"]["code"], "env_missing")


def with_mac(table: dict) -> dict:
    """The complete app plus a Mac version 2.0 that has nothing yet."""
    table[VERSIONS]["data"].append(version("v-mac", platform="MAC_OS", string="2.0"))
    table["/v1/appStoreVersions/v-mac/appStoreVersionLocalizations"] = {"data": []}
    return table


class Narrowing(Case):
    def test_every_editable_version_is_checked(self):
        code, doc = check(with_mac(complete()))
        self.assertEqual(code, 1)
        self.assertTrue(rows(doc)["IOS 1.0 build attached and VALID"]["ok"])
        self.assertFalse(rows(doc)["MAC_OS 2.0 build attached and VALID"]["ok"])

    def test_platform_narrows_to_that_platform(self):
        code, doc = check(with_mac(complete()), "--platform", "IOS")
        self.assertEqual(code, 0, doc)
        self.assertFalse(any(r["check"].startswith("MAC_OS") for r in doc["result"]["rows"]))

    def test_version_narrows_to_that_version_string(self):
        code, doc = check(with_mac(complete()), "--version", "2.0")
        self.assertEqual(code, 1)
        self.assertFalse(any(r["check"].startswith("IOS") for r in doc["result"]["rows"]))
        self.assertIn("MAC_OS 2.0 has localizations", rows(doc))

    def test_nothing_matching_is_not_ready_and_says_what_exists(self):
        code, doc = check(complete(), "--version", "9.9")
        self.assertEqual(code, 1)
        row = rows(doc)["an editable version exists"]
        self.assertFalse(row["ok"])
        self.assertIn("IOS 1.0 PREPARE_FOR_SUBMISSION", row["detail"])


class Ids(Case):
    """Review S1: an id goes into a path only when it is one plain segment."""

    def test_an_app_id_that_is_not_digits_is_usage(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(
                ["check-submission", "123/appInfos", "--live", "--json"], api=FakeAPI({})
            )
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["error"]["code"], "usage")

    def test_an_id_in_apples_answer_that_is_not_one_segment_is_refused(self):
        table = complete()
        table[VERSIONS]["data"][0]["id"] = "v-ios/appStoreReviewDetail"
        code, doc = check(table)
        self.assertEqual(code, 1)
        self.assertEqual(doc["error"]["code"], "path_refused")


class NotChecked(Case):
    def test_a_ready_report_names_what_it_did_not_check(self):
        """Review C6: ready is not the whole story; the report says what to look at."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["check-submission", APP, "--live"], api=FakeAPI(complete()))
        self.assertEqual(code, 0)
        self.assertIn("not checked, look at it before you submit: app privacy", out.getvalue())


class StateFields(Case):
    """Review M3 (a568ba1): Apple's appVersionState beside the deprecated appStoreState."""

    def test_a_version_in_a_draft_submission_is_still_checked(self):
        table = complete()
        attrs_ = table[VERSIONS]["data"][0]["attributes"]
        del attrs_["appStoreState"]  # only the new field says it is still editable
        attrs_["appVersionState"] = "READY_FOR_REVIEW"
        code, doc = check(table)
        self.assertEqual(code, 0, doc)
        self.assertIn("IOS 1.0 build attached and VALID", rows(doc))

    def test_a_version_with_only_the_new_field_is_checked(self):
        table = complete()
        attrs_ = table[VERSIONS]["data"][0]["attributes"]
        attrs_["appVersionState"] = attrs_.pop("appStoreState")
        code, doc = check(table)
        self.assertEqual(code, 0, doc)

    def test_after_a_pre_order_the_version_is_not_an_update(self):
        """With both fields too: appVersionState has no pre-order value (review M1)."""
        table = complete()
        table[VERSIONS]["data"][1]["attributes"]["appStoreState"] = "PREORDER_READY_FOR_SALE"
        table[VERSIONS]["data"][1]["attributes"]["appVersionState"] = "READY_FOR_DISTRIBUTION"
        for loc in table[f"{V}/appStoreVersionLocalizations"]["data"]:
            loc["attributes"]["whatsNew"] = ""
        code, doc = check(table)
        self.assertEqual(code, 0, doc)  # no What's New needed on a first release


class NoVersion(Case):
    def test_an_app_with_no_editable_version_is_not_ready(self):
        table = {VERSIONS: {"data": [version(state="READY_FOR_SALE")]}}
        code, doc = check(table)
        self.assertEqual(code, 1)
        self.assertEqual(doc["error"]["code"], "submission_incomplete")
        self.assertFalse(doc["result"]["ready"])
        row = rows(doc)["an editable version exists"]
        self.assertFalse(row["ok"])
        self.assertIn("READY_FOR_SALE", row["detail"])


if __name__ == "__main__":
    unittest.main()
