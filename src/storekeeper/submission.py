"""`storekeeper check-submission`: is an app's version ready for App Review?

    storekeeper check-submission APP_ID [--platform P] [--version V] [--live] [--json]

Read only: it sends GETs and nothing else. A dry run unless --live, like every
command: it reads no key, opens no socket, reports the first request it would
send, and exits 4 (cannot_tell), never 0. Live, it reads each editable version of
the app (--platform and --version narrow them) and reports one row per
requirement: {"check", "ok", "detail"}.

Exit 0: every row ok; `not_checked` still lists what has no API, for a person
to look at. Exit 1 (submission_incomplete): a row is not; its detail says what
is missing. Ids go into paths only as one plain segment (path_refused). A
detail never carries a personal value (a review contact, a demo account): it
says only whether one is set.
"""

from __future__ import annotations

import sys

from . import client as client_mod
from . import submission_look as look
from .errors import ASCError
from .jsonapi import (
    LIVE_STATES,
    answer_id,
    app_id,
    attached_build,
    attr,
    editable_app_info,
    editable_versions,
    platform,
    released,
    version_state,
)
from .output import Outcome, Parser, dry_run, failure, from_error, run, with_json

# The screenshot set App Review requires, per platform: any one of these display
# types. iPad (when the app runs on it) and other platforms: see NOT_CHECKED.
REQUIRED_SETS = {"IOS": ("APP_IPHONE_67", "APP_IPHONE_65"), "MAC_OS": ("APP_DESKTOP",)}
PRIVACY_URL = "privacy policy URL in every language"
NOT_CHECKED = [
    "app privacy (no API to read it)",
    "the iPad screenshot set, when the app runs on iPad",
    "required screenshot sizes on platforms other than IOS and MAC_OS",
]
REVIEW_NOTES_MAX = 4000  # App Store Connect's limit on the review notes
LISTING_FIELDS = ("description", "keywords", "supportUrl")
CONTACT_FIELDS = ("contactFirstName", "contactLastName", "contactPhone", "contactEmail")
DEMO_FIELDS = ("demoAccountName", "demoAccountPassword")
# Age rating answers that may stay null: Made for Kids, the rating overrides, an
# optional link, Korea's GRAC number (only with a GRAC rating) and two fields Apple
# no longer returns.
AGE_RATING_OPTIONAL = (
    "kidsAgeBand",
    "ageRatingOverride",
    "ageRatingOverrideV2",
    "koreaAgeRatingOverride",
    "developerAgeRatingInfoUrl",
    "gracRatingClassificationNumber",
    "seventeenPlus",
    "gamblingAndContests",
)
READS = (
    "GET /v1/apps/{app}/appStoreVersions",
    "GET /v1/appStoreVersions/{each editable version}/build",
    "GET /v1/appStoreVersions/{each editable version, and the live one}"
    "/appStoreVersionLocalizations",
    "GET /v1/appStoreVersionLocalizations/{each localization}/appScreenshotSets",
    "GET /v1/appScreenshotSets/{each set}/appScreenshots",
    "GET /v1/appStoreVersions/{each editable version}/appStoreReviewDetail",
    "GET /v1/builds?filter[app]={app}&filter[preReleaseVersion.version]={version}"
    "&filter[preReleaseVersion.platform]={platform}",
    "GET /v1/apps/{app}/appInfos",
    "GET /v1/appInfos/{editable app info}/primaryCategory",
    "GET /v1/appInfos/{editable app info}/appInfoLocalizations",
    "GET /v1/appInfos/{editable app info}/ageRatingDeclaration",
    "GET /v1/apps/{app}?fields[apps]=contentRightsDeclaration",
    "GET /v1/apps/{app}/appPriceSchedule",
    "GET /v1/appPriceSchedules/{price schedule}/manualPrices",
    "GET /v1/apps/{app}/appAvailabilityV2",
    "GET /v2/appAvailabilities/{availability}/territoryAvailabilities",
)
FIX = "fill what each row with ok false names in App Store Connect, then check again"


