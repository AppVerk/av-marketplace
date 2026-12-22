#!/usr/bin/env python3
"""Start a debug report and check its evidence, outcome and working-tree baseline."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from route_task import TASK_CANDIDATE, TASK_HEADING, fenced_spans, slug  # noqa: E402
from route_task import check as check_plan  # noqa: E402

SKELETON = """# Debug report: {title}

**Scope:** {scope}
**Outcome:** pending
**Started:** {today} at {short_head} on {branch}

## Problem

## Evidence

## Reproduction

**Status:** not-attempted
**Command:** none
**Before fix:** none

## Hypotheses

## Root cause

## Unknowns

## Handoff

## Fix

## Verification

## Result
"""
SECTION_HEADING = re.compile(r"^(#{1,2}) (.*)$", re.MULTILINE)
REQUIRED_SECTIONS = tuple(m[2] for m in SECTION_HEADING.finditer(SKELETON) if m[1] == "##")
FIELD = re.compile(r"^\*\*(?P<name>[^*]+):\*\*[ \t]*(?P<value>.*)$", re.MULTILINE)
EVIDENCE_ITEM = re.compile(r"^- (E\d+): (.+?) \[source: (.+)\]\s*$")
EVIDENCE_ID = re.compile(r"E\d+")
BEFORE_FIX = re.compile(r"^exit (-?\d+) at ([0-9a-f]{7,40})\b")
COMMAND = re.compile(r"`[ \t]*[^`\s][^`]*`")
HYPOTHESIS = re.compile(r"### (H\d+):[ \t]*\S.*$")
HYPOTHESIS_ID = re.compile(r"\bH\d+\b")
SECRET_PATTERN = re.compile(
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|://[^/\s:@]*:(?!<redacted>@)[^/\s@]+@"
    r"|(?i:\b(?:[a-z0-9]+[_-])*"
    r"(?:authorization|password|passwd|secret(?:[_-](?:access[_-])?key)?|token|(?:api|private)[_-]?key|cookie))"
    r"""["'`*]*[ \t]*[:=][ \t*]*["'`]?(?!<redacted>(?:$|[\s"'`,;}\])]))[^\s"'`,;*}\])]"""
)
SCOPES = ("fix", "analysis")
FIX_OUTCOMES = {"fixed", "fixed-unverified", "fix-failed"}
NO_FIX_OUTCOMES = {"diagnosed", "unresolved", "needs-plan"}
RESULT_PREFIXES = {
    "Regression test": ("pass", "fail", "none:", "not run:"),
    "Reported case": ("pass", "fail", "not verified:"),
    "Affected checks": ("pass", "fail", "not run:"),
}


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=True,
    ).stdout


def _git_line(repo: Path, *args: str) -> str:
    return os.fsdecode(_git(repo, *args)).removesuffix("\n")


def _root(repo: Path) -> Path:
    try:
        return Path(_git_line(repo, "rev-parse", "--show-toplevel")).resolve()
    except subprocess.CalledProcessError as error:
        raise ValueError(f"Debugging needs a git repository: {repo}") from error


def _head(repo: Path) -> str:
    try:
        return _git_line(repo, "rev-parse", "HEAD")
    except subprocess.CalledProcessError as error:
        raise ValueError("Debugging needs a commit to start from.") from error


def _inside_repo(repo: Path, path: Path) -> Path:
    try:
        resolved = (repo / path).resolve()
    except RuntimeError as error:
        raise ValueError(f"Report could not be read: {path}: {error}") from error

    if not resolved.is_relative_to(repo):
        raise ValueError(f"Report must be inside the repository: {path}")

    return resolved


def _state_path(repo: Path, report: Path) -> Path:
    return repo / _git_line(repo, "rev-parse", "--git-path", "av-debug") / f"{report.stem}.json"


def _fingerprint(path: Path) -> str:
    try:
        if path.is_symlink():
            return f"link:{os.readlink(path)}"
        if path.is_dir():
            return "dir"

        digest = hashlib.sha256()
        with path.open("rb") as file:
            for block in iter(lambda: file.read(65536), b""):
                digest.update(block)
    except (FileNotFoundError, NotADirectoryError):
        return "missing"

    return digest.hexdigest()


def snapshot(repo: Path, exclude: str) -> dict[str, str]:
    """Fingerprint each changed or untracked path except the report."""
    status = _git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    entries = {}
    for record in status.split(b"\0"):
        if record:
            path = os.fsdecode(record[3:])
            if path != exclude:
                entries[path] = _fingerprint(repo / path)

    return entries


def start(repo: Path, scope: str, title: str, today: date | None = None) -> dict:
    """Create a report and record its starting HEAD and dirty paths in Git's state directory."""
    if scope not in SCOPES:
        raise ValueError("Scope must be 'fix' or 'analysis'.")

    repo = _root(repo)
    head = _head(repo)
    branch = _git_line(repo, "branch", "--show-current")
    today = today or date.today()
    title = " ".join(title.split())
    name = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].rstrip("-") or "problem"
    stem = f"{today.isoformat()}-{name}"
    directory = _inside_repo(repo, Path("docs/debugging"))
    directory.mkdir(parents=True, exist_ok=True)
    text = SKELETON.format(title=title, scope=scope, today=today, short_head=head[:12],
                           branch=branch or "detached HEAD")
    report = directory / f"{stem}.md"
    suffix = 2
    while True:
        try:
            with report.open("x", encoding="utf-8") as file:
                file.write(text)
        except FileExistsError:
            report = directory / f"{stem}-{suffix}.md"
            suffix += 1
        else:
            break

    relative = report.relative_to(repo).as_posix()
    status = snapshot(repo, relative)
    state = _state_path(repo, report)
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({
        "version": 1, "report": relative, "head": head, "branch": branch, "status": status,
    }) + "\n", encoding="utf-8")

    return {"report": relative, "slug": slug(report, in_repo=True), "head": head, "branch": branch, "clean": not status}


