#!/usr/bin/env python3
"""Prepare and check a local change overview.

``scope`` mirrors scope steps 1, 2 and 4 in
plugins/code-review/commands/review.md. Its output slug mirrors
plugins/code-review/scripts/slugify-branch.sh.
``check`` validates the HTML and PR section, including their rule verdicts.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import date
from functools import partial
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from itertools import chain
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote, urlsplit

ARTIFACT_DIRS = ("docs/plans/", "docs/reviews/", "docs/testing/", "docs/superpowers/")
OUTPUT_DIR = Path("docs/reviews/overviews")
IGNORE_TEXT = "# Created by /code-review:overview: change overviews stay local and are never committed.\n*\n"
# Playwright MCP's default output directory: it saves screenshots and page snapshots there.
BROWSER_OUTPUT_DIR = Path(".playwright-mcp")
BROWSER_IGNORE_TEXT = (
    "# Created by /code-review:overview: the render check's screenshots and page snapshots stay local.\n*\n"
)
SHORT_MAX_FILES = 3
SHORT_MAX_LINES = 50
FULL_IDS = ("summary", "toc", "why", "what", "rules", "policies", "changes", "evidence", "risks", "undo",
            "before-merge", "sources")
SHORT_IDS = ("summary", "rules", "policies", "changes", "evidence", "risks", "undo", "sources")
STATUS_ORDER = ("removed", "weakened", "changed", "new", "kept")
RULE_STATUSES = frozenset(STATUS_ORDER)
RULE_VERDICTS = ("violated", "at-risk", "unverified", "holds")
RULE_ORIGINS = frozenset(("change", "pre-existing", "unknown"))
PR_HEADINGS = ("Summary", "What must stay true", "Risk", "Verification", "How to revert")
PR_VERDICTS = {"Violated": "violated", "At risk": "at-risk", "Unverified": "unverified", "Holds": "holds"}
PR_RULE_BULLET = re.compile(r"- \*\*(Violated|At risk|Unverified|Holds) · (New|Changed|Weakened|Removed|Unchanged):\*\* \S")
MAX_SENTENCE_WORDS = 30
MAX_LEAD_WORDS = 60
MAX_RULE_WORDS = 25
MAX_DEF_WORDS = 20
MAX_FILE_BYTES = 5 * 1024 * 1024
AREAS = ("code", "tests", "docs", "config")
TEST_DIRS = frozenset(("test", "tests", "__tests__", "spec", "specs", "e2e"))
TEST_NAME = re.compile(r"^test_|_test\.|\.(?:test|spec)\.|Test\.php$")
TEST_DEFINITIONS = (
    re.compile(r"^\+?\s*(?:async\s+)?def (test_\w+)"),
    re.compile(r"""^\+?\s*(?:it|test)\(\s*(['"`])(.+?)\1"""),
    re.compile(r"^\+?\s*public function (test\w+)"),
)
DOC_EXTENSIONS = frozenset((".md", ".mdx", ".rst", ".adoc", ".txt"))
DOC_NAMES = frozenset(("README", "CHANGELOG", "LICENSE", "CONTRIBUTING", "NOTICE"))
CONFIG_EXTENSIONS = frozenset((".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".lock"))
CONFIG_NAMES = frozenset(("Dockerfile", "Makefile", "Jenkinsfile", ".gitlab-ci.yml", "docker-compose.yml",
                          "docker-compose.yaml", "compose.yml", "compose.yaml"))
RANGE = re.compile(r"(?P<rev>[A-Za-z0-9._/~^@{}-]+?)(?P<dots>\.\.\.?)HEAD")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
ARTIFACT_STEM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-" + SLUG.pattern + r"(?:-[0-9]+)?")
INTRO_TITLES = frozenset(("context", "kontekst", "goal", "cel", "overview", "summary", "background", "tło", "problem"))
FINDING = re.compile(r"### \[(CRITICAL|HIGH|MEDIUM|LOW)\] ([A-Z]+-\d{3}): (.+)")
TRAILERS = ("Plan", "Task", "QA")
LOG_FORMAT = "%h%x1f%s" + "".join(
    f"%x1f%(trailers:key=Delivery-{key},valueonly,separator=%x1e)" for key in TRAILERS
) + "%x00"
TOKEN = re.compile(
    r"ghp_[A-Za-z0-9]{36}|gh[ousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}|"
    r"sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|"
    r"AIza[0-9A-Za-z_-]{35}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
)
SECRET_NAME = r"password|passwd|pwd|secret|token|api[_-]?key|access_key|private_key|client_secret|credential"
# Start once per run instead of retrying at every character of a long line.
QUOTED_SECRET = re.compile(
    rf"""(?<![\w.-])[\w.-]*(?:{SECRET_NAME})[\w.-]*['"]?\s*[:=]\s*(['"])((?:(?!\1).){{8,}})\1""", re.I
)
UNQUOTED_SECRET = re.compile(rf"""^\s*[\w.-]*(?:{SECRET_NAME})[\w.-]*\s*[:=]\s*([^\s"'#]{{8,}})\s*$""", re.I)
# Consume leading nonletters so punctuation immediately before a scheme still works.
URL_SECRET = re.compile(r"(?<![a-z0-9+.-])[0-9+.-]*[a-z][a-z0-9+.-]*://[^/\s:@]+:([^@\s/]{4,})@", re.I)
VOID_TAGS = frozenset("area base br col embed hr img input link meta param source track wbr".split())
FORBIDDEN_TAGS = frozenset(("script", "link", "iframe", "object", "embed", "base"))
RESOURCE_TAGS = frozenset(("img", "image", "source", "use"))
HREF_ATTRS = frozenset(("href", "xlink:href"))
NAVIGATION_ATTRS = HREF_ATTRS | {"action", "formaction"}
EXTERNAL_RESOURCE_ATTRS = frozenset(("srcset", "poster", "background", "ping"))
UNSAFE_SCHEME = re.compile(r"[\x00-\x20]*(?!(?:https?|mailto):)[a-z][a-z0-9+.-]*:", re.IGNORECASE | re.ASCII)
# Browsers remove ASCII tabs and newlines before interpreting a URL.
URL_IGNORED_CHARS = str.maketrans("", "", "\t\r\n")
SVG_COLOR_ATTRS = frozenset(("fill", "stroke", "stop-color", "color"))
SVG_COLOR = re.compile(r"none|currentColor|url\(#[^\s()]+\)|var\(--[\w-]+\)")
INLINE_CSS = re.compile(r"\\|(?:url|image-set)\(", re.IGNORECASE)
EXTERNAL_CSS = re.compile(r"""@import\b|\bimage-set\(|\burl\((?!\s*['"]?\s*(?:data:|#))""", re.IGNORECASE)
CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\n\r\f])?|\r\n|[\n\r\f]|(.))")
CSP_META = (
    """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; """
    """style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'">"""
)
PROSE_SKIP = frozenset(("code", "pre", "details", "svg", "style"))
OUTLINE_SKIP = frozenset(("head", "style", "svg", "script"))
# Each figure class and its label in the outline; shot holds an img, the others an SVG.
FIGURES = {"diagram": "[diagram]", "mockup": "[mockup]", "shot": "[screenshot]"}
PLACEHOLDER = re.compile(r"\{\{[A-Z0-9_]+\}\}")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
HEADING = re.compile(r" {0,3}(#{1,2})(?:[ \t]+(.*)|$)")


class OverviewError(ValueError):
    """An invalid input or repository state."""


def git(repo: Path, *args: str, required: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=False)
    if result.returncode:
        if required:
            # Git diagnostics can quote arbitrary source text and paths.
            raise OverviewError(f"git {args[0]} failed (exit {result.returncode})")
        return ""
    return result.stdout.decode("utf-8", errors="surrogateescape")


def repo_root(directory: Path | None) -> Path:
    root = git(directory if directory is not None else Path.cwd(), "rev-parse", "--show-toplevel")
    return Path(root.rstrip("\n"))


def resolve_base(repo: Path, word: str | None) -> tuple[str, str, str | None]:
    note = None
    if word is not None:
        match = RANGE.fullmatch(word)
        if match and not match["rev"].startswith("-"):
            rev = match["rev"]
            args = ("merge-base", rev, "HEAD") if match["dots"] == "..." else (
                "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}",
            )
            base = git(repo, *args, required=False).strip()
            if base:
                return base, "range", None
        note = f"Range {word} not found; using the default scope."

    for ref, label in (("refs/remotes/origin/HEAD", "origin/HEAD"), ("main", "main"), ("master", "master")):
        if git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", required=False):
            base = git(repo, "merge-base", "HEAD", ref, required=False).strip()
            if base:
                return base, label, note
            break
    raise OverviewError("no base: no default branch or merge-base failed")


def branch_slug(branch: str, head_short: str) -> str:
    if not branch:
        return f"detached-{head_short}"
    ascii_branch = branch.encode("ascii", errors="ignore").decode("ascii")
    clean = re.sub(r"[^a-z0-9-]", "", ascii_branch.lower().replace("/", "-").replace(" ", "-"))
    return re.sub(r"-+", "-", clean).strip("-")[:60] or f"branch-{head_short}"


def review_report_slug(branch: str) -> str:
    """Match the report filename slug in /code-review:review Step 6."""
    return branch.replace("/", "-").replace(" ", "-").lower()


def nul_fields(text: str) -> list[str]:
    return text.removesuffix("\0").split("\0") if text else []


def classify_area(path: str) -> str:
    parts = Path(path).parts
    name = Path(path)
    if TEST_DIRS.intersection(parts[:-1]) or TEST_NAME.search(name.name):
        return "tests"
    if name.suffix in DOC_EXTENSIONS or parts[0] in ("docs", "doc", "documentation") or name.stem.upper() in DOC_NAMES:
        return "docs"
    if (parts[0] in (".github", ".gitlab", ".circleci", ".av") or name.name in CONFIG_NAMES
            or name.suffix in CONFIG_EXTENSIONS or name.name.startswith(".")):
        return "config"
    return "code"


@dataclass(frozen=True)
class ChangedFile:
    path: str
    old_path: str | None
    status: str
    added: int | None
    deleted: int | None
    area: str

    def paths(self) -> Iterator[str]:
        if self.old_path is not None:
            yield self.old_path
        yield self.path


@dataclass
class Totals:
    files: int = 0
    added: int = 0
    deleted: int = 0

    def include(self, entry: ChangedFile) -> None:
        self.files += 1
        self.added += entry.added or 0
        self.deleted += entry.deleted or 0


def untracked_paths(repo: Path) -> list[str]:
    return nul_fields(git(repo, "ls-files", "-z", "--others", "--exclude-standard"))


def read_worktree_file(path: Path) -> bytes | None:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
            return None
        with path.open("rb") as stream:
            first = stream.read(8192)
            if b"\0" in first:
                return None
            data = first + stream.read(MAX_FILE_BYTES - len(first) + 1)
    except FileNotFoundError:
        return None
    return data if len(data) <= MAX_FILE_BYTES else None


def changed_files(repo: Path, base: str, untracked: list[str]) -> list[ChangedFile]:
    diff = ("-c", "core.quotePath=false", "diff", "-z")
    stats: dict[tuple[str | None, str], tuple[int | None, int | None]] = {}
    fields = iter(nul_fields(git(repo, *diff, "--numstat", "-M", base, "--")))
    for row in fields:
        added, deleted, path = row.split("\t", 2)
        old_path = None
        if not path:
            old_path, path = next(fields), next(fields)
        stats[old_path, path] = (int(added) if added != "-" else None, int(deleted) if deleted != "-" else None)

    files = []
    fields = iter(nul_fields(git(repo, *diff, "--name-status", "-M", base, "--")))
    for status in fields:
        path = next(fields)
        old_path, path = (path, next(fields)) if status.startswith(("R", "C")) else (None, path)
        added, deleted = stats.get((old_path, path), (None, None))
        files.append(ChangedFile(path, old_path, status, added, deleted, classify_area(path)))
    for path in untracked:
        data = read_worktree_file(repo / path)
        added = None if data is None else data.count(b"\n") + int(bool(data) and not data.endswith(b"\n"))
        files.append(ChangedFile(path, None, "A", added, 0, classify_area(path)))
    return files


def uncommitted_paths(repo: Path) -> list[str]:
    fields = iter(nul_fields(git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")))
    paths = set()
    for row in fields:
        paths.add(row[3:])
        if set(row[:2]).intersection("RC"):
            paths.add(next(fields))
    return sorted(path for path in paths if not path.startswith(ARTIFACT_DIRS))


# Git C-quotes tabs, quotes and non-ASCII bytes in patch headers, but separates
# unquoted paths containing spaces from the (empty) timestamp with a tab.
GIT_ESCAPE = re.compile(rb"\\([0-7]{3}|.)")
GIT_ESCAPES = {b"a": b"\a", b"b": b"\b", b"t": b"\t", b"n": b"\n", b"v": b"\v", b"f": b"\f", b"r": b"\r"}


def unescape_git(match: re.Match[bytes]) -> bytes:
    value = match[1]
    return bytes([int(value, 8)]) if len(value) == 3 else GIT_ESCAPES.get(value, value)


def patch_additions(repo: Path, base: str) -> Iterator[tuple[str, str]]:
    patch = git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U0",
                "--src-prefix=a/", "--dst-prefix=b/", base, "--")
    path = ""
    in_hunk = False
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            path, in_hunk = "", False
        elif line.startswith("@@ "):
            in_hunk = True
        elif not in_hunk and line.startswith("+++ "):
            filename = line[4:].split("\t", 1)[0]
            if filename.startswith('"'):
                quoted = filename[1:-1].encode("utf-8", errors="surrogateescape")
                filename = GIT_ESCAPE.sub(unescape_git, quoted).decode("utf-8", errors="surrogateescape")
            path = filename.removeprefix("b/") if filename != "/dev/null" else ""
        elif path and in_hunk and line.startswith("+"):
            yield path, line[1:]


def untracked_lines(repo: Path, paths: Iterator[str]) -> Iterator[tuple[str, str]]:
    for path in paths:
        data = read_worktree_file(repo / path)
        if data is not None:
            for line in data.decode("utf-8", errors="surrogateescape").split("\n"):
                yield path, line


def added_tests(repo: Path, base: str, files: list[ChangedFile], untracked: list[str]) -> list[str]:
    if not files:
        return []
    changed = {entry.path for entry in files}
    test_paths = {entry.path for entry in files if entry.area == "tests"}
    names: dict[str, None] = {}
    for entries in (patch_additions(repo, base), untracked_lines(repo, (path for path in untracked if path in test_paths))):
        for path, line in entries:
            if path not in changed:
                continue
            for pattern in TEST_DEFINITIONS:
                match = pattern.match(line)
                if match is not None:
                    names[match[pattern.groups]] = None
                    if len(names) == 100:
                        return list(names)
                    break
    return list(names)


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    plans: list[str]
    tasks: list[str]
    qa: list[str]


def first(values: list[str]) -> str | None:
    return values[0] if values else None


def scope_commits(repo: Path, base: str) -> list[Commit]:
    revisions = f"{base}..HEAD"
    log = git(repo, "log", "--reverse", "--abbrev=7", f"--format={LOG_FORMAT}", revisions, "--", required=False)
    if log and "%(trailers:" not in log:
        commits = []
        for record in nul_fields(log.rstrip("\n")):
            sha, subject, *values = record.lstrip("\n").split("\x1f", 4)
            commits.append(Commit(sha[:7], subject, *[value.split("\x1e") if value else [] for value in values]))
        return commits

    raw = git(repo, "log", "--reverse", "--abbrev=7", "-z", "--format=%h%x1f%s%x1f%B", revisions, "--")
    commits = []
    for record in nul_fields(raw):
        sha, subject, message = record.split("\x1f", 2)
        last_paragraph = re.split(r"\n\s*\n", message.rstrip())[-1]
        trailer_lines = last_paragraph.splitlines()
        values = [[line.partition(":")[2].strip() for line in trailer_lines
                   if line.casefold().startswith(f"delivery-{key.lower()}:")] for key in TRAILERS]
        commits.append(Commit(sha[:7], subject, *values))
    return commits


def plan_intro(text: str) -> str | None:
    section = re.search(r"(?m)^## (.+)$", text)
    for match in re.finditer(r"(?m)^## (.+)$", text):
        if match[1].strip().casefold() in INTRO_TITLES:
            body = re.split(r"(?m)^#{1,6} ", text[match.end():], maxsplit=1)[0]
            break
    else:
        title = re.search(r"(?m)^# .+$", text)
        body = text[title.end():section.start() if section is not None else len(text)] if title else ""
    intro = " ".join(body.split())
    if len(intro) > 1200:
        prefix = intro[:1199]
        intro = (prefix.rsplit(" ", 1)[0] if " " in prefix and intro[1199] != " " else prefix).rstrip() + "…"
    return intro or None


def parse_findings(text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        if line.startswith(("### ", "## ")) or line.strip() == "---":
            match = FINDING.fullmatch(line)
            current = None
            if match:
                severity, identifier, title = match.groups()
                current = {"id": identifier, "severity": severity, "title": title, "status": "open"}
                findings.append(current)
        elif current is not None and line.startswith("**Status:** "):
            current["status"] = line.removeprefix("**Status:** ").strip()
            current = None
    return findings


def section_bullets(text: str, heading: str) -> list[str]:
    lines = iter(text.splitlines())
    for line in lines:
        if line.rstrip() == heading:
            break
    else:
        return []
    bullets = []
    for line in lines:
        if re.match(r"^#{1,6} ", line):
            break
        if line.startswith("- "):
            bullets.append(line)
    return bullets


def input_error(repo: Path, path: Path) -> str | None:
    if path.is_absolute():
        return "absolute path"
    if ".." in path.parts:
        return "parent path segment"
    local = repo
    for part in path.parts:
        local /= part
        if local.is_symlink():
            return "symbolic link"
    return None if local.is_file() else "not a regular file"


def read_input(repo: Path, name: str, kind: str, errors: list[str]) -> str | None:
    path = Path(name)
    try:
        reason = input_error(repo, path)
        if reason is None:
            return (repo / path).read_text(encoding="utf-8")
    except (OSError, UnicodeError, ValueError):
        reason = "could not read file"
    errors.append(f"{kind} {name} rejected: {reason}")
    return None


def direct_markdown(paths: Iterator[str], parent: str) -> Iterator[str]:
    return (path for path in paths if Path(path).parent.as_posix() == parent and path.endswith(".md"))


def newest_input(repo: Path, candidates: Iterator[str]) -> str | None:
    newest: tuple[int, str] | None = None
    for name in candidates:
        try:
            info = (repo / name).lstat()
        except FileNotFoundError:
            continue
        candidate = (info.st_mtime_ns, name)
        if not stat.S_ISDIR(info.st_mode) and (newest is None or candidate > newest):
            newest = candidate
    return None if newest is None else newest[1]


def discover_inputs(
    repo: Path, branch: str, slug: str, files: list[ChangedFile], commits: list[Commit],
    explicit_plans: list[str], review: str | None, qa: str | None,
) -> dict[str, object]:
    errors: list[str] = []
    plans = []
    plan_paths = explicit_plans or [path for commit in commits for path in commit.plans]
    if not explicit_plans:
        plan_paths.extend(direct_markdown(
            (entry.path for entry in files if entry.status != "D"), "docs/plans",
        ))
    for name in dict.fromkeys(plan_paths):
        text = read_input(repo, name, "plan", errors)
        if text is not None:
            title = re.search(r"(?m)^# (.*)$", text)
            plans.append({"path": name, "title": title[1].strip() if title else None,
                          "intro": plan_intro(text), "tasks": re.findall(r"(?m)^### (Task \d+: .+)$", text)})

    if review is None:
        directory = repo / "docs/reviews"
        report_slugs = dict.fromkeys((review_report_slug(branch), slug))
        names = "|".join(re.escape(name) for name in report_slugs if name)
        pattern = re.compile(rf"\d{{4}}-\d{{2}}-\d{{2}}-(?:{names})(?:-\d+)?\.md")
        if directory.is_dir() and not (repo / "docs").is_symlink() and not directory.is_symlink():
            candidates = (path.relative_to(repo).as_posix() for path in directory.iterdir() if pattern.fullmatch(path.name))
            review = newest_input(repo, candidates)
    if qa is None:
        qa = next((commit.qa[0] for commit in reversed(commits) if commit.qa), None)
        if qa is None:
            qa = newest_input(repo, direct_markdown((entry.path for entry in files), "docs/testing/reports"))

    inputs: dict[str, object] = {"plans": plans, "review": None, "qa": None, "errors": errors}
    for kind, name, heading, key in (("review", review, "### Checks", "checks"), ("qa", qa, "## Summary", "summary")):
        if name is not None and name != "none":
            text = read_input(repo, name, kind, errors)
            if text is not None:
                inputs[kind] = {"path": name, key: section_bullets(text, heading), "findings": parse_findings(text)}
    return inputs


def choose_mode(totals: Totals) -> str:
    return "short" if totals.files <= SHORT_MAX_FILES and totals.added + totals.deleted <= SHORT_MAX_LINES else "full"


def scope(repo: Path, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
    base, source, note = resolve_base(repo, args.range)
    output: dict[str, object] = {"base": base, "base_short": base[:7]}
    untracked = untracked_paths(repo)
    all_files = changed_files(repo, base, untracked)
    if not all_files:
        return 3, {"empty": True, **output}

    files = [entry for entry in all_files if not all(path.startswith(ARTIFACT_DIRS) for path in entry.paths())]
    totals = Totals()
    areas = {area: Totals() for area in AREAS}
    for entry in files:
        totals.include(entry)
        areas[entry.area].include(entry)

    head = git(repo, "rev-parse", "HEAD").strip()
    branch = git(repo, "branch", "--show-current").removesuffix("\n")
    slug = branch_slug(branch, head[:7])
    commits = scope_commits(repo, base)
    output.update(base_source=source, range_note=note, head=head, head_short=head[:7], branch=branch, slug=slug,
                  date=date.today().isoformat(), commits=[{"sha": commit.sha, "subject": commit.subject,
                  "plan": first(commit.plans), "task": first(commit.tasks)} for commit in commits[:200]],
                  commits_truncated=len(commits) > 200, files=[asdict(entry) for entry in files],
                  excluded_artifacts=len(all_files) - len(files), totals=asdict(totals),
                  areas={area: asdict(value) for area, value in areas.items()}, uncommitted=uncommitted_paths(repo),
                  tests_added=added_tests(repo, base, files, untracked), mode=choose_mode(totals),
                  inputs=discover_inputs(repo, branch, slug, all_files, commits, args.plan, args.review, args.qa))
    return 0, output


def output_directory(repo: Path) -> Path:
    directory = repo
    for part in OUTPUT_DIR.parts:
        directory /= part
        if directory.is_symlink():
            raise OverviewError(f"{OUTPUT_DIR}/ must not contain a symbolic link")
    return directory


def require_ignored_artifacts(repo: Path, outputs: tuple[Path, Path]) -> None:
    for output in outputs:
        result = subprocess.run(["git", "check-ignore", "-q", "--", output.as_posix()],
                                cwd=repo, capture_output=True, check=False)
        if result.returncode:
            raise OverviewError(f"{OUTPUT_DIR}/ is not ignored by git")


def allocate_paths(repo: Path, slug: str, day: str) -> dict[str, str]:
    if not SLUG.fullmatch(slug):
        raise OverviewError("invalid slug")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
        raise OverviewError("invalid date: expected YYYY-MM-DD")
    date.fromisoformat(day)

    directory = output_directory(repo)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with (directory / ".gitignore").open("x", encoding="utf-8") as ignore:
            ignore.write(IGNORE_TEXT)
    except FileExistsError:
        pass

    stem = f"{day}-{slug}"
    sequence = 1
    while True:
        suffix = "" if sequence == 1 else f"-{sequence}"
        html = OUTPUT_DIR / f"{stem}{suffix}-overview.html"
        pr = OUTPUT_DIR / f"{stem}{suffix}-pr.md"
        if not any(os.path.lexists(repo / output) for output in (html, pr)):
            break
        sequence += 1

    require_ignored_artifacts(repo, (html, pr))
    assets = Path(__file__).resolve().parents[1]
    return {"dir": OUTPUT_DIR.as_posix(), "html": html.as_posix(), "pr": pr.as_posix(),
            "html_abs": str(repo / html), "pr_abs": str(repo / pr),
            "template": str(assets / "template.html"), "example": str(assets / "example.html")}


@dataclass
class Element:
    tag: str
    attrs: dict[str, str]
    line: int
    children: list[Element | str] = field(default_factory=list)
    is_csp: bool = False

    def has_class(self, name: str) -> bool:
        return name in self.attrs.get("class", "").split()

    def leading_element(self) -> Element | None:
        # Non-whitespace text can implicitly start a browser's body before <head>.
        for child in self.children:
            if isinstance(child, Element):
                return child
            if child.strip(" \t\n\r\f"):
                break
        return None

    def elements(self, tag: str = "", css_class: str = "") -> Iterator[Element]:
        for child in self.children:
            if isinstance(child, Element):
                if (not tag or child.tag == tag) and (not css_class or child.has_class(css_class)):
                    yield child
                yield from child.elements(tag, css_class)

    def has(self, tag: str = "", css_class: str = "") -> bool:
        return next(self.elements(tag, css_class), None) is not None

    def text(self, skip: frozenset[str] = frozenset(), *, skip_class: str = "") -> str:
        return "".join(child if isinstance(child, str) else child.text(skip, skip_class=skip_class)
                       for child in self.children
                       if isinstance(child, str) or (child.tag not in skip
                                                    and (not skip_class or not child.has_class(skip_class))))


class OverviewHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.root = Element("", {}, 1)
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes: dict[str, str] = {}
        for name, value in attrs:
            attributes.setdefault(name, value or "")
        element = Element(tag, attributes, self.getpos()[0],
                          is_csp=tag == "meta" and self.get_starttag_text() == CSP_META)
        self.stack[-1].children.append(element)
        if tag not in VOID_TAGS:
            self.stack.append(element)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def parse_html(html: str) -> Element:
    parser = OverviewHTML()
    parser.feed(html)
    parser.close()
    return parser.root


def normalize(text: str) -> str:
    return " ".join(text.split())


def css_escape_value(match: re.Match[str]) -> str:
    digits, character = match.groups()
    if digits is None:
        return character or ""
    codepoint = int(digits, 16)
    if codepoint == 0 or 0xD800 <= codepoint <= 0xDFFF or codepoint > 0x10FFFF:
        return "\ufffd"
    return chr(codepoint)


def safety_problems(
    element: Element, csp: Element | None, section: str = "document", svg: bool = False,
) -> Iterator[str]:
    tag = element.tag
    svg = svg or tag == "svg"
    if element.attrs.get("id") in FULL_IDS:
        section = f"#{element.attrs['id']}"
    if tag in FORBIDDEN_TAGS:
        yield f"{section}: forbidden <{tag}>"
    if tag == "meta" and "http-equiv" in element.attrs and element is not csp:
        yield f"{section}: forbidden meta http-equiv"
    for name, value in element.attrs.items():
        if name.startswith("on"):
            yield f"{section}: event handler attribute {name}"
        elif name in EXTERNAL_RESOURCE_ATTRS:
            yield f"{section}: external resource attribute {name}"
        elif name == "style" and INLINE_CSS.search(value):
            yield f"{section}: unsafe inline CSS"
        elif name == "src" or (tag in RESOURCE_TAGS and name in HREF_ATTRS):
            if not value.startswith(("data:", "#")):
                yield f"{section}: external resource in <{tag}>"
        elif name in NAVIGATION_ATTRS and UNSAFE_SCHEME.match(value.translate(URL_IGNORED_CHARS)):
            yield f"{section}: unsafe URL scheme in {name}"
    if tag == "style":
        css = element.text()
        if "\\" in css:
            css = CSS_ESCAPE.sub(css_escape_value, css)
        if EXTERNAL_CSS.search(css):
            yield f"{section}: external CSS resource"
    if svg and ("style" in element.attrs or any(not SVG_COLOR.fullmatch(element.attrs[name])
                                               for name in SVG_COLOR_ATTRS.intersection(element.attrs))):
        yield f"{section}: SVG must use classes or color tokens, not inline colors or styles"
    for child in element.children:
        if isinstance(child, Element):
            yield from safety_problems(child, csp, section, svg)


def rule_verdicts(root: Element) -> Counter[str]:
    """Count the valid verdicts on the cards in #rules."""
    rules = next((node for node in root.elements() if node.attrs.get("id") == "rules"), None)
    if rules is None:
        return Counter()

    return Counter(verdict for card in rules.elements("article", "rule")
                   if (verdict := card.attrs.get("data-verdict", "")) in RULE_VERDICTS)


def risk_text(element: Element) -> str:
    # Keep words in separate paragraphs apart, even when the markup has no whitespace.
    text = "".join(child if isinstance(child, str) else risk_text(child) for child in element.children)
    return f" {text} " if element.tag in ("br", "div", "h3", "li", "p") else text


def rule_problems(cards: list[Element], summary: Element | None, risks: Element | None) -> Iterator[str]:
    order: list[tuple[int, int]] = []
    has_violation = False
    risk_cards = [
        (risk_text(risk), any(chip.has_class("bad") for chip in risk.elements(css_class="chip")))
        for risk in risks.elements("article", "risk")
    ] if risks is not None else []

    for index, card in enumerate(cards, start=1):
        prefix = f"#rules card {index}"
        status = card.attrs.get("data-status", "")
        verdict = card.attrs.get("data-verdict", "")
        violated = verdict == "violated"
        has_violation |= violated

        if status not in RULE_STATUSES or not card.has("p", "rule-text"):
            yield f"{prefix} needs a valid data-status and p.rule-text"
        if verdict not in RULE_VERDICTS:
            yield f"{prefix} needs a valid data-verdict"
        elif status in RULE_STATUSES:
            order.append((RULE_VERDICTS.index(verdict), STATUS_ORDER.index(status)))
        if not card.has(css_class="evidence"):
            yield f"{prefix} needs .evidence"
        rule_id = next((text for node in card.elements("span", "rule-id") if (text := normalize(node.text()))), "")
        if not rule_id:
            yield f"{prefix} needs a nonempty span.rule-id"
        if violated and card.attrs.get("data-origin") not in RULE_ORIGINS:
            yield f"{prefix} needs a valid data-origin"

        if rule_id and verdict in ("violated", "at-risk"):
            mentions_rule = re.compile(rf"\b{re.escape(rule_id)}\b").search
            if not any((high or not violated) and mentions_rule(text) for text, high in risk_cards):
                if violated:
                    yield f"#risks needs a High risk naming violated rule {rule_id}"
                else:
                    yield f"#risks needs a risk naming at-risk rule {rule_id}"

    if order != sorted(order):
        yield "#rules cards must be sorted by verdict, then status"
    has_bad_callout = summary is not None and any(
        node.has_class("bad") for node in summary.elements(css_class="callout")
    )
    if has_violation and not has_bad_callout:
        yield "#summary needs a .callout.bad for violated rules"
    elif has_bad_callout and not has_violation:
        yield "#summary has a .callout.bad without any violated rule"


def check_html(root: Element, html: str, mode: str) -> list[str]:
    layout = next(root.elements("html"), None)
    head = layout.leading_element() if layout is not None and root.leading_element() is layout else None
    head_start = head.leading_element() if head is not None and head.tag == "head" else None
    csp = head_start if head_start is not None and head_start.is_csp else None
    problems = list(safety_problems(root, csp))
    if csp is None:
        problems.append("HTML must begin <head> with the template Content-Security-Policy meta tag")
    if layout is None or layout.attrs.get("data-overview-mode") != mode:
        problems.append(f"HTML data-overview-mode must be {mode}")
    if layout is not None and not layout.attrs.get("lang", "").strip():
        problems.append("HTML must declare its language with lang")

    if (match := PLACEHOLDER.search(html)) is not None:
        line = html.count("\n", 0, match.start()) + 1
        marker = next((node for node in root.elements() if node.line == line and node.attrs.get("id") in FULL_IDS), None)
        if marker is None:
            marker = max((node for node in root.elements() if node.line <= line and node.attrs.get("id") in FULL_IDS),
                         key=lambda node: node.line, default=None)
        location = f" in #{marker.attrs['id']}" if marker is not None else ""
        problems.append(f"HTML contains an unfilled placeholder{location}")

    required = FULL_IDS if mode == "full" else SHORT_IDS
    sections: dict[str, Element] = {}
    for node in root.elements():
        identifier = node.attrs.get("id", "")
        if identifier in FULL_IDS:
            sections.setdefault(identifier, node)
    seen = tuple(identifier for identifier in sections if identifier in required)
    for identifier in required:
        if identifier not in sections:
            problems.append(f"missing #{identifier}")
    if seen != tuple(identifier for identifier in required if identifier in sections):
        problems.append("HTML sections are out of order: " + ", ".join(f"#{identifier}" for identifier in seen))

    for identifier, section in sections.items():
        if identifier not in required:
            problems.append(f"#{identifier} is only allowed in full mode")
            continue
        tag = {"summary": "header", "toc": "nav", "sources": "footer"}.get(identifier, "section")
        if section.tag != tag or any(child.attrs.get("id") in FULL_IDS for child in section.elements()):
            problems.append(f"#{identifier} must be a non-nested <{tag}> section")
        if tag == "section" and not section.has("p", "answer"):
            problems.append(f"#{identifier} needs p.answer")

    summary = sections.get("summary")
    if summary is not None:
        facts = next(summary.elements(css_class="facts"), None)
        if not (summary.has("h1") and summary.has("p", "lead") and facts is not None
                and sum(1 for _ in facts.elements(css_class="fact")) == 4):
            problems.append("#summary needs h1, p.lead and four .facts .fact tiles")
    what = sections.get("what")
    if mode == "full" and what is not None and not what.has("table", "cmp"):
        problems.append("#what needs table.cmp")
    for identifier, section in sections.items():
        for figure in section.elements("figure"):
            problems.extend(figure_problems(figure, identifier))
    rules = sections.get("rules")
    cards = list(rules.elements("article", "rule")) if rules is not None else []
    if rules is not None and not cards and not rules.has("p", "none"):
        problems.append("#rules needs article.rule or p.none")
    problems.extend(rule_problems(cards, summary, sections.get("risks")))
    policies = sections.get("policies")
    if policies is not None and not (policies.has("table", "policy-matrix") or policies.has("p", "none")):
        problems.append("#policies needs table.policy-matrix or p.none")
    return problems


def figure_problems(figure: Element, section: str) -> list[str]:
    kinds = [kind for kind in FIGURES if figure.has_class(kind)]
    if len(kinds) != 1:
        return [f"#{section} figure needs exactly one class of diagram, mockup or shot"]
    kind = kinds[0]
    problems = []
    if kind == "shot":
        if not any(image.attrs.get("alt", "").strip() for image in figure.elements("img")):
            problems.append(f"#{section} figure.shot needs an img with alt text")
    elif not figure.has("svg"):
        problems.append(f"#{section} figure.{kind} needs an SVG")
    caption = next(figure.elements("figcaption"), None)
    if caption is None or not caption.text().strip():
        problems.append(f"#{section} figure.{kind} needs a nonempty figcaption")
    return problems


def check_terms(root: Element) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    warnings: list[str] = []

    def visit(element: Element, section: str, parent_is_term: bool) -> None:
        identifier = element.attrs.get("id", "")
        if identifier in FULL_IDS:
            section = f"#{identifier}"
        elif identifier == "glossary":
            problems.append("#glossary is replaced by inline .term definitions")

        is_term = element.has_class("term")
        if is_term:
            definitions = [child for child in element.children
                           if isinstance(child, Element) and child.has_class("def")]
            if len(definitions) != 1 or not definitions[0].text().strip():
                label = " ".join(element.text(skip_class="def").split(maxsplit=5)[:5])
                problems.append(f'{section}: .term "{label}" needs one nonempty .def')
        if element.has_class("def"):
            if not parent_is_term:
                problems.append(f"{section}: .def must sit directly inside a .term")
            if len(element.text().split()) > MAX_DEF_WORDS:
                warnings.append(f".def in {section} exceeds {MAX_DEF_WORDS} words")

        for child in element.children:
            if isinstance(child, Element):
                visit(child, section, is_term)

    visit(root, "document", False)
    return problems, warnings


def hide_inline_code(line: str) -> str:
    runs = list(re.finditer(r"`+", line))
    output = []
    cursor = start = 0
    while start < len(runs):
        opening = runs[start]
        for end in range(start + 1, len(runs)):
            closing = runs[end]
            if len(opening[0]) == len(closing[0]):
                output.append(line[cursor:opening.start()])
                cursor = closing.end()
                start = end + 1
                break
        else:
            start += 1
    return " ".join([*output, line[cursor:]])


def check_pr(markdown: str) -> tuple[list[str], Counter[str]]:
    """Return PR section problems and count verdicts from its rule bullets."""
    problems = []
    verdicts: Counter[str] = Counter()
    headings: list[list[str]] = []
    fence = ""
    if PLACEHOLDER.search(markdown):
        problems.append("PR contains an unfilled placeholder")
    for number, line in enumerate(markdown.splitlines(), start=1):
        fence_match = FENCE.fullmatch(line)
        if fence:
            if fence_match is not None and fence_match[1].startswith(fence) and not fence_match[2].strip():
                fence = ""
            elif line.strip() and headings:
                headings[-1].append(line)
            continue
        if fence_match is not None:
            fence = fence_match[1]
            if re.match(r"\s*mermaid\b", fence_match[2], re.I):
                problems.append(f"PR line {number}: Mermaid blocks are forbidden")
            continue
        heading = HEADING.fullmatch(line)
        if heading:
            headings.append([line])
            continue
        if line.strip() and headings:
            headings[-1].append(line)
            if headings[-1][0] == "## What must stay true" and line.startswith("- "):
                if (match := PR_RULE_BULLET.match(line)) is not None:
                    verdicts[PR_VERDICTS[match[1]]] += 1
                else:
                    problems.append(f"PR What must stay true line {number}: invalid rule bullet")
        prose = hide_inline_code(line)
        if re.search(r"<[A-Za-z!/]|!\[", prose):
            problems.append(f"PR line {number}: HTML and images are forbidden")
        if re.match(r"\s*(?:\||- \[[ xX]\])", line):
            problems.append(f"PR line {number}: tables and task lists are forbidden")
    if tuple(section[0] for section in headings) != tuple(f"## {name}" for name in PR_HEADINGS):
        problems.append("PR must have exactly these headings in order: " + ", ".join(PR_HEADINGS))
    elif any(len(section) == 1 for section in headings):
        for section in headings:
            if len(section) == 1:
                problems.append(f"PR section {section[0]} is empty")
    return problems, verdicts


def readability_warnings(element: Element, section: str = "document") -> Iterator[str]:
    if element.tag in PROSE_SKIP or element.has_class("def") or element.attrs.get("id") == "sources":
        return
    if element.attrs.get("id") in FULL_IDS:
        section = element.attrs["id"]
    if element.tag in ("p", "li", "dd", "td"):
        text = normalize(element.text(PROSE_SKIP, skip_class="def"))
        sentences = [sentence for sentence in re.split(r"(?<=[.!?])\s+", text) if sentence]
        for sentence in sentences:
            words = sentence.split()
            if len(words) > MAX_SENTENCE_WORDS:
                yield f'long sentence in #{section}: "{" ".join(words[:8])}…"'
        if element.tag == "p":
            if element.has_class("answer") and len(sentences) > 2:
                yield f"p.answer in #{section} has more than two sentences"
            if element.has_class("lead") and len(text.split()) > MAX_LEAD_WORDS:
                yield f"p.lead in #{section} exceeds {MAX_LEAD_WORDS} words"
            if element.has_class("rule-text") and len(text.split()) > MAX_RULE_WORDS:
                yield f"p.rule-text in #{section} exceeds {MAX_RULE_WORDS} words"
    for child in element.children:
        if isinstance(child, Element):
            yield from readability_warnings(child, section)


def secrets_in_line(path: str, line: str) -> Iterator[str]:
    for match in TOKEN.finditer(line):
        yield match[0]
    for match in QUOTED_SECRET.finditer(line):
        yield match[2]
    name = Path(path)
    if name.name == ".env" or name.name.startswith(".env.") or name.suffix.lower() in (".yaml", ".yml"):
        match = UNQUOTED_SECRET.fullmatch(line)
        if match:
            yield match[1]
    for match in URL_SECRET.finditer(line):
        yield match[1]


def secret_candidates(repo: Path, base: str, outputs: tuple[Path, Path]) -> dict[str, str]:
    excluded = {output.resolve() for output in outputs}
    paths = (path for path in untracked_paths(repo) if repo / path not in excluded)
    candidates = {}
    for entries in (patch_additions(repo, base), untracked_lines(repo, paths)):
        for path, line in entries:
            for value in secrets_in_line(path, line):
                if not value.startswith(("$", "<", "{", "%")) and "REDACTED" not in value:
                    candidates.setdefault(value, path)
    return candidates


def masked(value: str) -> str:
    # URL passwords can be only four characters long; never print one whole.
    return value[:min(4, len(value) - 1)] + "…[REDACTED]"


def final_artifact_paths(repo: Path, html: Path, pr: Path) -> tuple[Path, Path]:
    directory = output_directory(repo)
    error_message = "--final accepts only artifacts allocated by paths"
    stems = []
    for path, suffix in ((html, "-overview.html"), (pr, "-pr.md")):
        candidate = path if path.is_absolute() else repo / path
        stem = candidate.name.removesuffix(suffix)
        if stem == candidate.name or not ARTIFACT_STEM.fullmatch(stem):
            raise OverviewError(error_message)
        try:
            parent = candidate.parent.resolve()
        except RuntimeError as error:
            raise OverviewError(error_message) from error
        if parent != directory or not stat.S_ISREG((directory / candidate.name).lstat().st_mode):
            raise OverviewError(error_message)
        stems.append(stem)
    if stems[0] != stems[1]:
        raise OverviewError(error_message)

    relative_paths = OUTPUT_DIR / html.name, OUTPUT_DIR / pr.name
    require_ignored_artifacts(repo, relative_paths)
    return repo / relative_paths[0], repo / relative_paths[1]


def print_check(repo: Path, args: argparse.Namespace) -> int:
    if not re.fullmatch(r"[a-fA-F0-9]{7,64}", args.base):
        raise OverviewError("--base must be a commit SHA")
    base = git(repo, "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}", required=False).strip()
    if not base:
        raise OverviewError("--base does not resolve to a commit")
    paths = final_artifact_paths(repo, args.html, args.pr) if args.final else (args.html, args.pr)
    html, markdown = (path.read_text(encoding="utf-8") for path in paths)
    root = parse_html(html)
    candidates = secret_candidates(repo, base, paths)
    pr_problems, pr_counts = check_pr(markdown)
    term_problems, term_warnings = check_terms(root)
    problems = check_html(root, html, args.mode) + term_problems + pr_problems
    html_counts = rule_verdicts(root)
    if html_counts != pr_counts:
        html_totals = {verdict: html_counts[verdict] for verdict in RULE_VERDICTS}
        pr_totals = {verdict: pr_counts[verdict] for verdict in RULE_VERDICTS}
        problems.append(f"PR What must stay true verdict counts differ: HTML {html_totals}; PR {pr_totals}")
    for path, contents in zip(paths, (html, markdown)):
        if "PRIVATE KEY-----" in contents:
            problems.append(f"private key marker appears in {path}")
        for value, source in candidates.items():
            if value in contents:
                problems.append(f"secret from {source} appears in {path}: {masked(value)}")

    redactions = re.compile("|".join(re.escape(value) for value in sorted(candidates, key=len, reverse=True))) if candidates else None

    def emit(line: str) -> None:
        print(redactions.sub(lambda match: masked(match[0]), line) if redactions is not None else line)

    for problem in problems:
        emit(f"problem: {problem}")
    for warning in chain(readability_warnings(root), term_warnings):
        emit(f"warning: {warning}")
    if not problems:
        print("check: ok")
        return 0
    if args.final:
        failed = False
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                failed = True
        if failed:
            emit("error: could not delete rejected artifacts")
            return 2
        emit("deleted: " + " ".join(path.relative_to(repo).as_posix() for path in paths))
    return 1


def outline_text(element: Element) -> str:
    parts = []
    is_term = element.has_class("term")
    for child in element.children:
        if isinstance(child, str):
            parts.append(child)
        elif child.tag not in OUTLINE_SKIP:
            if is_term and child.has_class("def"):
                parts.append(f" [{normalize(child.text(OUTLINE_SKIP))}]")
            else:
                parts.append(outline_text(child))

    return "".join(parts)


def outline_lines(element: Element) -> Iterator[str]:
    tag = element.tag
    if tag in OUTLINE_SKIP:
        return
    if tag == "figure" and (kind := next((kind for kind in FIGURES if element.has_class(kind)), None)) is not None:
        caption = next(element.elements("figcaption"), None)
        yield FIGURES[kind] + (" " + normalize(outline_text(caption)) if caption is not None else "")
        return
    if tag == "tr":
        yield " | ".join(normalize(outline_text(cell)) for cell in element.children
                         if isinstance(cell, Element) and cell.tag in ("th", "td"))
        return
    if tag == "dl":
        term = ""
        for child in element.children:
            if isinstance(child, Element) and child.tag == "dt":
                term = normalize(outline_text(child))
            elif isinstance(child, Element) and child.tag == "dd":
                yield f"{term}: {normalize(outline_text(child))}"
        return
    prefixes = {"h1": "# ", "h2": "## ", "h3": "### ", "li": "- ", "summary": "▸ "}
    if tag in prefixes or tag in ("p", "pre", "figcaption"):
        text = normalize(outline_text(element))
        if text:
            yield prefixes.get(tag, "") + text
        return

    inline = []
    for child in element.children:
        if isinstance(child, str):
            inline.append(child)
        elif child.tag in ("a", "b", "code", "em", "small", "span", "strong"):
            inline.append(outline_text(child))
        else:
            text = normalize(" ".join(inline))
            if text:
                yield text
            inline.clear()
            yield from outline_lines(child)
    text = normalize(" ".join(inline))
    if text:
        yield text


def html_to_text(html: str) -> str:
    return "\n\n".join(line for line in outline_lines(parse_html(html)) if line)


class PreviewHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def list_directory(self, path: str) -> None:
        self.send_error(404)

    def send_head(self) -> BinaryIO | None:
        # A loopback listener must not serve requests for a rebound DNS name.
        port = self.server.server_port
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0] not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.send_error(404)
            return None

        root = Path(self.directory)
        try:
            url_path = unquote(urlsplit(self.path).path)
            target = Path(self.translate_path(self.path))
            # Check index files too: the default handler follows their links.
            indexes = (target / "index.html", target / "index.htm") if target.is_dir() else ()
            if ".." not in url_path.split("/") and all(
                candidate.resolve().is_relative_to(root) for candidate in (target, *indexes)
            ):
                return super().send_head()
        except (OSError, RuntimeError, ValueError):
            pass
        self.send_error(404)
        return None


def ignore_browser_output(repo: Path) -> bool:
    """Give Playwright MCP's output directory its own .gitignore unless it has one.

    Files git already tracks there stay tracked. Returns whether git ignores the files the browser writes there.
    """
    def ignored() -> bool:
        probe = (BROWSER_OUTPUT_DIR / "page.png").as_posix()
        return subprocess.run(["git", "check-ignore", "-q", "--", probe],
                              cwd=repo, capture_output=True, check=False).returncode == 0

    if ignored():
        return True
    directory = repo / BROWSER_OUTPUT_DIR
    if not os.path.lexists(directory):
        directory.mkdir()
    if directory.is_dir() and not directory.is_symlink():
        try:
            with (directory / ".gitignore").open("x", encoding="utf-8") as ignore:
                ignore.write(BROWSER_IGNORE_TEXT)
        except FileExistsError:
            pass
    return ignored()


def serve(repo: Path, ttl: int) -> dict[str, object]:
    if not hasattr(os, "fork"):
        raise OverviewError("serve requires os.fork")
    directory = output_directory(repo)
    if not directory.is_dir():
        raise OverviewError(f"serve requires an existing {OUTPUT_DIR}/ directory")
    if not 1 <= ttl <= 3600:
        raise OverviewError("--ttl must be between 1 and 3600 seconds")
    browser_output = {"dir": BROWSER_OUTPUT_DIR.as_posix(), "ignored": ignore_browser_output(repo)}

    handler = partial(PreviewHandler, directory=str(directory))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        ready_read, ready_write = os.pipe()
        try:
            pid = os.fork()
        except OSError:
            os.close(ready_read)
            os.close(ready_write)
            raise
        if pid == 0:
            os.close(ready_read)
            try:
                os.setsid()
                with Path(os.devnull).open("rb+") as null:
                    for fd in (0, 1, 2):
                        os.dup2(null.fileno(), fd)
                os.write(ready_write, b"1")
                os.close(ready_write)
                deadline = time.monotonic() + ttl
                while (remaining := deadline - time.monotonic()) > 0:
                    server.timeout = remaining
                    server.handle_request()
            except OSError:
                os._exit(2)
            finally:
                server.server_close()
            os._exit(0)

        os.close(ready_write)
        try:
            ready = os.read(ready_read, 1)
        finally:
            os.close(ready_read)
        if not ready:
            os.waitpid(pid, 0)
            raise OverviewError("preview server did not start")
        return {"url": f"http://127.0.0.1:{server.server_port}/", "pid": pid, "browser_output": browser_output}


class Parser(argparse.ArgumentParser):
    json_errors = False

    def error(self, message: str) -> None:
        print(json.dumps({"error": message}) if self.json_errors else f"error: {message}")
        self.exit(2)


def parse_args() -> argparse.Namespace:
    parser = Parser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    scope_parser = subcommands.add_parser("scope")
    scope_parser.add_argument("--range")
    scope_parser.add_argument("--plan", action="append", default=[])
    scope_parser.add_argument("--review")
    scope_parser.add_argument("--qa")
    paths = subcommands.add_parser("paths")
    paths.add_argument("--slug", required=True)
    paths.add_argument("--date", default=date.today().isoformat())
    check = subcommands.add_parser("check")
    check.add_argument("--base", required=True)
    check.add_argument("--mode", choices=("short", "full"), required=True)
    check.add_argument("--final", action="store_true")
    check.add_argument("html", type=Path)
    check.add_argument("pr", type=Path)
    text = subcommands.add_parser("text")
    text.add_argument("html", type=Path)
    server = subcommands.add_parser("serve")
    server.json_errors = True
    for with_repo in (scope_parser, paths, check, server):
        with_repo.add_argument("--repo", type=Path)
    server.add_argument("--ttl", type=int, default=600)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.command == "text":
            print(html_to_text(args.html.read_text(encoding="utf-8")))
        elif args.command == "serve":
            print(json.dumps(serve(repo_root(args.repo), args.ttl)))
        else:
            repo = repo_root(args.repo)
            if args.command == "scope":
                code, payload = scope(repo, args)
                print(json.dumps(payload))
                return code
            if args.command == "paths":
                print(json.dumps(allocate_paths(repo, args.slug, args.date)))
            else:
                return print_check(repo, args)
    except (OSError, ValueError, RecursionError, AssertionError) as error:
        message = str(error)
        if args.command == "check" and not isinstance(error, OverviewError):
            # Do not echo artifact text or paths from reader/parser exceptions.
            message = "could not read or parse overview artifacts"
        if args.command in ("scope", "paths", "serve"):
            print(json.dumps({"error": message}))
        else:
            print(f"error: {message}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