def parser() -> Parser:
    p = Parser(
        prog="storekeeper check-submission",
        description="Report what an app's version still lacks before Submit for Review.",
    )
    p.add_argument("app", type=app_id, help="the app's App Store Connect id (digits)")
    p.add_argument("--platform", type=platform, help="only this platform: IOS, MAC_OS, ...")
    p.add_argument("--version", help="only this version string, e.g. 1.2")
    p.add_argument("--live", action="store_true", help="read App Store Connect (default: dry run)")
    return with_json(p)


def row(check: str, ok: bool | None, detail: str) -> dict:
    return {"check": check, "ok": ok, "detail": detail}


def _named(v: dict) -> str:
    return f"{attr(v, 'platform')} {attr(v, 'versionString')} {version_state(v)}"


def rows_for(
    api, app: str, platform: str | None = None, version: str | None = None, looks=None
) -> list[dict]:
    """The rows; what to look at is appended to `looks` when given."""
    looks = [] if looks is None else looks
    found = api.get_all(f"/v1/apps/{app}/appStoreVersions")
    if found is None:  # a dry run: what comes next depends on Apple's answer
        return []
    versions = [
        v
        for v in editable_versions(found)
        if platform in (None, attr(v, "platform")) and version in (None, attr(v, "versionString"))
    ]
    if not versions:
        named = "; ".join(sorted(_named(v) for v in found)) or "none"
        return [row("an editable version exists", False, f"versions: {named}")]
    rows = [row("an editable version exists", True, f"{len(versions)} to check")]
    for v in versions:
        same = [o for o in found if attr(o, "platform") == attr(v, "platform")]
        update = any(released(o) for o in same)
        live = next((o for o in same if version_state(o) in LIVE_STATES), None)
        rows += version_rows(api, v, update, {"app": app, "live": live, "looks": looks})
    return rows + app_rows(api, app)


def _blank(attributes: dict, names) -> list[str]:
    return [n for n in names if not str(attributes.get(n) or "").strip()]


def _data(answer) -> dict:
    return (answer or {}).get("data") or {}


def version_rows(api, v: dict, update: bool, ctx: dict) -> list[dict]:
    """ctx: "app", "live" (the version on sale on this platform, or None) and
    "looks" (what to look at is appended there)."""
    label = f"{attr(v, 'platform')} {attr(v, 'versionString')}"
    vid = answer_id(v)
    rows = []
    build = attached_build(api, vid)
    state = attr(build, "processingState") if build else None
    expired = bool(build) and attr(build, "expired") is True  # App Review takes no expired build
    detail = f"build {attr(build, 'version')} {state}" if build else "no build attached"
    detail += ", expired" if expired else ""
    ok = state == "VALID" and not expired
    rows.append(row(f"{label} build attached and VALID", ok, detail))
    encryption = attr(build, "usesNonExemptEncryption") if build else None
    rows.append(
        row(
            f"{label} encryption declared on the build",
            encryption is not None,
            f"usesNonExemptEncryption {encryption}",
        )
    )
    copyright_ = str(attr(v, "copyright") or "").strip()
    rows.append(row(f"{label} copyright", bool(copyright_), copyright_ or "none"))
    locs = api.get_all(f"/v1/appStoreVersions/{vid}/appStoreVersionLocalizations")
    names = ", ".join(sorted(str(attr(lc, "locale")) for lc in locs))
    rows.append(row(f"{label} has localizations", bool(locs), names or "none"))
    seen: dict = {}  # (locale, display type) -> the set's files
    for lc in locs:
        rows += localization_rows(api, label, lc, update, attr(v, "platform"), seen)
        ctx["looks"] += look.long_description(f"{label} {attr(lc, 'locale')}", lc)
    rows.append(review_row(api, label, vid))
    ctx["looks"] += look.copied_forward(api, label, seen, ctx["live"], screenshot_sets)
    ctx["looks"] += look.newer_build(api, ctx["app"], v, build)
    return rows