def _without_fences(text: str) -> str:
    """Mask fenced lines without changing offsets into the original report."""
    parts = []
    previous = 0
    for start, end in fenced_spans(text):
        parts.append(text[previous:start])
        parts.append(re.sub(r"[^\n]+", lambda line: " " * len(line[0]), text[start:end]))
        previous = end

    if not parts:
        return text

    parts.append(text[previous:])
    return "".join(parts)


def _sections(text: str, visible: str) -> tuple[str, dict[str, str], set[str]]:
    headings = list(SECTION_HEADING.finditer(visible))
    # The first H1 is the report title; any subsequent H1 also ends its header or section.
    first = 1 if headings and headings[0][1] == "#" else 0
    header_end = headings[first].start() if first < len(headings) else len(text)
    sections = {}
    nonempty = set()
    for index, heading in enumerate(headings):
        name = heading[2].rstrip()
        if heading[1] != "##" or name in sections:
            continue

        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        sections[name] = visible[heading.end():end]
        if text[heading.end():end].strip():
            nonempty.add(name)

    return visible[:header_end], sections, nonempty


def _fields(text: str) -> dict[str, str]:
    return {match["name"]: match["value"].strip() for match in FIELD.finditer(text)}


def _items(text: str) -> list[str]:
    return [line for line in text.split("\n") if line.startswith("- ")]


def _evidence(text: str, problems: list[str]) -> set[str]:
    ids: set[str] = set()
    for line in _items(text):
        item = EVIDENCE_ITEM.fullmatch(line)
        if item is None:
            problems.append(f"Evidence item needs 'E<n>: <observation> [source: <where>]': {line}")
        elif item[1] in ids:
            problems.append(f"Duplicate evidence id {item[1]}.")
        else:
            ids.add(item[1])

    if not ids:
        problems.append("Evidence has no items.")

    return ids


def _reproduction(text: str, problems: list[str]) -> str:
    fields = _fields(text)
    status = fields.get("Status", "")
    if status not in {"reproduced", "not-reproduced", "not-attempted"}:
        problems.append("Reproduction **Status:** must be reproduced, not-reproduced or not-attempted.")
    elif status == "reproduced":
        before = BEFORE_FIX.match(fields.get("Before fix", ""))
        if not COMMAND.search(fields.get("Command", "")) or before is None or int(before[1]) == 0:
            problems.append(
                "A reproduced problem needs a **Command:** in backticks and **Before fix:** 'exit <non-zero> at <commit>'."
            )

    return status


