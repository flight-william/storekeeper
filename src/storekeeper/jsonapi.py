"""Small readers for App Store Connect's JSON:API answers: an attribute, an exact
match, a version's state, which app info and versions can still be edited, the
build attached to a version, the ids that may go into a path, and Apple's error
text."""

from __future__ import annotations

import json
import re
import urllib.error

from .errors import ASCError
from .fences import ID, shown

# App Store version states in which the version page can still be edited.
EDITABLE_STATES = (
    "PREPARE_FOR_SUBMISSION",
    "DEVELOPER_REJECTED",
    "REJECTED",
    "METADATA_REJECTED",
    "INVALID_BINARY",
)


# A version in one of these states is the one customers download. Apple's newer
# appVersionState says READY_FOR_DISTRIBUTION; the deprecated appStoreState says
# READY_FOR_SALE or PREORDER_READY_FOR_SALE.
LIVE_STATES = ("READY_FOR_DISTRIBUTION", "READY_FOR_SALE", "PREORDER_READY_FOR_SALE")
REPLACED = "REPLACED_WITH_NEW_VERSION"
# A version in one of these states was released: the next one is an update.
# Pre-order is on the store but was never downloaded: not a release.
RELEASED_STATES = ("READY_FOR_DISTRIBUTION", "READY_FOR_SALE") + (
    REPLACED,
    "REMOVED_FROM_SALE",
    "DEVELOPER_REMOVED_FROM_SALE",
)


def attr(item: dict, name: str):
    """A JSON:API resource's attribute."""
    return (item.get("attributes") or {}).get(name)


def find_exact(items: list[dict], name: str, value: str) -> dict | None:
    return next((i for i in items if attr(i, name) == value), None)


def editable_app_info(infos: list[dict]) -> dict | None:
    """The app info a new version edits: not the live one, else the only one."""
    editable = [i for i in infos if attr(i, "state") != "READY_FOR_DISTRIBUTION"] or infos
    return editable[0] if editable else None


def version_label(v: dict) -> str:
    """How every report names a version: "IOS 1.2"."""
    return f"{attr(v, 'platform')} {attr(v, 'versionString')}"


def version_state(v: dict):
    """The version's state: appVersionState when Apple sends it, else the
    deprecated appStoreState (the EDITABLE_STATES names are the same in both)."""
    return attr(v, "appVersionState") or attr(v, "appStoreState")


# appVersionState says READY_FOR_REVIEW while the version sits in a draft review
# submission, not yet sent; its page can still be edited.
EDITABLE_NEW_ONLY = ("READY_FOR_REVIEW",)
PLATFORMS = ("IOS", "MAC_OS", "TV_OS", "VISION_OS")


def released(v: dict) -> bool:
    """Was this version released? From appStoreState when Apple sends it: only
    that field names pre-order, which is not a release; else appVersionState."""
    state = attr(v, "appStoreState")
    return (state if state is not None else attr(v, "appVersionState")) in RELEASED_STATES


def editable_versions(versions: list[dict]) -> list[dict]:
    """Editable by either field: the two can disagree while a version is in a
    draft submission, and leaving one out would skip the version being checked."""
    return [
        v for v in versions
        if attr(v, "appStoreState") in EDITABLE_STATES
        or attr(v, "appVersionState") in EDITABLE_STATES + EDITABLE_NEW_ONLY
    ]  # fmt: skip


def build_summary(build: dict | None) -> dict | None:
    """What a report shows of a build: its number, processing state, expiry."""
    return {n: attr(build, n) for n in ("version", "processingState", "expired")} if build else None


def platform(text: str) -> str:
    """A platform from the command line (an argparse type): one of Apple's names."""
    if text.upper() not in PLATFORMS:
        raise ValueError(text)
    return text.upper()


platform.__name__ = "platform (" + ", ".join(PLATFORMS) + ")"


def app_id(text: str) -> str:
    """An app id from the command line (an argparse type): digits only."""
    if not re.fullmatch(r"[0-9]+", text):
        raise ValueError(text)
    return text


app_id.__name__ = "app id (digits)"  # argparse names the type in its message


def answer_id(item: dict) -> str:
    """An id from Apple's answer, before it goes into a path: one plain segment."""
    value = item.get("id")
    if not isinstance(value, str) or not ID.fullmatch(value):
        fix = "the answer held an id that is not one path segment; nothing more was sent"
        message = f"id {shown(value)} is not an App Store Connect id"
        raise ASCError(message, code="path_refused", fix=fix)
    return value


def attached_build(api, version_id: str) -> dict | None:
    """The build attached to a version, or None (Apple answers data null, or 404)."""
    return (api.get(f"/v1/appStoreVersions/{version_id}/build", allow_404=True) or {}).get("data")


def describe_error(method: str, path: str, err: urllib.error.HTTPError) -> str:
    try:
        payload = json.loads(err.read() or b"{}")
        detail = "; ".join(
            f"{e.get('code', '')}: {e.get('title', '')} {e.get('detail', '')}".strip()
            for e in payload.get("errors", [])
        )
    except (ValueError, OSError):
        detail = ""
    return f"{method} {path} -> HTTP {err.code}" + (f" ({detail})" if detail else "")
