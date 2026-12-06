"""Tests for what check-submission asks a person to look at before submitting:
things that are not wrong in themselves but often are (screenshots copied
forward unchanged, a newer build than the attached one, a description over
4000 bytes). They never change `ready`; they are listed in `look_at`.

From the first live run against a real app (2026-12-07): a locale's screenshots were the
previous version's set, copied forward, and passed; the attached build was not
the newest.

python3 -I tests/test_submission_look.py
"""

from __future__ import annotations

import contextlib
import importlib
import io
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE), str(HERE.parent / "testkit")]
cli = importlib.import_module("storekeeper.cli")
fake = importlib.import_module("submission_fake")
APP, Case, FakeAPI, attrs, check, complete, rows = (
    fake.APP, fake.Case, fake.FakeAPI, fake.attrs, fake.check, fake.complete, fake.rows,
)  # fmt: skip
OLD_SHOTS = "/v1/appScreenshotSets/set-old-67/appScreenshots"
NEW_SHOTS = "/v1/appScreenshotSets/set-67/appScreenshots"
LOCS = "/v1/appStoreVersions/v-ios/appStoreVersionLocalizations"


def build(number, state="VALID", expired=False):
    attributes = {"version": number, "processingState": state, "expired": expired}
    return {"type": "builds", "id": f"b-{number}", "attributes": attributes}


class NothingToLookAt(Case):
    def test_a_complete_app_has_nothing_to_look_at(self):
        code, doc = check(complete())
        self.assertEqual(code, 0, doc)
        self.assertEqual(doc["result"]["look_at"], [])


class CopiedForward(Case):
    def test_screenshots_identical_to_the_live_versions_are_named(self):
        table = complete()
        attrs(table, OLD_SHOTS)["sourceFileChecksum"] = attrs(table, NEW_SHOTS)[
            "sourceFileChecksum"
        ]
        code, doc = check(table)
        self.assertEqual(code, 0, doc)  # not wrong in itself: an update may keep them
        self.assertTrue(doc["result"]["ready"])
        self.assertEqual(
            doc["result"]["look_at"],
            ["IOS 1.0 en-US APP_IPHONE_67 screenshots are the same files as IOS 0.9's"
             " (copied forward): confirm they are meant to stay"],
        )  # fmt: skip

    def test_and_the_text_says_so(self):
        table = complete()
        attrs(table, OLD_SHOTS)["sourceFileChecksum"] = attrs(table, NEW_SHOTS)[
            "sourceFileChecksum"
        ]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            cli.main(["check-submission", APP, "--live"], api=FakeAPI(table))
        self.assertIn("look at before you submit: IOS 1.0 en-US APP_IPHONE_67", out.getvalue())

    def test_files_without_a_checksum_are_never_called_the_same(self):
        """Review 0.2.0-tail L3: a null checksum (an upload still processing) must not
        let two sets match on file names alone."""
        table = complete()
        attrs(table, OLD_SHOTS)["sourceFileChecksum"] = None
        attrs(table, NEW_SHOTS)["sourceFileChecksum"] = None
        code, doc = check(table)
        self.assertEqual(doc["result"]["look_at"], [])

    def test_a_changed_file_is_not_named(self):
        """The fixture's live version has a different checksum: nothing to say."""
        code, doc = check(complete())
        self.assertEqual(doc["result"]["look_at"], [])


class NewerBuild(Case):
    def test_a_newer_valid_build_for_this_version_is_named(self):
        table = complete()
        table["/v1/builds"]["data"].append(build("8"))
        code, doc = check(table)
        self.assertEqual(code, 0, doc)
        self.assertEqual(
            doc["result"]["look_at"],
            ["IOS 1.0: build 8 (VALID) is newer than the attached build 7: confirm 7 is the one"
             " to submit"],
        )  # fmt: skip

    def test_builds_are_compared_as_numbers_not_text(self):
        table = complete()
        table["/v1/builds"]["data"].append(build("10"))  # "10" < "7" as text
        code, doc = check(table)
        self.assertEqual(len(doc["result"]["look_at"]), 1, doc["result"]["look_at"])

    def test_build_numbers_that_do_not_parse_are_not_compared(self):
        """Review 0.2.0-tail M2: "7b" is not older than every number."""
        table = complete()
        attrs(table, "/v1/appStoreVersions/v-ios/build")["version"] = "7b"
        table["/v1/builds"]["data"].append(build("5"))
        code, doc = check(table)
        self.assertEqual(doc["result"]["look_at"], [])

    def test_a_newer_build_that_cannot_be_submitted_is_not_named(self):
        for newer in (build("8", "PROCESSING"), build("8", "FAILED"), build("8", expired=True)):
            with self.subTest(newer=newer["attributes"]):
                table = complete()
                table["/v1/builds"]["data"].append(newer)
                code, doc = check(table)
                self.assertEqual(doc["result"]["look_at"], [])

    def test_the_builds_read_is_this_version_and_platform_only(self):
        api = FakeAPI(complete())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["check-submission", APP, "--live", "--json"], api=api)
        self.assertEqual(
            api.params["/v1/builds"],
            {"filter[app]": APP, "filter[preReleaseVersion.version]": "1.0",
             "filter[preReleaseVersion.platform]": "IOS"},
        )  # fmt: skip


class ListingText(Case):
    def test_the_listing_row_gives_lengths(self):
        code, doc = check(complete())
        detail = rows(doc)["IOS 1.0 en-US listing text"]["detail"]
        self.assertEqual(detail, "description 14, keywords 11, supportUrl set, whatsNew 14")

    def test_a_description_over_4000_bytes_is_named_but_not_refused(self):
        table = complete()
        attrs(table, LOCS)["description"] = "安" * 1500  # 1500 characters, 4500 bytes
        code, doc = check(table)
        self.assertEqual(code, 0, doc)
        self.assertEqual(
            doc["result"]["look_at"],
            ["IOS 1.0 en-US description is 4500 bytes in 1500 characters: Apple's limit is"
             " 4000 characters; confirm Apple accepts it"],
        )  # fmt: skip


class AgeRating(Case):
    def test_missing_answers_say_where_to_answer_them(self):
        table = complete()
        attrs(table, "/v1/appInfos/info-1/ageRatingDeclaration")["sharedLocation"] = None
        code, doc = check(table)
        self.assertEqual(
            rows(doc)["age rating answered"]["detail"],
            "missing sharedLocation: answer it in App Store Connect's age rating questionnaire"
            " (Apple adds questions from time to time)",
        )


if __name__ == "__main__":
    unittest.main()