def _hypotheses(text: str, evidence: set[str], problems: list[str]) -> set[str]:
    confirmed = set()
    blocks = re.split(r"^### ", text, flags=re.MULTILINE)
    for block in blocks[1:]:
        heading, _, body = block.partition("\n")
        label = f"### {heading}"
        hypothesis = HYPOTHESIS.fullmatch(label)
        if hypothesis is None:
            problems.append(f"Hypothesis heading needs 'H<n>: <cause>': {label}")
            continue

        name = hypothesis[1]
        fields = _fields(body)
        status = fields.get("Status", "")
        if status not in {"open", "confirmed", "rejected"}:
            problems.append(f"{name} needs **Status:** open, confirmed or rejected.")
        elif status == "confirmed":
            confirmed.add(name)
        if not fields.get("Test"):
            problems.append(f"{name} needs **Test:**.")

        raw_citations = fields.get("Evidence", "")
        citations = [item.strip() for item in raw_citations.split(",")] if raw_citations else []
        valid_citations = [item for item in citations if EVIDENCE_ID.fullmatch(item)]
        if (status != "open" and (not fields.get("Result") or not citations)
                or valid_citations != citations):
            problems.append(f"{name} needs **Result:** and **Evidence:**.")

        for item in valid_citations:
            if item not in evidence:
                problems.append(f"{name} cites unknown evidence {item}.")

    return confirmed


def _fix_problems(repo: Path, text: str, sections: dict[str, str], outcome: str, problems: list[str]) -> None:
    headings = list(TASK_HEADING.finditer(sections.get("Fix", "")))
    plan = check_plan(repo, text)
    if len(headings) != 1 or headings[0][1] != "1" or plan["tasks"] != 1:
        problems.append(f"Outcome {outcome} needs exactly one '### Task 1:' heading in '## Fix'.")
    problems.extend(f"Fix: {problem}" for problem in (*plan["problems"], *plan["no_files"]))

    items = _items(sections.get("Verification", ""))
    for name in ("Reported case", "Affected checks"):
        prefix = f"- {name}:"
        if not any(item.startswith(prefix) and item[len(prefix):].strip() for item in items):
            problems.append(f"Verification needs a '{prefix}' item.")


def _result_kind(value: str, allowed: tuple[str, ...]) -> str:
    for prefix in allowed:
        if prefix.endswith(":"):
            if value.startswith(prefix) and value[len(prefix):].strip():
                return prefix
        elif value and value.split(maxsplit=1)[0] == prefix:
            return prefix

    return ""


def _result_problems(text: str, outcome: str, reproduction: str, problems: list[str]) -> None:
    fields = _fields(text)
    delivery = fields.get("Delivery", "")
    if not delivery:
        problems.append("Result needs **Delivery:**.")

    kinds = {}
    for name, allowed in RESULT_PREFIXES.items():
        value = fields.get(name, "")
        kind = _result_kind(value, allowed)
        kinds[name] = kind
        if not value:
            problems.append(f"Result needs **{name}:**.")
        elif not kind:
            beginnings = ", ".join(prefix + " <why>" if prefix.endswith(":") else prefix for prefix in allowed)
            problems.append(f"Result **{name}:** must start with {beginnings}.")

    failed = (
        delivery.startswith(("stopped:", "fail:"))
        or _result_kind(delivery, ("fail",)) == "fail"
        or "fail" in kinds.values()
    )
    if outcome == "fixed":
        if reproduction != "reproduced":
            problems.append("Outcome fixed needs a reproduced problem.")
        for name, kind in kinds.items():
            if kind != "pass" and not (name == "Regression test" and kind == "none:"):
                problems.append(f"Outcome fixed needs **{name}:** pass.")
    if outcome in {"fixed", "fixed-unverified"} and failed:
        problems.append(f"Outcome {outcome} cannot have a failed check.")
    if outcome == "fix-failed" and not failed:
        problems.append("Outcome fix-failed needs a failed check or a stopped delivery.")
    if (outcome == "fixed-unverified" and reproduction == "reproduced"
            and not any(kind in {"not run:", "not verified:"} for kind in kinds.values())):
        problems.append("Outcome fixed-unverified needs an unverified check or an unreproduced problem.")


def _tree_problems(repo: Path, report: Path, problems: list[str]) -> None:
    relative = report.relative_to(repo).as_posix()
    state_path = _state_path(repo, report)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
        state = None

    if (not isinstance(state, dict) or state.get("version") != 1 or state.get("report") != relative
            or not isinstance(state.get("head"), str) or not isinstance(state.get("status"), dict)):
        problems.append(f"No start snapshot for {relative}: start the run with 'debug_report.py start'.")
        return

    before_head = state["head"]
    head = _head(repo)
    if head != before_head:
        problems.append(f"HEAD moved from {before_head} to {head} since the start.")

    before = state["status"]
    after = snapshot(repo, relative)
    changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    if changed:
        problems.append(f"Working tree changed since the start: {', '.join(changed)}.")


