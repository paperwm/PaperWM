#!/usr/bin/env python3
"""Validate a built GNOME Shell extension ZIP against extensions.gnome.org rules.

Mirrors the upload-time checks performed by GNOME Infrastructure's extensions-web
(sweettooth/extensions/models.py and sweettooth/extensions/serializers.py).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from urllib.parse import urlparse
from zipfile import BadZipFile, ZipFile

MAX_UNCOMPRESSED_BYTES = 5 * 1024 * 1024  # 5 MiB (extensions-web limit)
MAX_UUID_LENGTH = 200
MAX_NAME_LENGTH = 200
MAX_VERSION_NAME_LENGTH = 16

ALLOWED_SESSION_MODES = {"user", "unlock-dialog", "gdm"}
ALLOWED_DONATION_TYPES = {
    "buymeacoffee",
    "custom",
    "github",
    "kofi",
    "liberapay",
    "opencollective",
    "patreon",
    "paypal",
}
PRERELEASE_VERSIONS = {"alpha": -4, "beta": -3, "rc": -2}


def is_valid_uuid(uuid: str) -> bool:
    if not uuid or len(uuid) > MAX_UUID_LENGTH:
        return False
    if re.match(r"[-a-zA-Z0-9@._]+$", uuid) is None:
        return False
    if re.search(r"[.@]gnome\.org$", uuid) is not None:
        return False
    return True


def is_valid_http_url(url: str) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def parse_version_string(version_string: str) -> tuple[int, int, int]:
    """Mirror sweettooth.extensions.models.parse_version_string."""
    if not isinstance(version_string, str):
        raise ValueError("shell-version entry must be a string")

    version = version_string.split(".")
    version_parts = len(version)
    if version_parts < 1 or version_parts > 4:
        raise ValueError(f"Invalid GNOME Shell version: {version_string!r}")

    try:
        major = int(version[0])
        minor_raw: str | int = version[1] if version_parts > 1 else -1
        if major >= 40 and minor_raw in PRERELEASE_VERSIONS:
            minor = PRERELEASE_VERSIONS[str(minor_raw)]
        else:
            minor = int(minor_raw)
    except ValueError as exc:
        raise ValueError(f"Invalid GNOME Shell version: {version_string!r}") from exc

    point = -1
    if version_parts > 2:
        if major < 40:
            try:
                point = int(version[2])
            except ValueError as exc:
                raise ValueError(
                    f"Invalid GNOME Shell version: {version_string!r}"
                ) from exc
    elif major < 40 and (version_parts < 2 or minor % 2 != 0):
        raise ValueError(f"Invalid GNOME Shell version: {version_string!r}")

    return major, minor, point


def validate_version_name(value: object) -> str | None:
    if not isinstance(value, str):
        return "The `version-name` field in `metadata.json` must be a string."
    stripped_outer = value.strip()
    if len(stripped_outer) > MAX_VERSION_NAME_LENGTH:
        return (
            f"The `version-name` field exceeds {MAX_VERSION_NAME_LENGTH} characters."
        )
    stripped_dots = stripped_outer.strip(".")
    if not stripped_dots:
        return "Version name cannot be just spaces or dots."
    if not re.match(r"^[a-zA-Z0-9 .]*$", stripped_dots):
        return (
            "Only alphanumeric characters (eng), spaces, and dots are allowed "
            "for version-name."
        )
    return None


def validate_donations(donations: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(donations, dict):
        return ["The `donations` field in `metadata.json` must be an object."]

    for key, raw_values in donations.items():
        if key not in ALLOWED_DONATION_TYPES:
            errors.append(f"Unsupported donation type: {key!r}")
            continue
        values = raw_values if isinstance(raw_values, list) else [raw_values]
        if len(values) < 1:
            errors.append(
                f'At least one value must be specified for donation type "{key}".'
            )
        elif len(values) > 3:
            errors.append(
                f'Cannot specify more than 3 values for donation type "{key}".'
            )
        if any(not isinstance(v, str) for v in values):
            errors.append(
                f'Value type must be string or list of strings for donation type "{key}".'
            )
            continue
        if key == "custom":
            for url in values:
                if not is_valid_http_url(url):
                    errors.append(f"Invalid custom donation URL: {url!r}")
    return errors


def validate_archive(zip_path: Path) -> tuple[list[str], dict[str, object]]:
    errors: list[str] = []
    stats: dict[str, object] = {"zip": str(zip_path)}

    if not zip_path.is_file():
        return [f"Extension archive not found: {zip_path}"], stats

    try:
        with ZipFile(zip_path, "r") as zf:
            corrupt_entry = zf.testzip()
            if corrupt_entry is not None:
                errors.append(f"Invalid zip file (corrupt entry: {corrupt_entry})")
                return errors, stats

            infos = zf.infolist()
            filenames = [i.filename for i in infos]
            stats["file_count"] = len(filenames)
            if len(filenames) != len(set(filenames)):
                errors.append("Zip file contains duplicate entries.")

            total_uncompressed = sum(i.file_size for i in infos)
            stats["uncompressed_bytes"] = total_uncompressed
            stats["compressed_bytes"] = zip_path.stat().st_size
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                errors.append(
                    f"Zip file uncompressed size ({total_uncompressed} bytes) "
                    f"exceeds EGO 5 MiB limit ({MAX_UNCOMPRESSED_BYTES} bytes)."
                )

            try:
                ext_info = zf.getinfo("extension.js")
                if ext_info.file_size < 1:
                    errors.append("The root `extension.js` file is empty.")
            except KeyError:
                errors.append("Missing root `extension.js` in archive.")

            metadata: dict[str, object] | None = None
            try:
                with zf.open("metadata.json", "r") as fp:
                    parsed = json.load(fp)
                    if not isinstance(parsed, dict):
                        errors.append("`metadata.json` must contain a JSON object.")
                    else:
                        metadata = parsed
            except KeyError:
                errors.append("Missing root `metadata.json` in archive.")
            except ValueError as exc:
                errors.append(f"Invalid JSON in `metadata.json`: {exc}")

            if metadata is None:
                return errors, stats

            uuid = metadata.get("uuid")
            stats["uuid"] = uuid
            if not isinstance(uuid, str) or not uuid:
                errors.append("The `uuid` field is missing in `metadata.json`.")
            elif not is_valid_uuid(uuid):
                errors.append(f"Extension has an invalid UUID: {uuid!r}")

            name = metadata.get("name")
            if not isinstance(name, str) or not name.strip():
                errors.append("The `name` field is missing in `metadata.json`.")
            elif len(name) > MAX_NAME_LENGTH:
                errors.append(f"The `name` field exceeds {MAX_NAME_LENGTH} characters.")

            url = metadata.get("url")
            if not isinstance(url, str) or not url.strip():
                errors.append("The `url` field is missing in `metadata.json`.")
            elif not is_valid_http_url(url):
                errors.append(f"The `url` field must be a valid HTTP(S) URL: {url!r}")

            shell_versions = metadata.get("shell-version")
            stats["shell_version"] = shell_versions
            if not isinstance(shell_versions, list) or not shell_versions:
                errors.append(
                    "You must define a non-empty `shell-version` list in `metadata.json`."
                )
            else:
                for sv in shell_versions:
                    try:
                        parse_version_string(sv)
                    except ValueError as exc:
                        errors.append(str(exc))

            if "version-name" in metadata:
                err = validate_version_name(metadata["version-name"])
                if err:
                    errors.append(err)

            if "session-modes" in metadata:
                session_modes = metadata["session-modes"]
                if not isinstance(session_modes, list):
                    errors.append(
                        "The `session-modes` field in `metadata.json` must be a list."
                    )
                else:
                    for mode in session_modes:
                        if mode not in ALLOWED_SESSION_MODES:
                            errors.append(f"Unsupported session mode: {mode!r}")

            if "donations" in metadata:
                errors.extend(validate_donations(metadata["donations"]))

            settings_schema = metadata.get("settings-schema")
            if settings_schema is not None:
                if not isinstance(settings_schema, str) or not settings_schema.strip():
                    errors.append(
                        "The `settings-schema` field in `metadata.json` must be a non-empty string."
                    )
                else:
                    schema_xmls = [
                        f
                        for f in filenames
                        if f.startswith("schemas/") and f.endswith(".gschema.xml")
                    ]
                    if not schema_xmls:
                        errors.append(
                            "`metadata.json` declares `settings-schema` but no "
                            "`schemas/*.gschema.xml` file is present in the archive."
                        )
                    else:
                        declared_ids: set[str] = set()
                        for schema_xml in schema_xmls:
                            try:
                                root = ET.fromstring(zf.read(schema_xml))
                                for elem in root.findall(".//schema"):
                                    schema_id = elem.attrib.get("id")
                                    if schema_id:
                                        declared_ids.add(schema_id)
                            except ET.ParseError as exc:
                                errors.append(f"Invalid XML in `{schema_xml}`: {exc}")
                        if settings_schema not in declared_ids:
                            errors.append(
                                f"`settings-schema` ({settings_schema!r}) was not found "
                                f"in packaged GSettings schemas ({sorted(declared_ids)})."
                            )

    except (BadZipFile, zlib.error) as exc:
        errors.append(f"Invalid zip file: {exc}")

    return errors, stats


def write_step_summary(errors: list[str], stats: dict[str, object]) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    status = "PASSED" if not errors else f"FAILED ({len(errors)} error(s))"
    lines = [
        "### GNOME Extensions (`extensions.gnome.org`) Submission Validation",
        "",
        f"- **Status:** {status}",
        f"- **Archive:** `{stats.get('zip', '')}`",
        f"- **UUID:** `{stats.get('uuid', 'unknown')}`",
        f"- **Shell versions:** `{stats.get('shell_version', [])}`",
        f"- **Files:** {stats.get('file_count', 0)}",
        f"- **Uncompressed size:** {stats.get('uncompressed_bytes', 0):,} bytes "
        f"(limit: {MAX_UNCOMPRESSED_BYTES:,} bytes)",
        "",
    ]
    if errors:
        lines.append("#### Errors")
        lines.extend(f"- {err}" for err in errors)
        lines.append("")
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate a GNOME Shell extension ZIP against extensions.gnome.org rules."
    )
    parser.add_argument("zip_path", type=Path, help="Path to built extension .zip")
    args = parser.parse_args()

    errors, stats = validate_archive(args.zip_path)
    write_step_summary(errors, stats)

    if errors:
        in_gha = os.environ.get("GITHUB_ACTIONS") == "true"
        for err in errors:
            if in_gha:
                print(f"::error title=EGO submission validation::{err}")
            else:
                print(f"ERROR: {err}", file=sys.stderr)
        print(
            f"EGO submission validation failed with {len(errors)} error(s).",
            file=sys.stderr,
        )
        return 1

    print(
        f"EGO submission validation passed: {stats.get('uuid')} "
        f"({stats.get('file_count')} files, "
        f"{stats.get('uncompressed_bytes'):,} uncompressed bytes)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
