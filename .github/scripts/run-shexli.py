#!/usr/bin/env python3
"""Run GNOME's official `shexli` static analyzer on an extension package.

Mirrors sweettooth/review/shexli.py in gitlab.gnome.org/Infrastructure/extensions-web,
adds GitHub Actions annotations and Step Summary output, and enforces a configurable
failure threshold (the upstream `shexli` CLI always exits 0).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from shexli.analyzer import analyze_path
from shexli.models import AnalysisLimits, AnalysisResult, Evidence, Finding

SEVERITY_LEVELS = {
    "none": set(),
    "error": {"error"},
    "warning": {"error", "warning"},
    "manual_review": {"error", "warning", "manual_review"},
}


def _escape_gha_data(value: str) -> str:
    return (
        value.replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
    )


def _escape_gha_prop(value: str) -> str:
    return (
        _escape_gha_data(value)
        .replace(":", "%3A")
        .replace(",", "%2C")
    )


def _format_location(evidence: Evidence) -> str:
    if evidence.line is not None:
        return f"{evidence.path}:{evidence.line}"
    return evidence.path


def _is_ignored(finding: Finding, ignore_specs: list[tuple[str, str | None]]) -> bool:
    for rule_id, path_filter in ignore_specs:
        if finding.rule_id != rule_id:
            continue
        if path_filter is None:
            return True
        if finding.evidence and all(ev.path == path_filter for ev in finding.evidence):
            return True
    return False


def _parse_ignore_spec(raw: str) -> tuple[str, str | None]:
    if ":" in raw:
        rule_id, path_filter = raw.split(":", 1)
        return rule_id.strip(), path_filter.strip()
    return raw.strip(), None


def _print_text_report(
    result: AnalysisResult,
    ignored_indices: set[int],
) -> None:
    active_findings = [
        f for idx, f in enumerate(result.findings) if idx not in ignored_indices
    ]
    counts = Counter(f.severity for f in active_findings)
    print(
        f"shexli: {result.summary.get('status')} "
        f"({len(active_findings)} active findings: "
        f"{counts.get('error', 0)} error, "
        f"{counts.get('warning', 0)} warning, "
        f"{counts.get('manual_review', 0)} manual_review; "
        f"{len(ignored_indices)} ignored)"
    )
    for idx, finding in enumerate(result.findings):
        tag = " [ignored]" if idx in ignored_indices else ""
        print()
        print(f"{finding.rule_id}  {finding.severity}{tag}")
        print(finding.message)
        if finding.evidence:
            primary = finding.evidence[0]
            print(f"  --> {_format_location(primary)}")
            if primary.snippet:
                for line in primary.snippet.rstrip("\n").splitlines():
                    print(f"  | {line}")
            seen = {_format_location(primary)}
            for extra in finding.evidence[1:]:
                loc = _format_location(extra)
                if loc not in seen:
                    seen.add(loc)
                    print(f"  = also: {loc}")
        print(f"  = rule: {finding.title}")
        if finding.source_url:
            print(f"  = help: {finding.source_url}")


def _emit_gha_annotations(
    result: AnalysisResult,
    ignored_indices: set[int],
) -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for idx, finding in enumerate(result.findings):
        if idx in ignored_indices:
            continue
        level = {
            "error": "error",
            "warning": "warning",
            "manual_review": "notice",
        }.get(finding.severity, "notice")

        props: list[str] = [
            f"title={_escape_gha_prop(f'{finding.rule_id}: {finding.title}')}"
        ]
        if finding.evidence:
            primary = finding.evidence[0]
            if primary.path:
                props.append(f"file={_escape_gha_prop(primary.path)}")
            if primary.line is not None:
                props.append(f"line={primary.line}")

        msg = finding.message
        if finding.source_url:
            msg = f"{msg} ({finding.source_url})"
        print(f"::{level} {','.join(props)}::{_escape_gha_data(msg)}")


def _write_step_summary(
    result: AnalysisResult,
    fail_on: str,
    ignored_indices: set[int],
) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return

    active_findings = [
        f for idx, f in enumerate(result.findings) if idx not in ignored_indices
    ]
    counts = Counter(f.severity for f in active_findings)
    lines = [
        "### GNOME EGO Static Analysis (`shexli`)",
        "",
        f"- **Spec version:** `{result.spec_version}`",
        f"- **Status:** `{result.summary.get('status')}`",
        f"- **Active findings:** {len(active_findings)} "
        f"({counts.get('error', 0)} error, "
        f"{counts.get('warning', 0)} warning, "
        f"{counts.get('manual_review', 0)} manual review)",
        f"- **Ignored known false positives:** {len(ignored_indices)}",
        f"- **Fail threshold:** `{fail_on}`",
        "",
    ]
    if result.findings:
        lines.extend(
            [
                "| Rule | Severity | Location | Message |",
                "|------|----------|----------|---------|",
            ]
        )
        for idx, finding in enumerate(result.findings):
            loc = _format_location(finding.evidence[0]) if finding.evidence else "—"
            rule_cell = (
                f"[{finding.rule_id}]({finding.source_url})"
                if finding.source_url
                else finding.rule_id
            )
            sev_cell = (
                f"`{finding.severity}` (ignored)"
                if idx in ignored_indices
                else f"`{finding.severity}`"
            )
            msg = finding.message.replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {rule_cell} | {sev_cell} | `{loc}` | {msg} |"
            )
        lines.append("")

    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run GNOME shexli static analyzer with CI reporting."
    )
    parser.add_argument(
        "target",
        type=Path,
        help="Path to extension ZIP archive or directory",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write full JSON analysis report",
    )
    parser.add_argument(
        "--fail-on",
        choices=tuple(SEVERITY_LEVELS.keys()),
        default="error",
        help="Minimum finding severity that causes a non-zero exit code (default: error)",
    )
    parser.add_argument(
        "--ignore-rule",
        action="append",
        default=[],
        metavar="RULE_ID[:PATH]",
        help="Ignore known false-positive findings for a rule (optionally scoped to a path)",
    )
    args = parser.parse_args()

    result = analyze_path(
        str(args.target.resolve()),
        path_mode="embedded",
        limits=AnalysisLimits(),
    )

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = result.to_dict()
        args.json_out.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    ignore_specs = [_parse_ignore_spec(spec) for spec in args.ignore_rule]
    ignored_indices = {
        idx
        for idx, finding in enumerate(result.findings)
        if _is_ignored(finding, ignore_specs)
    }

    _print_text_report(result, ignored_indices)
    _emit_gha_annotations(result, ignored_indices)
    _write_step_summary(result, args.fail_on, ignored_indices)

    blocking = [
        f
        for idx, f in enumerate(result.findings)
        if idx not in ignored_indices and f.severity in SEVERITY_LEVELS[args.fail_on]
    ]
    if blocking:
        print(
            f"\nshexli failed: {len(blocking)} finding(s) at or above '{args.fail_on}' severity.",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
