"""`storekeeper wait-build`: wait until Apple has processed an uploaded build.

    storekeeper wait-build APP_ID --build NUMBER [--platform P]
                           [--timeout SECONDS] [--every SECONDS] [--live] [--json]

Read only: it reads the app's builds with that build number every --every
seconds (default 30) for at most --timeout seconds (default 1800). A build not
listed yet (just uploaded) is waited for like one still processing.

Exit 0: the build is VALID and not expired. Exit 1 (build_not_valid): Apple
reports it FAILED or INVALID, or it has expired. Exit 4 (cannot_tell): not
processed in time, two builds share the number (narrow with --platform), or a
dry run, which reads nothing.
"""

from __future__ import annotations

import re
import sys
import time

from . import client as client_mod
from .errors import ASCError
from .jsonapi import app_id, attr
from .output import Outcome, Parser, failure, from_error, run, with_json

BAD_STATES = ("FAILED", "INVALID")
WAIT_FIX = "run it again later; look at the build in App Store Connect if it stays processing"


def _number(text: str) -> str:
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", text):
        raise ValueError(text)
    return text


_number.__name__ = "build number (digits and dots)"


def parser() -> Parser:
    p = Parser(prog="storekeeper wait-build", description="Wait until a build is processed.")
    p.add_argument("app", type=app_id, help="the app's App Store Connect id (digits)")
    p.add_argument("--build", type=_number, required=True, help="the build number, e.g. 29")
    p.add_argument("--platform", type=str.upper, help="only this platform: IOS, MAC_OS, ...")
    p.add_argument("--timeout", type=int, default=1800, help="give up after this many seconds")
    p.add_argument("--every", type=int, default=30, help="seconds between reads")
    p.add_argument("--live", action="store_true", help="read App Store Connect (default: dry run)")
    return with_json(p)


def _shown(b: dict) -> dict:
    return {n: attr(b, n) for n in ("version", "processingState", "expired")}


def _query(args) -> dict:
    query = {"filter[app]": args.app, "filter[version]": args.build}
    if args.platform:
        query["filter[preReleaseVersion.platform]"] = args.platform
    return query


def _verdict(args, found: list, result: dict, at_deadline: bool) -> Outcome | None:
    """The outcome once one can be told, else None (keep waiting)."""
    if len(found) > 1:
        message = f"{len(found)} builds have the number {args.build}"
        return failure("cannot_tell", message, "narrow it with --platform", result)
    b = result["build"] = _shown(found[0]) if found else None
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
            found = api.get_all("/v1/builds", _query(args))
            if found is None:
                result["plan"] = api.plan
                message = "dry run: nothing read, so the build's state cannot be told"
                fix = "show the plan; with the owner's word, run it again with --live"
                return failure("cannot_tell", message, fix, result)
            at_deadline = clock() - start + args.every > args.timeout
            outcome = _verdict(args, found, result, at_deadline)
            if outcome:
                return outcome
            sleep(args.every)
    except ASCError as err:
        return from_error(err, result)


def main(argv, api=None, sleep=time.sleep, clock=time.monotonic) -> int:
    return run("wait-build", parser(), list(argv), lambda args: wait(args, api, sleep, clock))
