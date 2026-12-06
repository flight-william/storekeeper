"""What check-submission asks a person to look at before submitting.

Each item is not wrong in itself but often is, so none changes `ready`: they are
listed in `look_at`, and a passing report names each one.

- A screenshot set whose files are the same as the live version's in that
  language (Apple copies the previous version's screenshots into a new version).
- A VALID, unexpired build of the same version and platform newer than the one
  attached.
- A description over 4000 bytes: Apple counts 4000 characters, but text in
  Chinese or Japanese passes 4000 bytes well before that.
"""

from __future__ import annotations

from .jsonapi import answer_id, attr, version_label

DESCRIPTION_MAX = 4000  # characters, Apple's limit; bytes over it are only named


def fingerprint(shots: list[dict]) -> tuple:
    """The files of a screenshot set, in order: name and Apple's checksum."""
    return tuple((attr(s, "fileName"), attr(s, "sourceFileChecksum")) for s in shots)


def copied_forward(api, label: str, seen: dict, live: dict | None, sets_of) -> list[str]:
    """`seen`: (locale, display type) -> fingerprint of the version checked.
    `sets_of(api, localization)` gives [(display type, shots)]."""
    if not live or not seen:
        return []
    live_label = version_label(live)
    looks = []
    for lc in api.get_all(f"/v1/appStoreVersions/{answer_id(live)}/appStoreVersionLocalizations"):
        for display, shots in sets_of(api, lc):
            key = (attr(lc, "locale"), display)
            known = all(attr(s, "sourceFileChecksum") for s in shots)  # null: still processing
            if shots and known and seen.get(key) == fingerprint(shots):
                looks.append(
                    f"{label} {key[0]} {display} screenshots are the same files as"
                    f" {live_label}'s (copied forward): confirm they are meant to stay"
                )
    return looks


def _number(text) -> tuple:
    try:
        return tuple(int(part) for part in str(text).split("."))
    except ValueError:
        return ()


def newer_build(api, app: str, v: dict, attached: dict | None) -> list[str]:
    if not attached:
        return []
    query = {
        "filter[app]": app,
        "filter[preReleaseVersion.version]": attr(v, "versionString"),
        "filter[preReleaseVersion.platform]": attr(v, "platform"),
    }
    mine = _number(attr(attached, "version"))
    if not mine:
        return []  # a build number that does not parse is not compared
    newer = [
        b for b in api.get_all("/v1/builds", query) or []
        if attr(b, "processingState") == "VALID" and attr(b, "expired") is not True
        and _number(attr(b, "version")) > mine
    ]  # fmt: skip
    if not newer:
        return []
    top = max(newer, key=lambda b: _number(attr(b, "version")))
    label = version_label(v)
    return [
        f"{label}: build {attr(top, 'version')} (VALID) is newer than the attached build"
        f" {attr(attached, 'version')}: confirm {attr(attached, 'version')} is the one to submit"
    ]


def long_description(name: str, lc: dict) -> list[str]:
    text = str(attr(lc, "description") or "")
    size = len(text.encode("utf-8"))
    if size <= DESCRIPTION_MAX:
        return []
    return [
        f"{name} description is {size} bytes in {len(text)} characters: Apple's limit is"
        f" {DESCRIPTION_MAX} characters; confirm Apple accepts it"
    ]
