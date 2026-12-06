"""`storekeeper status`: where each version of an app stands, read from Apple.

    storekeeper status APP_ID [--platform P] [--live] [--json]

Read only: GETs and nothing else. A dry run unless --live: it reads no key,
opens no socket, reports the first request it would send, and exits 4
(cannot_tell), never 0, because nothing was read. Live, it reports one line per
current version (every version but those REPLACED_WITH_NEW_VERSION): platform,
version string, state, whether it is live on the store, and the build attached
to it; then the latest review submission per platform. Exit 0 whatever the
states are: it reports, it does not judge (check-submission judges).
"""

from __future__ import annotations

import sys

from . import client as client_mod
from .errors import ASCError
from .jsonapi import attr
from .output import Outcome, Parser, failure, from_error, run, with_json
from .submission import _app_id, _id

# A version in one of these states is the one customers download.
LIVE_STATES = ("READY_FOR_SALE", "READY_FOR_DISTRIBUTION")
REPLACED = "REPLACED_WITH_NEW_VERSION"


def parser() -> Parser:
    p = Parser(prog="storekeeper status", description="Report where each version of an app stands.")
    p.add_argument("app", type=_app_id, help="the app's App Store Connect id (digits)")
    p.add_argument("--platform", type=str.upper, help="only this platform: IOS, MAC_OS, ...")
    p.add_argument("--live", action="store_true", help="read App Store Connect (default: dry run)")
    return with_json(p)


def _build(api, vid: str) -> dict | None:
    data = (api.get(f"/v1/appStoreVersions/{vid}/build", allow_404=True) or {}).get("data")
    if not data:
        return None
    return {n: attr(data, n) for n in ("version", "processingState", "expired")}


def versions(api, app: str, platform: str | None) -> list[dict] | None:
    found = api.get_all(f"/v1/apps/{app}/appStoreVersions")
    if found is None:  # a dry run
        return None
    current = [
        v for v in found
        if attr(v, "appStoreState") != REPLACED and platform in (None, attr(v, "platform"))
    ]  # fmt: skip
    return [
        {
            "platform": attr(v, "platform"),
            "version": attr(v, "versionString"),
            "state": attr(v, "appStoreState"),
            "live": attr(v, "appStoreState") in LIVE_STATES,
            "build": _build(api, _id(v)),
        }
        for v in current
    ]


def submissions(api, app: str, platform: str | None) -> list[dict]:
    found = api.get_all("/v1/reviewSubmissions", {"filter[app]": app}) or []
    latest: dict = {}
    for s in found:
        p, when = attr(s, "platform"), attr(s, "submittedDate") or ""
        if platform in (None, p) and when >= (latest.get(p, {}).get("submitted") or ""):
            latest[p] = {"platform": p, "state": attr(s, "state"), "submitted": when or None}
    return [latest[p] for p in sorted(latest, key=str)]


def _line(v: dict) -> str:
    b = v["build"]
    built = f"build {b['version']} {b['processingState']}" if b else "no build"
    built += "  EXPIRED" if b and b["expired"] else ""
    return "  ".join(
        [f"{v['platform']} {v['version']}", v["state"]] + ["live"] * v["live"] + [built]
    )


def report(args, api) -> Outcome:
    result: dict = {"live": args.live, "app": args.app, "versions": [], "review_submissions": []}
    try:
        if api is None:
            creds = client_mod.credentials_from_env() if args.live else None
            api = client_mod.Client(args.live, creds, out=lambda s: print(s, file=sys.stderr))
        found = versions(api, args.app, args.platform)
        if found is None:
            result["plan"] = api.plan
            message = "dry run: nothing read, so where the app stands cannot be told"
            fix = "show the plan; with the owner's word, run it again with --live"
            return failure("cannot_tell", message, fix, result)
        result["versions"] = found
        result["review_submissions"] = submissions(api, args.app, args.platform)
    except ASCError as err:
        return from_error(err, result)
    lines = [_line(v) for v in found] or [f"app {args.app}: no current version"]
    lines += [
        f"{s['platform']} review submission {s['state']}, submitted {s['submitted']}"
        for s in result["review_submissions"]
    ]
    return Outcome(result=result, lines=lines)


def main(argv, api=None) -> int:
    return run("status", parser(), list(argv), lambda args: report(args, api))
