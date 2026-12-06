"""The token's renewal and the keychain's idle lock must not collide.

Each renewal reads the key from the keychain. The README sets the keychain to
lock after an idle timeout; a renewal that comes later than that after the last
read finds it locked (keychain_locked, exit 3) and leaves a long run half done.
The longest gap between two reads is the renewal age plus the longest pause
between two requests (wait-build's --every at most) plus one request (MARGIN),
so that sum must stay under the README's timeout. A second guard covers any
caller this sum does not foresee: a renewal that finds the keychain locked
keeps the current token while it still has a minute of life.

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
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE), str(HERE.parent / "testkit")]
client_mod = importlib.import_module("storekeeper.client")
wait_build = importlib.import_module("storekeeper.wait_build")
cli = importlib.import_module("storekeeper.cli")
README = HERE.parent / "README.md"
MARGIN = 60  # seconds: one request (the client's socket timeout)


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


class LockedAtRenewal(unittest.TestCase):
    """Review M2 (bc33c71): a caller pausing longer than foreseen must not stop
    while its token is still good; the key is never read from a locked keychain."""

    def client(self):
        clock = [0.0]
        creds = client_mod.Credentials("KEYID00001", "issuer", "/nowhere.keychain-db")

        def tick():
            return clock[0]

        c = client_mod.Client(True, creds, out=lambda s: None, clocks=(tick, tick))
        return c, clock

    def test_a_locked_keychain_at_renewal_keeps_the_token_while_it_lives(self):
        c, clock = self.client()
        locked = client_mod.ASCError("locked", code="keychain_locked", fix="unlock")
        with mock.patch.object(client_mod, "make_token", side_effect=["T1", locked, locked]):
            self.assertEqual(c._bearer(), "T1")
            clock[0] = client_mod.TOKEN_REFRESH_AFTER + 1
            self.assertEqual(c._bearer(), "T1")  # renewal refused; T1 still lives
            clock[0] = client_mod.TOKEN_LIFETIME - 59
            with self.assertRaises(client_mod.ASCError) as caught:
                c._bearer()  # under a minute of life left: stop, as before
            self.assertEqual(caught.exception.code, "keychain_locked")

    def test_other_failures_at_renewal_are_not_swallowed(self):
        c, clock = self.client()
        absent = client_mod.ASCError("absent", code="key_absent", fix="store it")
        with mock.patch.object(client_mod, "make_token", side_effect=["T1", absent]):
            c._bearer()
            clock[0] = client_mod.TOKEN_REFRESH_AFTER + 1
            with self.assertRaises(client_mod.ASCError):
                c._bearer()

    def test_token_age_is_measured_on_the_clock_given(self):
        """Review L1: a monotonic clock; a wall-clock step back cannot delay renewal."""
        c, clock = self.client()
        with mock.patch.object(client_mod, "make_token", side_effect=["T1", "T2"]):
            c._bearer()
            clock[0] = client_mod.TOKEN_REFRESH_AFTER + 1
            self.assertEqual(c._bearer(), "T2")


class MacSleep(unittest.TestCase):
    """Review 0.2.0-tail M1: on macOS time.monotonic is mach_absolute_time(), which
    stops while the Mac sleeps, but the token's exp is wall time. A token's age is
    the larger of the two clocks', so neither a sleep nor a wall step back makes
    an old token look young."""

    def client(self):
        mono, wall = [0.0], [0.0]
        creds = client_mod.Credentials("KEYID00001", "issuer", "/nowhere.keychain-db")
        clocks = (lambda: mono[0], lambda: wall[0])
        return client_mod.Client(True, creds, out=lambda s: None, clocks=clocks), mono, wall

    def test_a_sleep_longer_than_the_renewal_age_renews_the_token(self):
        c, mono, wall = self.client()
        with mock.patch.object(client_mod, "make_token", side_effect=["T1", "T2"]):
            c._bearer()
            wall[0] = 30 * 60  # the lid closed for 30 minutes; monotonic did not move
            self.assertEqual(c._bearer(), "T2")

    def test_a_locked_keychain_after_a_long_sleep_does_not_hold_an_expired_token(self):
        c, mono, wall = self.client()
        locked = client_mod.ASCError("locked", code="keychain_locked", fix="unlock")
        with mock.patch.object(client_mod, "make_token", side_effect=["T1", locked]):
            c._bearer()
            wall[0] = client_mod.TOKEN_LIFETIME + 1
            with self.assertRaises(client_mod.ASCError):
                c._bearer()

    def test_a_wall_clock_step_back_still_renews_on_time(self):
        c, mono, wall = self.client()
        with mock.patch.object(client_mod, "make_token", side_effect=["T1", "T2"]):
            c._bearer()
            mono[0], wall[0] = client_mod.TOKEN_REFRESH_AFTER + 1, -3600
            self.assertEqual(c._bearer(), "T2")


if __name__ == "__main__":
    unittest.main()
