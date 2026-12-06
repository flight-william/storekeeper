"""`storekeeper wait-build`: wait until Apple has processed an uploaded build.

    storekeeper wait-build APP_ID --build NUMBER --version TRAIN --platform P
                           [--timeout SECONDS] [--every SECONDS] [--live] [--json]

Read only: it reads the app's build with that number, train (the version
string, e.g. 1.5) and platform every --every seconds (default 30, 5 to 180)
for at most --timeout seconds (default 1800). A number can repeat across trains
and platforms; all three name one build, so an older build never answers for
the new one. A build not listed yet (just uploaded) is waited for, and so is a
read that got no response.

Exit 0: the build is VALID and not expired. Exit 1 (build_not_valid): Apple
reports it FAILED or INVALID, or it has expired. Exit 4: not processed in time
(cannot_tell), still no response at the deadline (no_response), Apple listed
two builds for one number, train and platform (cannot_tell), or a dry run,
which reads nothing. One read can take a while (the client retries), so the
wall time can pass --timeout by one read.
"""

from __future__ import annotations

import re
import sys
import time

from . import client as client_mod
from .errors import ASCError
from .jsonapi import app_id, build_summary, platform
from .output import Outcome, Parser, dry_run, failure, from_error, run, with_json

READS = (
    "GET /v1/builds?filter[app]={app}&filter[version]={build}"
    "&filter[preReleaseVersion.version]={train}&filter[preReleaseVersion.platform]={platform},"
    " every --every seconds",
)
BAD_STATES = ("FAILED", "INVALID")
WAIT_FIX = "run it again later; look at the build in App Store Connect if it stays processing"


def _dotted(text: str) -> str:
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", text):
        raise ValueError(text)
    return text


_dotted.__name__ = "digits and dots"


# The longest pause between reads: with the token's renewal age it must stay
# under the keychain's idle lock (tests/test_token_timing.py).
EVERY_MAX = 180


def _between(low: int, high: int | None = None):
    def check(text: str) -> int:
        if not re.fullmatch(r"[0-9]+", text) or not low <= int(text) <= (high or int(text)):
            raise ValueError(text)
        return int(text)

    check.__name__ = f"whole number from {low}" + (f" to {high}" if high else "")
    return check


def parser() -> Parser:
    p = Parser(prog="storekeeper wait-build", description="Wait until a build is processed.")
    p.add_argument("app", type=app_id, help="the app's App Store Connect id (digits)")
    p.add_argument("--build", type=_dotted, required=True, help="the build number, e.g. 29")
    p.add_argument("--version", type=_dotted, required=True, help="the train, e.g. 1.5")
    p.add_argument("--platform", type=platform, required=True, help="IOS, MAC_OS, TV_OS, VISION_OS")
    p.add_argument("--timeout", type=_between(1), default=1800, help="give up after this many s")
    p.add_argument("--every", type=_between(5, EVERY_MAX), default=30, help="seconds between reads")
    p.add_argument("--live", action="store_true", help="read App Store Connect (default: dry run)")
    return with_json(p)


def _query(args) -> dict:
    return {
        "filter[app]": args.app,
        "filter[version]": args.build,
        "filter[preReleaseVersion.version]": args.version,
        "filter[preReleaseVersion.platform]": args.platform,
    }


def _verdict(args, found: list, result: dict, at_deadline: bool) -> Outcome | None:
    """The outcome once one can be told, else None (keep waiting)."""
    if len(found) > 1:
        message = (
            f"Apple listed {len(found)} builds as {args.platform} {args.version} ({args.build})"
        )
        fix = "look at the builds in App Store Connect; nothing was judged"
        return failure("cannot_tell", message, fix, result)
    b = result["build"] = build_summary(found[0]) if found else None
    if b and (b["processingState"] in BAD_STATES or b["expired"]):
        state = "expired" if b["expired"] else b["processingState"]
        message = f"build {args.build} is {state}"
        fix = "upload a new build; this one cannot be submitted"
        return failure("build_not_valid", message, fix, result)
    if b and b["processingState"] == "VALID":
        return Outcome(result=result, lines=[f"build {args.build} VALID"])
    if at_deadline:
        state = b["processingState"] if b else "not listed yet"
        message = f"build {args.build} not processed after {args.timeout} s: {state}"
        return failure("cannot_tell", message, WAIT_FIX, result)
    return None


def wait(args, api, sleep, clock) -> Outcome:
    result: dict = {"live": args.live, "app": args.app, "build": None}
    try:
        if api is None:
            creds = client_mod.credentials_from_env() if args.live else None
            api = client_mod.Client(args.live, creds, out=lambda s: print(s, file=sys.stderr))
        start = clock()
        while True:
            at_deadline = clock() - start + args.every > args.timeout
            outcome = _poll(args, api, result, at_deadline)
            if outcome:
                return outcome
            sleep(args.every)
    except ASCError as err:
        return from_error(err, result)


def _poll(args, api, result: dict, at_deadline: bool) -> Outcome | None:
    """One read: the outcome once one can be told, else None. A read with no
    response is "not this time" until the deadline (review M1)."""
    try:
        found = api.get_all("/v1/builds", _query(args))
    except ASCError as err:
        if err.code != "no_response" or at_deadline:
            raise
        return None
    if found is None:
        return dry_run("the build's state", result, api.plan, READS)
    return _verdict(args, found, result, at_deadline)


def main(argv, api=None, sleep=time.sleep, clock=time.monotonic) -> int:
    return run("wait-build", parser(), list(argv), lambda args: wait(args, api, sleep, clock))
