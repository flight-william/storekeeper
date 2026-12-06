"""The token's renewal and the keychain's idle lock must not collide.

Each renewal reads the key from the keychain. The README sets the keychain to
lock after an idle timeout; a renewal that comes later than that after the last
read finds it locked (keychain_locked, exit 3) and leaves a long run half done.
The longest gap between two reads is the renewal age plus the longest pause
between two requests (wait-build's --every at most), so that sum must stay
under the README's timeout, with room to spare.

python3 -I tests/test_token_timing.py
"""

from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE), str(HERE.parent / "testkit")]
client_mod = importlib.import_module("storekeeper.client")
wait_build = importlib.import_module("storekeeper.wait_build")
cli = importlib.import_module("storekeeper.cli")
README = HERE.parent / "README.md"
MARGIN = 60  # seconds: a slow read, a clock step


def readme_idle_lock() -> int:
    found = re.findall(r"set-keychain-settings -l -u -t ([0-9]+)", README.read_text())
    assert len(found) == 1, found
    return int(found[0])


class Timing(unittest.TestCase):
    def test_renewal_plus_the_longest_pause_stays_under_the_idle_lock(self):
        gap = client_mod.TOKEN_REFRESH_AFTER + wait_build.EVERY_MAX
        self.assertLess(gap + MARGIN, readme_idle_lock())

    def test_the_token_outlives_its_renewal(self):
        """A renewed token is still valid when the next renewal is due."""
        claims = importlib.import_module("storekeeper.jwt").jwt_claims("issuer", 0)
        self.assertGreater(claims["exp"] - claims["iat"], client_mod.TOKEN_REFRESH_AFTER)

    def test_wait_build_refuses_a_pause_longer_than_the_most(self):
        argv = ["wait-build", "1", "--build", "2", "--version", "1.0", "--platform", "IOS",
                "--every", str(wait_build.EVERY_MAX + 1), "--json"]  # fmt: skip
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(argv), 2)


if __name__ == "__main__":
    unittest.main()