def screenshot_sets(api, lc: dict) -> list[tuple]:
    """A localization's screenshot sets: [(display type, screenshots)]."""
    return [
        (attr(st, "screenshotDisplayType"),
         api.get_all(f"/v1/appScreenshotSets/{answer_id(st)}/appScreenshots"))
        for st in api.get_all(f"/v1/appStoreVersionLocalizations/{answer_id(lc)}/appScreenshotSets")
    ]  # fmt: skip


def _listing_detail(attributes: dict, fields) -> str:
    """Lengths of the texts, "set" for a URL: "description 14, supportUrl set"."""
    shown = []
    for name in fields:
        value = str(attributes.get(name) or "")
        shown.append(f"{name} set" if name.endswith("Url") else f"{name} {len(value)}")
    return ", ".join(shown)


def localization_rows(api, label, lc: dict, update: bool, platform, seen: dict) -> list[dict]:
    name = f"{label} {attr(lc, 'locale')}"
    fields = LISTING_FIELDS + (("whatsNew",) if update else ())
    attributes = lc.get("attributes") or {}
    blank = _blank(attributes, fields)
    detail = "missing " + ", ".join(blank) if blank else _listing_detail(attributes, fields)
    rows = [row(f"{name} listing text", not blank, detail)]
    shots, filled = [], set()  # filled: display types whose set holds a shot
    for display, in_set in screenshot_sets(api, lc):
        if in_set:
            filled.add(display)
            seen[(attr(lc, "locale"), display)] = look.fingerprint(in_set)
        shots += in_set
    done = [s for s in shots if (attr(s, "assetDeliveryState") or {}).get("state") == "COMPLETE"]
    detail = f"{len(done)}/{len(shots)} delivered"
    required = REQUIRED_SETS.get(platform)
    has_set = bool(filled & set(required)) if required else bool(filled)
    if required and not has_set:
        detail += f"; no {' or '.join(required)} set with a screenshot"
    ok = has_set and bool(shots) and len(done) == len(shots)
    rows.append(row(f"{name} screenshots delivered", ok, detail))
    return rows


def review_row(api, label: str, vid: str) -> dict:
    """Names the fields that are missing, never the values that are set."""
    name = f"{label} review details"
    detail = _data(api.get(f"/v1/appStoreVersions/{vid}/appStoreReviewDetail", allow_404=True))
    if not detail:
        return row(name, False, "no App Review information")
    attributes = detail.get("attributes") or {}
    blank = _blank(attributes, CONTACT_FIELDS)
    if attributes.get("demoAccountRequired"):
        blank += _blank(attributes, DEMO_FIELDS)
    problems = ["missing " + ", ".join(blank)] if blank else []
    notes = len(attributes.get("notes") or "")
    if notes > REVIEW_NOTES_MAX:
        problems.append(f"notes {notes} characters, over {REVIEW_NOTES_MAX}")
    return row(name, not problems, "; ".join(problems) or "contact set")


def app_rows(api, app: str) -> list[dict]:
    rows = []
    info = editable_app_info(api.get_all(f"/v1/apps/{app}/appInfos"))
    if info is None:
        rows.append(row("primary category set", False, "no app info"))
        rows.append(row(PRIVACY_URL, False, "no app info"))
        rows.append(row("age rating answered", False, "no app info"))
    else:
        category = _data(api.get(f"/v1/appInfos/{answer_id(info)}/primaryCategory", allow_404=True))
        rows.append(row("primary category set", bool(category), category.get("id") or "none"))
        rows.append(privacy_url_row(api, answer_id(info)))
        rows.append(age_rating_row(api, answer_id(info)))
    record = _data(api.get(f"/v1/apps/{app}", {"fields[apps]": "contentRightsDeclaration"}))
    rights = attr(record, "contentRightsDeclaration")
    rows.append(row("content rights declared", rights is not None, str(rights)))
    rows.append(price_row(api, app))
    rows.append(territory_row(api, app))
    return rows


