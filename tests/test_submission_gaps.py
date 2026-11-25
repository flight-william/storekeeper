"""Each gap App Review would refuse, one at a time, for storekeeper
check-submission: that row is false, its detail says why, and the exit is 1.

python3 -I tests/test_submission_gaps.py
"""

from __future__ import annotations

import copy
import importlib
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


class EachGap(Case):
    """Each gap App Review would refuse: that row is false, detail says why, exit 1."""

    def gap(self, change, check_name: str, detail: str):
        table = complete()
        change(table)
        code, doc = check(table)
        self.assertEqual(code, 1, doc)
        self.assertEqual(doc["error"]["code"], "submission_incomplete")
        self.assertFalse(doc["result"]["ready"])
        self.assertIs(rows(doc)[check_name]["ok"], False, rows(doc)[check_name])
        self.assertIn(detail, rows(doc)[check_name]["detail"])
        self.assertIn(check_name, doc["error"]["message"])
        others = [r for r in doc["result"]["rows"] if r["check"] != check_name and not r["ok"]]
        return others

    def test_no_build_attached(self):
        others = self.gap(lambda t: t.pop(f"{V}/build"), "IOS 1.0 build attached and VALID",
                          "no build attached")  # fmt: skip
        self.assertEqual([r["check"] for r in others], ["IOS 1.0 encryption declared on the build"])

    def test_a_build_still_processing(self):
        def change(t):
            attrs(t, f"{V}/build")["processingState"] = "PROCESSING"

        self.gap(change, "IOS 1.0 build attached and VALID", "build 7 PROCESSING")

    def test_an_expired_build(self):
        def change(t):
            attrs(t, f"{V}/build")["expired"] = True

        self.gap(change, "IOS 1.0 build attached and VALID", "expired")

    def test_encryption_not_declared(self):
        def change(t):
            attrs(t, f"{V}/build")["usesNonExemptEncryption"] = None

        self.gap(change, "IOS 1.0 encryption declared on the build", "None")

    def test_no_copyright(self):
        def change(t):
            t[VERSIONS]["data"][0]["attributes"]["copyright"] = " "

        self.gap(change, "IOS 1.0 copyright", "none")

    def test_no_localization(self):
        def change(t):
            t[f"{V}/appStoreVersionLocalizations"] = {"data": []}

        self.gap(change, "IOS 1.0 has localizations", "none")

    def test_listing_text_missing(self):
        def change(t):
            attrs(t, f"{V}/appStoreVersionLocalizations")["keywords"] = "  "
            attrs(t, f"{V}/appStoreVersionLocalizations")["supportUrl"] = None

        self.gap(change, "IOS 1.0 en-US listing text", "missing keywords, supportUrl")

    def test_whats_new_missing_on_an_update(self):
        def change(t):
            attrs(t, f"{V}/appStoreVersionLocalizations")["whatsNew"] = ""

        self.gap(change, "IOS 1.0 en-US listing text", "missing whatsNew")

    def test_every_released_state_makes_an_update(self):
        """Re-review: each released state, not only READY_FOR_SALE."""
        for state in ("READY_FOR_SALE", "READY_FOR_DISTRIBUTION", "REPLACED_WITH_NEW_VERSION",
                      "REMOVED_FROM_SALE", "DEVELOPER_REMOVED_FROM_SALE"):  # fmt: skip
            with self.subTest(state=state):

                def change(t, state=state):
                    t[VERSIONS]["data"][1]["attributes"]["appStoreState"] = state
                    attrs(t, f"{V}/appStoreVersionLocalizations")["whatsNew"] = ""

                self.gap(change, "IOS 1.0 en-US listing text", "missing whatsNew")

    def test_a_first_version_needs_no_whats_new(self):
        table = complete()
        attrs(table, f"{V}/appStoreVersionLocalizations")["whatsNew"] = None
        table[VERSIONS]["data"].pop()  # no 0.9 on sale: this is the first version
        code, doc = check(table)
        self.assertEqual(code, 0, doc)

    def test_a_screenshot_not_delivered(self):
        def change(t):
            shot = t["/v1/appScreenshotSets/set-67/appScreenshots"]["data"][0]
            shot["attributes"]["assetDeliveryState"]["state"] = "UPLOAD_COMPLETE"

        self.gap(change, "IOS 1.0 en-US screenshots delivered", "0/1 delivered")

    def set_type(self, t, display):
        t[LOC]["data"][0]["attributes"]["screenshotDisplayType"] = display

    def test_only_ipad_screenshots_on_an_iphone_version(self):
        self.gap(lambda t: self.set_type(t, "APP_IPAD_PRO_3GEN_129"),
                 "IOS 1.0 en-US screenshots delivered",
                 "no APP_IPHONE_67 or APP_IPHONE_65 set")  # fmt: skip

    def test_the_six_and_a_half_inch_set_is_enough(self):
        table = complete()
        self.set_type(table, "APP_IPHONE_65")
        self.assertEqual(check(table)[0], 0)

    def test_a_mac_version_needs_a_desktop_set(self):
        table = complete()
        table[VERSIONS]["data"][0]["attributes"]["platform"] = "MAC_OS"
        table[VERSIONS]["data"][1]["attributes"]["platform"] = "MAC_OS"
        self.assertEqual(check(table)[0], 1)  # an iPhone set on a Mac version
        self.set_type(table, "APP_DESKTOP")
        self.assertEqual(check(table)[0], 0)

    def test_an_empty_iphone_set_beside_a_full_ipad_set(self):
        """Re-review H1: the required set must itself hold a delivered shot."""

        def change(t):
            t[LOC]["data"].append(
                {"type": "appScreenshotSets", "id": "set-ipad",
                 "attributes": {"screenshotDisplayType": "APP_IPAD_PRO_3GEN_129"}}
            )  # fmt: skip
            t["/v1/appScreenshotSets/set-ipad/appScreenshots"] = copy.deepcopy(
                t["/v1/appScreenshotSets/set-67/appScreenshots"]
            )
            t["/v1/appScreenshotSets/set-67/appScreenshots"] = {"data": []}

        self.gap(change, "IOS 1.0 en-US screenshots delivered",
                 "no APP_IPHONE_67 or APP_IPHONE_65 set with a screenshot")  # fmt: skip

    def test_no_screenshots(self):
        self.gap(lambda t: t.update({LOC: {"data": []}}),
                 "IOS 1.0 en-US screenshots delivered", "0/0 delivered")  # fmt: skip

    def test_no_review_information(self):
        self.gap(lambda t: t.pop(f"{V}/appStoreReviewDetail"),
                 "IOS 1.0 review details", "no App Review information")  # fmt: skip

    def test_review_contact_missing(self):
        def change(t):
            attrs(t, f"{V}/appStoreReviewDetail")["contactPhone"] = ""

        self.gap(change, "IOS 1.0 review details", "missing contactPhone")

    def test_a_demo_account_required_but_not_given(self):
        def change(t):
            attrs(t, f"{V}/appStoreReviewDetail").update(
                demoAccountRequired=True, demoAccountName="demo"
            )

        self.gap(change, "IOS 1.0 review details", "missing demoAccountPassword")

    def test_review_notes_too_long(self):
        def change(t):
            attrs(t, f"{V}/appStoreReviewDetail")["notes"] = "x" * 4001

        self.gap(change, "IOS 1.0 review details", "notes 4001 characters, over 4000")

    def test_no_primary_category(self):
        self.gap(lambda t: t.pop("/v1/appInfos/info-1/primaryCategory"),
                 "primary category set", "none")  # fmt: skip

    def test_privacy_policy_url_missing(self):
        def change(t):
            locs = t["/v1/appInfos/info-1/appInfoLocalizations"]["data"]
            locs.append(copy.deepcopy(locs[0]))
            locs[1]["attributes"].update(locale="ja", privacyPolicyUrl=None)

        self.gap(change, "privacy policy URL in every language", "missing ja")

    def test_no_app_info_localization(self):
        self.gap(lambda t: t.update({"/v1/appInfos/info-1/appInfoLocalizations": {"data": []}}),
                 "privacy policy URL in every language", "no app info localization")  # fmt: skip

    def test_an_age_rating_question_unanswered(self):
        def change(t):
            attrs(t, "/v1/appInfos/info-1/ageRatingDeclaration")["lootBox"] = None

        self.gap(change, "age rating answered", "missing lootBox")

    def test_no_age_rating_declaration(self):
        self.gap(lambda t: t.pop("/v1/appInfos/info-1/ageRatingDeclaration"),
                 "age rating answered", "no declaration")  # fmt: skip

    def test_content_rights_not_declared(self):
        def change(t):
            attrs(t, f"/v1/apps/{APP}")["contentRightsDeclaration"] = None

        self.gap(change, "content rights declared", "None")

    def test_no_price(self):
        self.gap(lambda t: t.pop(f"/v1/apps/{APP}/appPriceSchedule"), "a price is set", "none")

    def test_a_schedule_with_no_current_price(self):
        def change(t):
            t["/v1/appPriceSchedules/1000000001/manualPrices"]["data"].pop()  # only the ended one

        self.gap(change, "a price is set", "no current price")

    def test_no_territory(self):
        def change(t):
            for ta in t["/v2/appAvailabilities/avail-1/territoryAvailabilities"]["data"]:
                ta["attributes"]["available"] = False

        self.gap(change, "available in at least one territory", "0 territories")

    def test_no_availability(self):
        self.gap(lambda t: t.pop(f"/v1/apps/{APP}/appAvailabilityV2"),
                 "available in at least one territory", "no availability set")  # fmt: skip


if __name__ == "__main__":
    unittest.main()