def check(repo: Path, report: Path) -> dict:
    """Report contract violations without modifying the report or repository."""
    repo = _root(repo)
    path = _inside_repo(repo, report)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"Report could not be read: {report}: {error}") from error

    # Scan before parsing: fenced logs can contain secrets, and validation may quote report text.
    secret_problems = [
        f"Line {number} looks like a secret: replace the value with <redacted>."
        for number, line in enumerate(text.split("\n"), 1)
        if SECRET_PATTERN.search(line)
    ]
    if secret_problems:
        return {"outcome": "", "problems": secret_problems, "redaction_required": True}

    visible = _without_fences(text)
    header, sections, nonempty = _sections(text, visible)
    fields = _fields(header)
    outcome = fields.get("Outcome", "")
    problems: list[str] = []
    if fields.get("Scope") not in SCOPES:
        problems.append("Scope must be 'fix' or 'analysis'.")
    if outcome == "pending":
        problems.append("Outcome is pending: set the final outcome.")
    elif outcome not in FIX_OUTCOMES and outcome not in NO_FIX_OUTCOMES:
        problems.append(f"Unknown outcome '{outcome}'.")
    for name in REQUIRED_SECTIONS:
        if name not in sections:
            problems.append(f"Missing section '## {name}'.")
    if "Problem" not in nonempty:
        problems.append("Problem is empty.")

    evidence = _evidence(sections.get("Evidence", ""), problems)
    reproduction = _reproduction(sections.get("Reproduction", ""), problems)
    confirmed = _hypotheses(sections.get("Hypotheses", ""), evidence, problems)

    if outcome == "diagnosed" or outcome in FIX_OUTCOMES:
        if not confirmed:
            problems.append(f"Outcome {outcome} needs a confirmed hypothesis.")
        if not confirmed.intersection(HYPOTHESIS_ID.findall(sections.get("Root cause", ""))):
            problems.append("Root cause must cite a confirmed hypothesis.")
        _fix_problems(repo, text, sections, outcome, problems)
    elif outcome in {"unresolved", "needs-plan"}:
        if outcome == "unresolved" and confirmed:
            problems.append("Outcome unresolved cannot have a confirmed hypothesis.")
        if TASK_CANDIDATE.search(visible):
            problems.append(f"Outcome {outcome} cannot have '### Task' headings.")

    if outcome in FIX_OUTCOMES:
        _result_problems(sections.get("Result", ""), outcome, reproduction, problems)

    unknowns = [item[2:].strip().lower() for item in _items(sections.get("Unknowns", "")) if item[2:].strip()]
    if not unknowns:
        problems.append("Unknowns has no items.")
    elif unknowns == ["none"]:
        if reproduction == "not-reproduced":
            problems.append("Unknowns cannot be 'none': the problem was not reproduced.")
        elif outcome in {"unresolved", "fixed-unverified"}:
            problems.append(f"Unknowns cannot be 'none': outcome {outcome}.")

    if outcome == "needs-plan" and "Handoff" not in nonempty:
        problems.append("Outcome needs-plan needs a non-empty '## Handoff'.")
    if outcome in NO_FIX_OUTCOMES:
        _tree_problems(repo, path, problems)

    return {"outcome": outcome, "problems": problems}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start_parser = commands.add_parser("start")
    start_parser.add_argument("repo", type=Path)
    start_parser.add_argument("--scope", choices=SCOPES, required=True)
    start_parser.add_argument("--title-file", type=Path, required=True, help="UTF-8 file with the redacted title")
    check_parser = commands.add_parser("check")
    check_parser.add_argument("repo", type=Path)
    check_parser.add_argument("report", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "start":
            lines = args.title_file.read_text(encoding="utf-8").splitlines()
            if len(lines) != 1 or not lines[0].strip():
                raise ValueError("Title file must contain one non-empty line.")
            result = start(args.repo, args.scope, lines[0])
        else:
            result = check(args.repo, args.report)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 2

    print(json.dumps(result))
    return 1 if result.get("redaction_required") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