def privacy_url_row(api, info_id: str) -> dict:
    locs = api.get_all(f"/v1/appInfos/{info_id}/appInfoLocalizations")
    if not locs:
        return row(PRIVACY_URL, False, "no app info localization")
    missing = sorted(
        str(attr(lc, "locale"))
        for lc in locs
        if _blank(lc.get("attributes") or {}, ("privacyPolicyUrl",))
    )
    return row(
        PRIVACY_URL, not missing, "missing " + ", ".join(missing) if missing else f"{len(locs)} set"
    )


def price_row(api, app: str) -> dict:
    """A schedule exists for every app; a current manual price (no end date) is
    what says a price was chosen."""
    name = "a price is set"
    schedule = _data(api.get(f"/v1/apps/{app}/appPriceSchedule", allow_404=True))
    if not schedule:
        return row(name, False, "none")
    prices = api.get_all(
        f"/v1/appPriceSchedules/{answer_id(schedule)}/manualPrices", {"limit": "200"}
    )
    current = [p for p in prices if attr(p, "endDate") is None]
    return row(name, bool(current), "current price set" if current else "no current price")


def age_rating_row(api, info_id: str) -> dict:
    name = "age rating answered"
    answer = api.get(f"/v1/appInfos/{info_id}/ageRatingDeclaration", allow_404=True)
    answers = _data(answer).get("attributes")
    if not answers:
        return row(name, False, "no declaration")
    missing = sorted(k for k, v in answers.items() if v is None and k not in AGE_RATING_OPTIONAL)
    if not missing:
        return row(name, True, "all answered")
    them = "it" if len(missing) == 1 else "them"
    where = f"answer {them} in App Store Connect's age rating questionnaire"
    return row(
        name,
        False,
        f"missing {', '.join(missing)}: {where} (Apple adds questions from time to time)",
    )


def territory_row(api, app: str) -> dict:
    name = "available in at least one territory"
    avail = _data(api.get(f"/v1/apps/{app}/appAvailabilityV2", allow_404=True))
    if not avail:
        return row(name, False, "no availability set")
    found = api.get_all(
        f"/v2/appAvailabilities/{answer_id(avail)}/territoryAvailabilities",
        {"limit": "200"},
    )
    on = [t for t in found if attr(t, "available")]
    return row(name, bool(on), f"{len(on)} territories")


def _say(line: str) -> None:
    print(line, file=sys.stderr)


def check(args, api) -> Outcome:
    result: dict = {
        "live": args.live, "app": args.app, "ready": None, "rows": [],
        "look_at": [], "not_checked": NOT_CHECKED,
    }  # fmt: skip
    try:
        if api is None:
            creds = client_mod.credentials_from_env() if args.live else None
            api = client_mod.Client(args.live, creds, out=_say)
        result["rows"] = rows_for(api, args.app, args.platform, args.version, result["look_at"])
    except ASCError as err:
        return from_error(err, result)
    unchecked = [f"look at before you submit: {item}" for item in result["look_at"]]
    unchecked += [f"not checked, look at it before you submit: {item}" for item in NOT_CHECKED]
    if not args.live:  # exit 4, never 0: 0 means ready, and nothing has been read
        return dry_run("readiness", result, api.plan, READS, unchecked)
    result["ready"] = all(r["ok"] is True for r in result["rows"])
    lines = [f"{'ok  ' if r['ok'] else 'NO  '}{r['check']}  {r['detail']}" for r in result["rows"]]
    if not result["ready"]:
        missing = [r["check"] for r in result["rows"] if r["ok"] is not True]
        message = f"app {args.app} is not ready for review: " + "; ".join(missing)
        return failure("submission_incomplete", message, FIX, result, lines + unchecked)
    return Outcome(result=result, lines=lines + unchecked)


def main(argv, api=None) -> int:
    return run("check-submission", parser(), list(argv), lambda args: check(args, api))
