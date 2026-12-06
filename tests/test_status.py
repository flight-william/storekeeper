"""Tests for `storekeeper status`: where each version of an app stands, read
from Apple, so no one answers "is it in review?" from memory or notes.

python3 -I tests/test_status.py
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
APP, VERSIONS, Case, FakeAPI, version = (
    fake.APP,
    fake.VERSIONS,
    fake.Case,
    fake.FakeAPI,
    fake.version,
)
SUBMISSIONS = "/v1/reviewSubmissions"


def build(number="24", state="VALID", expired=False):
    attrs = {"version": number, "processingState": state, "expired": expired}
    return {"data": {"type": "builds", "id": f"b-{number}", "attributes": attrs}}


def submission(sid, platform, state, submitted):
    attrs = {"platform": platform, "state": state, "submittedDate": submitted}
    return {"type": "reviewSubmissions", "id": sid, "attributes": attrs}


def on_sale_with_update_in_review() -> dict:
    """iPhone 1.0 on sale (build 10), 1.1 waiting for review (build 11); 0.9 replaced."""
    return {
        VERSIONS: {"data": [
            version("v-09", state="REPLACED_WITH_NEW_VERSION", string="0.9"),
            version("v-10", state="READY_FOR_SALE", string="1.0"),
            version("v-11", state="WAITING_FOR_REVIEW", string="1.1"),
        ]},
        "/v1/appStoreVersions/v-10/build": build("10"),
        "/v1/appStoreVersions/v-11/build": build("11"),
        SUBMISSIONS: {"data": [
            submission("rs-1", "IOS", "COMPLETE", "2026-11-01T10:00:00Z"),
            submission("rs-2", "IOS", "WAITING_FOR_REVIEW", "2026-12-05T09:30:00Z"),
        ]},
    }  # fmt: skip


def status(table: dict, *extra: str) -> tuple[int, dict, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["status", APP, "--live", "--json", *extra], api=FakeAPI(table))
    text = io.StringIO()
    with contextlib.redirect_stdout(text), contextlib.redirect_stderr(io.StringIO()):
        cli.main(["status", APP, "--live", *extra], api=FakeAPI(table))
    return code, json.loads(out.getvalue()), text.getvalue()


class WhereItStands(Case):
    def test_each_current_version_with_its_state_build_and_whether_it_is_live(self):
        code, doc, text = status(on_sale_with_update_in_review())
        self.assertEqual(code, 0, doc)
        self.assertEqual(
            doc["result"]["versions"],
            [
                {"platform": "IOS", "version": "1.0", "state": "READY_FOR_SALE", "live": True,
                 "build": {"version": "10", "processingState": "VALID", "expired": False}},
                {"platform": "IOS", "version": "1.1", "state": "WAITING_FOR_REVIEW", "live": False,
                 "build": {"version": "11", "processingState": "VALID", "expired": False}},
            ],
        )  # fmt: skip
        self.assertIn("IOS 1.0  READY_FOR_SALE  live  build 10 VALID", text)
        self.assertIn("IOS 1.1  WAITING_FOR_REVIEW  build 11 VALID", text)

    def test_a_replaced_version_is_not_listed(self):
        code, doc, text = status(on_sale_with_update_in_review())
        self.assertNotIn("0.9", [v["version"] for v in doc["result"]["versions"]])
        self.assertNotIn("0.9", text)

    def test_the_latest_review_submission_per_platform(self):
        code, doc, text = status(on_sale_with_update_in_review())
        self.assertEqual(
            doc["result"]["review_submissions"],
            [
                {
                    "platform": "IOS",
                    "state": "WAITING_FOR_REVIEW",
                    "submitted": "2026-12-05T09:30:00Z",
                }
            ],
        )
        self.assertIn(
            "IOS review submission WAITING_FOR_REVIEW, submitted 2026-12-05T09:30:00Z", text
        )

    def test_a_draft_is_shown_even_beside_an_older_dated_one(self):
        """Review M1: a draft has no submittedDate; it must not be hidden."""
        for order in (1, -1):
            with self.subTest(order=order):
                table = on_sale_with_update_in_review()
                table[SUBMISSIONS]["data"] = [
                    submission("rs-1", "IOS", "COMPLETE", "2026-12-05T09:30:00Z"),
                    submission("rs-2", "IOS", "READY_FOR_REVIEW", None),
                ][::order]
                code, doc, text = status(table)
                self.assertEqual(
                    doc["result"]["review_submissions"],
                    [{"platform": "IOS", "state": "READY_FOR_REVIEW", "submitted": None}],
                )
                self.assertIn("IOS review submission READY_FOR_REVIEW, not submitted", text)

    def test_with_none_open_the_newest_complete_one_in_any_order(self):
        for order in (1, -1):
            with self.subTest(order=order):
                table = on_sale_with_update_in_review()
                table[SUBMISSIONS]["data"] = [
                    submission("rs-2", "IOS", "COMPLETE", "2026-12-05T09:30:00Z"),
                    submission("rs-1", "IOS", "COMPLETE", "2026-11-01T10:00:00Z"),
                ][::order]
                code, doc, text = status(table)
                self.assertEqual(
                    [s["submitted"] for s in doc["result"]["review_submissions"]],
                    ["2026-12-05T09:30:00Z"],
                )

    def test_a_submission_line_does_not_claim_the_version_is_in_review(self):
        """Review L6: a submission may hold in-app purchases only."""
        code, doc, text = status(on_sale_with_update_in_review())
        self.assertIn("(may cover in-app purchases only; the version's state is above)", text)

    def test_the_newer_state_field_wins_when_apple_sends_it(self):
        """Review M2: appVersionState replaces the deprecated appStoreState."""
        table = on_sale_with_update_in_review()
        for v, new in zip(table[VERSIONS]["data"], ("REPLACED_WITH_NEW_VERSION",
                          "READY_FOR_DISTRIBUTION", "WAITING_FOR_REVIEW")):  # fmt: skip
            v["attributes"]["appVersionState"] = new
        table[VERSIONS]["data"][0]["attributes"]["appStoreState"] = "READY_FOR_SALE"
        code, doc, text = status(table)
        found = [(v["version"], v["state"], v["live"]) for v in doc["result"]["versions"]]
        self.assertEqual(found, [("1.0", "READY_FOR_DISTRIBUTION", True),
                                 ("1.1", "WAITING_FOR_REVIEW", False)])  # fmt: skip

    def test_a_preorder_ready_for_sale_is_live(self):
        table = on_sale_with_update_in_review()
        table[VERSIONS]["data"][1]["attributes"]["appStoreState"] = "PREORDER_READY_FOR_SALE"
        code, doc, text = status(table)
        self.assertTrue(doc["result"]["versions"][0]["live"])

    def test_review_submissions_are_read_for_this_app_only(self):
        api = FakeAPI(on_sale_with_update_in_review())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["status", APP, "--live", "--json"], api=api)
        # Apple requires the filter; without it the read is refused (400).
        self.assertEqual(api.params[SUBMISSIONS], {"filter[app]": APP})

    def test_a_version_with_no_build_says_so(self):
        table = on_sale_with_update_in_review()
        del table["/v1/appStoreVersions/v-11/build"]  # the fake answers a 404 as data None
        code, doc, text = status(table)
        self.assertEqual(code, 0, doc)
        self.assertIsNone(doc["result"]["versions"][1]["build"])
        self.assertIn("IOS 1.1  WAITING_FOR_REVIEW  no build", text)

    def test_a_platform_typo_is_usage(self):
        """Review L3."""
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(
                ["status", APP, "--platform", "MACOS", "--live", "--json"], api=FakeAPI({})
            )
        self.assertEqual(code, 2)

    def test_platform_narrows(self):
        table = on_sale_with_update_in_review()
        table[VERSIONS]["data"].append(version("v-mac", platform="MAC_OS", string="2.0"))
        table["/v1/appStoreVersions/v-mac/build"] = {"data": None}
        code, doc, text = status(table, "--platform", "MAC_OS")
        self.assertEqual([v["version"] for v in doc["result"]["versions"]], ["2.0"])
        self.assertEqual(doc["result"]["review_submissions"], [])


class DryRunAndIds(Case):
    def test_a_dry_run_reads_nothing_and_never_exits_0(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["status", APP, "--json"])  # no key, no settings
        doc = json.loads(out.getvalue())
        self.assertEqual(code, 4, doc)
        self.assertEqual(doc["error"]["code"], "cannot_tell")
        self.assertEqual(doc["result"]["versions"], [])
        self.assertEqual(doc["result"]["plan"][0]["path"], VERSIONS)

    def test_an_app_id_that_is_not_digits_is_usage(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["status", "1/builds", "--live", "--json"], api=FakeAPI({}))
        self.assertEqual(code, 2)

    def test_an_id_in_apples_answer_that_is_not_one_segment_is_refused(self):
        table = on_sale_with_update_in_review()
        table[VERSIONS]["data"][1]["id"] = "v-10/build"
        code, doc, _ = status(table)
        self.assertEqual(code, 1)
        self.assertEqual(doc["error"]["code"], "path_refused")


if __name__ == "__main__":
    unittest.main()
