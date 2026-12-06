"""The fake Apple and the complete app the submission tests share.

FakeAPI answers each GET from a table of path -> JSON:API answer, in the shapes
App Store Connect returns (ids and texts invented). A path the table does not
hold fails the test, so every read the check makes is named in the test. No test
opens a socket or reads a key: Case blocks the network in every test.
"""

from __future__ import annotations

import contextlib
import copy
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
guards = importlib.import_module("no_network")

APP = "1000000001"
COMPLETE = HERE / "fixtures" / "submission-complete.json"
VERSIONS = f"/v1/apps/{APP}/appStoreVersions"


class FakeAPI:
    """get/get_all from a table; a path not in it is a test failure. allow_404
    on a missing path answers {"data": None}, as the client does on a 404."""

    def __init__(self, table: dict):
        self.table = table
        self.asked: list[str] = []
        self.params: dict = {}  # path -> the query it was last read with
        self.last_included: list = []
        self.plan: list = []

    def get(self, path, params=None, allow_404=False):
        self.asked.append(path)
        self.params[path] = params
        if path in self.table:
            return copy.deepcopy(self.table[path])
        if allow_404:
            return {"data": None}
        raise AssertionError(f"the check read {path}, which this test does not answer")

    def get_all(self, path, params=None):
        page = self.get(path, params)
        self.last_included = list(page.get("included") or [])
        return list(page.get("data") or [])


def version(vid="v-ios", state="PREPARE_FOR_SUBMISSION", platform="IOS", string="1.0"):
    return {
        "type": "appStoreVersions",
        "id": vid,
        "attributes": {"platform": platform, "versionString": string, "appStoreState": state},
    }


def complete() -> dict:
    """An app whose iPhone version 1.0 has everything App Review needs (ids, texts
    and the review contact invented), plus a 0.9 already on sale, which is not checked."""
    return json.loads(COMPLETE.read_text())


def check(table: dict, *extra: str) -> tuple[int, dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(["check-submission", APP, "--live", "--json", *extra], api=FakeAPI(table))
    return code, json.loads(out.getvalue())


def rows(doc: dict) -> dict:
    return {r["check"]: r for r in doc["result"]["rows"]}


class Case(unittest.TestCase):
    def setUp(self):
        guards.block_network(self)


def attrs(table: dict, path: str) -> dict:
    data = table[path]["data"]
    return (data[0] if isinstance(data, list) else data)["attributes"]


V = "/v1/appStoreVersions/v-ios"
LOC = "/v1/appStoreVersionLocalizations/loc-en/appScreenshotSets"
