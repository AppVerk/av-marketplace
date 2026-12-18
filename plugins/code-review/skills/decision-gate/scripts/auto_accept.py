#!/usr/bin/env python3
"""Stdlib-only JSON interface for code-review's [code-review] policy: auto-accept and the after-review action."""
from __future__ import annotations

import argparse
from collections import deque
from collections.abc import Iterator
from collections.abc import Mapping
from collections.abc import Sequence
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from typing import cast
from typing import NoReturn

# Check before importing tomllib through av_config, so older interpreters get
# the actionable version error rather than an import traceback.
if sys.version_info < (3, 11):
    print(json.dumps({
        "error": "Error: the code-review auto-accept engine needs Python 3.11 or newer "
        f"(found {sys.version_info.major}.{sys.version_info.minor})",
    }, sort_keys=True))
    raise SystemExit(2)

from av_config.errors import ConfigError
from av_config.errors import InvalidConfig
from av_config.files import Configuration
from av_config.sources import mask
from av_config.trust import canonical_hash
from av_config.trust import TrustStore

TABLE = "code-review"
AUTO_ACCEPT = "auto_accept_min_confidence"
GATE = "auto_accept_gate"
GATES = ("analyst", "decision-model")
AFTER_REVIEW = "after_review"
ACTIONS = ("ask", "fix-all", "fix-report", "none")
OVERVIEW = "overview_after_review"
USER_KEYS = {AUTO_ACCEPT, GATE, AFTER_REVIEW, OVERVIEW}
FLOOR = 70
VALUE_SOURCE_KEYS = re.compile(
    r"env\.(?:secrets|values)\.[A-Za-z_][A-Za-z0-9_]*|env\.stores\.[A-Za-z_][A-Za-z0-9_]*\.password"
)
DOC_SUFFIXES = {".md", ".mdx", ".rst", ".adoc"}
DOC_DIRS = {"docs", "doc"}
DOC_STEMS = {"README", "CHANGELOG", "CONTRIBUTING"}
RECORD_DIRS = {("docs", "reviews"), ("docs", "testing"), ("docs", "plans")}
INSTRUCTION_NAMES = {"claude.md", "agents.md", "skill.md", "review.md"}
CONTEXT_FILES = (
    "CLAUDE.md", "AGENTS.md", ".claude/CLAUDE.md", ".omp/AGENTS.md",
    ".agent/AGENTS.md", ".agents/AGENTS.md",
)
MAX_CONTEXT_IMPORT_DEPTH = 5
CONTEXT_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\n]*)", re.M)
BACKTICKS = re.compile(r"`+")
CONTEXT_IMPORT = re.compile(r"(?<![^ \t\n])@(?![\"'])((?:\\ |[^\s`])+)")
IMPORT_PUNCTUATION = ".,;:!?)]}\"'"
INSTRUCTION_DIRS = {
    "commands", "agents", "rules", "skills", "instructions", "prompts", "tools", "output-styles",
}
HARNESS_DIRS = {".claude", ".omp", ".opencode", ".codex", ".agent", ".agents"}
PLUGIN_DIRS = {"plugins", "plugins-omp"}
MANIFEST_DIRS = (".claude-plugin", ".omp-plugin")
MANIFEST = "plugin.json"
MAX_LINK_HOPS = 40


class AutoAcceptConfig:
    """Validate only code-review's table and the shared environment schema.

    ``report()`` masks value sources for display; ``accept()`` reloads from disk
    under the trust-store lock so approval cannot pin a stale configuration.
    """

    def __init__(
        self, repo: Path, *, state_home: Path | None = None,
        config_home: Path | None = None,
    ) -> None:
        self.repo = repo.resolve()
        self.state_home = state_home
        self.config_home = config_home
        self.shared = Configuration(
            self.repo, plugin_prefix="AV_", user_table=TABLE,
            user_keys=USER_KEYS, config_home=config_home,
        )
        self.errors = self.shared.errors
        self.store = TrustStore(self.repo, TABLE, state_home)
        table = self.shared.data.get(TABLE)
        self.table = cast(dict[str, object], table) if isinstance(table, dict) else {}

        if TABLE in self.shared.data:
            self._validate()

        self.trust_subset = {} if self.errors else self.shared.env_sensitive_subset()

        if self.state == "ok":
            threshold = self.table.get(AUTO_ACCEPT)
            gate = self.table.get(GATE)
            if type(threshold) is int and not self.shared.from_user(f"{TABLE}.{AUTO_ACCEPT}"):
                self.trust_subset[f"{TABLE}.{AUTO_ACCEPT}"] = threshold
            if gate == "decision-model" and not self.shared.from_user(f"{TABLE}.{GATE}"):
                self.trust_subset[f"{TABLE}.{GATE}"] = gate
            if self.table.get(AFTER_REVIEW) == "fix-all" and not self.shared.from_user(f"{TABLE}.{AFTER_REVIEW}"):
                self.trust_subset[f"{TABLE}.{AFTER_REVIEW}"] = "fix-all"

        self.trust_hash = canonical_hash(self.trust_subset)
        self.trust = self.store.status(self.trust_subset)

    @property
    def state(self) -> str:
        return self.shared.state(TABLE)

    def _validate(self) -> None:
        # A local-only table cannot activate the plugin's policy.
        if self.state in ("missing-file", "missing-table") and self.shared.file_for(TABLE) == ".av/local.toml":
            return
        table = self.shared.table(self.shared.data[TABLE], TABLE)
        self.shared.keys(table, USER_KEYS, TABLE)

        if AUTO_ACCEPT in table:
            value = table[AUTO_ACCEPT]

            if value is not False and (type(value) is not int or not FLOOR <= cast(int, value) <= 100):
                self.shared.error(f"{TABLE}.{AUTO_ACCEPT}", "expected an integer from 70 to 100, or false")

        if GATE in table and table[GATE] not in GATES:
            self.shared.error(f"{TABLE}.{GATE}", 'expected "analyst" or "decision-model"')

        if AFTER_REVIEW in table and table[AFTER_REVIEW] not in ACTIONS:
            self.shared.error(f"{TABLE}.{AFTER_REVIEW}", 'expected "ask", "fix-all", "fix-report" or "none"')

        if OVERVIEW in table and type(table[OVERVIEW]) is not bool:
            self.shared.error(f"{TABLE}.{OVERVIEW}", "expected true or false")

    def report(self) -> dict[str, object]:
        """Return JSON-safe policy metadata without resolving value sources."""

        report: dict[str, object] = {
            "state": self.state,
            "errors": self.errors,
            "warnings": self.shared.warnings,
            "provenance": self.shared.provenance,
            "trust": self.trust,
            "trust_hash": self.trust_hash,
            "trust_subset": mask(self.trust_subset, VALUE_SOURCE_KEYS),
        }

        if not self.errors:
            threshold = self.table.get(AUTO_ACCEPT) if self.state == "ok" else None
            report["policy"] = {
                AUTO_ACCEPT: threshold if type(threshold) is int else None,
                GATE: self.table.get(GATE, "analyst") if self.state == "ok" else "analyst",
                AFTER_REVIEW: self.table.get(AFTER_REVIEW, "ask") if self.state == "ok" else "ask",
                OVERVIEW: self.table.get(OVERVIEW, True) if self.state == "ok" else True,
            }

        return report

    def accept(self, approved_hash: str) -> dict[str, object]:
        """Pin the current policy only if it still matches the approved hash."""

        def current() -> Mapping[str, object]:
            config = AutoAcceptConfig(self.repo, state_home=self.state_home, config_home=self.config_home)

            if config.errors:
                raise InvalidConfig("invalid config cannot be trusted")

            return config.trust_subset

        self.store.accept(approved_hash, current)

        return {"trusted": approved_hash}


def _plugin_manifest(directory: Path) -> bool:
    """Whether a physical directory holds either edition's plugin manifest.

    Only an absent manifest counts as none. A symbolic-link manifest directory
    is never followed, and any other inspection error counts as a manifest, so
    an aliased or unreadable plugin is refused rather than admitted.
    """

    for name in MANIFEST_DIRS:
        try:
            status = os.lstat(directory / name)

            if stat.S_ISLNK(status.st_mode):
                return True

            if not stat.S_ISDIR(status.st_mode):
                continue

            os.lstat(directory / name / MANIFEST)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return True

        return True

    return False


def _repo_relative_directory(repo: Path, directory: Path) -> Path | None:
    if directory.is_relative_to(repo):
        return directory.relative_to(repo)

    # An absolute link can reach the same repository under another spelling.
    # Compare ancestor identities without changing the path the walk follows.
    root_key = _path_key(repo)
    ancestor = directory

    while _path_key(ancestor) != root_key:
        parent = ancestor.parent
        if parent == ancestor:
            return None
        ancestor = parent

    return directory.relative_to(ancestor)


def _instruction_root(repo: Path, views: Sequence[Sequence[str]], directory: Path) -> bool:
    """Whether a directory is a harness or plugin root for instruction paths.

    The directory is judged by every name used to reach it and, when it
    resolves inside the repository, by its physical location: a harness
    directory, a directory directly under `plugins/` or `plugins-omp/`,
    or one holding a plugin manifest.
    """

    physical = _repo_relative_directory(repo, directory)

    if physical is not None:
        views = (*views, physical.parts)

    for view in views:
        if view and view[-1].casefold() in HARNESS_DIRS:
            return True

        if len(view) >= 2 and view[-2].casefold() in PLUGIN_DIRS:
            return True

    return physical is not None and _plugin_manifest(directory)


def _path_key(path: Path) -> object:
    """Identify a physical file or directory, using its path if it cannot be statted."""

    try:
        status = path.stat()
    except OSError:
        return path

    return status.st_dev, status.st_ino


def _instruction_file(repo: Path, path: Path) -> bool:
    """Whether a repository-relative path reaches a harness or plugin instruction.

    Names and directory segments compare whole using Unicode case folding.
    The walk expands every symbolic link and judges each directory by every
    name used to reach it anywhere in the walk and by where it physically is.
    An ordinary `src/commands/` stays ordinary.
    More than MAX_LINK_HOPS link expansions raise RuntimeError.
    """

    if path.name.casefold() in INSTRUCTION_NAMES:
        return True

    # Steps hold their text prefix; a None step names the resolved link target.
    pending: list[tuple[str | None, tuple[str, ...]]] = [
        (part, path.parts[:index]) for index, part in enumerate(path.parts[:-1])
    ]
    pending.reverse()
    directory = repo
    known: dict[object, list[tuple[str, ...]]] = {}
    hops = 0

    while pending:
        part, names = pending.pop()
        aliases = known.setdefault(_path_key(directory), [])

        if part is None:
            if names not in aliases:
                aliases.append(names)
            continue

        if part == "..":
            directory = directory.parent
            continue

        if part.casefold() in INSTRUCTION_DIRS and _instruction_root(repo, [names, *aliases], directory):
            return True

        entry = directory / part

        try:
            link = stat.S_ISLNK(os.lstat(entry).st_mode)
        except (FileNotFoundError, NotADirectoryError):
            link = False

        # The instruction rules only use a directory's name and its parent's.
        entry_views = list(dict.fromkeys((*view[-1:], part) for view in (names, *aliases)))

        if not link:
            directory = entry
            entry_aliases = known.setdefault(_path_key(entry), [])

            for view in entry_views:
                if view not in entry_aliases:
                    entry_aliases.append(view)

            continue

        hops += 1

        if hops > MAX_LINK_HOPS:
            raise RuntimeError("symbolic link chain too long")

        target = Path(os.readlink(entry))
        steps = target.parts[1:] if target.is_absolute() else target.parts

        # The link names the directory reached after resolving its whole target.
        pending.extend((None, view) for view in entry_views)

        if target.is_absolute():
            directory = Path(target.anchor)

        pending.extend([(step, steps[:index]) for index, step in enumerate(steps)][::-1])

    return False


def _prose_imports(text: str, start: int, end: int) -> Iterator[re.Match[str]]:
    # Match each opening backtick run to its next equal-length run. A lone
    # run is literal and must not hide an import later in the prose.
    ticks = list(BACKTICKS.finditer(text, start, end))
    following: dict[int, int] = {}
    closes: dict[int, int] = {}
    for tick in reversed(ticks):
        width = tick.end() - tick.start()
        if width in following:
            closes[tick.start()] = following[width]
        following[width] = tick.end()

    for tick in ticks:
        closing = closes.get(tick.start())
        if closing is not None and tick.start() >= start:
            yield from CONTEXT_IMPORT.finditer(text, start, tick.start())
            start = closing

    yield from CONTEXT_IMPORT.finditer(text, start, end)


def _context_import_matches(text: str) -> Iterator[re.Match[str]]:
    if "@" not in text:
        return

    fence = ""
    start = 0
    for match in CONTEXT_FENCE.finditer(text):
        marker, rest = match.groups()
        if not fence:
            yield from _prose_imports(text, start, match.start())
            fence = marker
        elif marker.startswith(fence) and not rest.strip():
            start = match.end()
            fence = ""

    if not fence:
        yield from _prose_imports(text, start, len(text))


def _context_import_paths(source: Path) -> tuple[Path, ...]:
    text = source.read_text(encoding="utf-8", errors="replace")
    references: list[Path] = []
    for match in _context_import_matches(text):
        token = match[1].rstrip(IMPORT_PUNCTUATION).replace(r"\ ", " ")
        if token and "\0" not in token:
            if token == "~" or token.startswith("~/"):
                token = os.path.expanduser(token)
            references.append(Path(token))

    return tuple(references)


def _context_path_reason(
    repo: Path, logical: Path, physical: Path, imports: dict[Path, tuple[Path, ...]],
) -> str | None:
    logical_parent = repo / logical.parent
    physical_parent = physical.parent
    directories = dict.fromkeys((logical_parent, *logical_parent.parents, physical_parent, *physical_parent.parents))
    queue = deque(
        (directory / name, 0)
        for directory in directories if directory.is_relative_to(repo)
        for name in CONTEXT_FILES
    )
    seen: set[Path] = set()
    target_key = _path_key(physical)
    external = False

    # Breadth first so a file reachable by several routes always has the
    # largest remaining hop budget when first expanded.
    while queue:
        source, depth = queue.popleft()
        if source in seen:
            continue
        seen.add(source)

        resolved = source.resolve()
        if resolved not in imports:
            if not resolved.is_file():
                imports[resolved] = ()
            elif not resolved.is_relative_to(repo):
                # An external file could import back into the repository.
                # Ask rather than reading a file selected by repository text.
                external = True
                continue
            else:
                imports[resolved] = _context_import_paths(resolved)

        for reference in imports[resolved]:
            imported = source.parent / reference
            target = imported.resolve()
            if target == physical or _path_key(target) == target_key:
                return "instruction file, not documentation"

            if depth + 1 < MAX_CONTEXT_IMPORT_DEPTH:
                # The path that named the import supplies the base directory
                # for its own imports, even when its final component is a link.
                queue.append((imported.parent.resolve() / imported.name, depth + 1))

    return "instruction imports leave the repository" if external else None


def _doc_path_reason(repo: Path, path: str, imports: dict[Path, tuple[Path, ...]]) -> str | None:
    if "'" in path or any(ord(character) < 0x20 or ord(character) == 0x7F for character in path):
        return "unsafe characters"

    lexical = path

    while lexical.startswith("./"):
        lexical = lexical[2:]

    candidate = Path(lexical)

    if not lexical or candidate.is_absolute() or ".." in candidate.parts:
        return "outside the repository"

    # Resolve the complete parent, including dangling symlinks. The final file
    # may not exist yet, but must not itself be a symbolic link.
    try:
        parent = (repo / candidate.parent).resolve(strict=False)
    except (OSError, RuntimeError):
        return "unresolvable path"

    if not parent.is_relative_to(repo):
        return "outside the repository"

    # Python 3.13+ leaves symlink loops unresolved in non-strict resolve().
    if any(
        component.is_symlink()
        for component in (parent, *parent.parents)
        if component.is_relative_to(repo)
    ):
        return "unresolvable path"

    if (repo / candidate).is_symlink():
        return "symbolic link"

    physical = (parent / candidate.name).relative_to(repo)

    if tuple(part.lower() for part in physical.parts[:2]) in RECORD_DIRS:
        return "review or QA record, not documentation"

    # Refuse instructions before any documentation rule can admit them.
    try:
        instruction = _instruction_file(repo, candidate)
    except (OSError, RuntimeError):
        return "unresolvable path"

    if instruction:
        return "instruction file, not documentation"

    try:
        context_reason = _context_path_reason(repo, candidate, repo / physical, imports)
    except (OSError, RuntimeError):
        return "unresolvable instruction imports"

    if context_reason is not None:
        return context_reason

    if physical.suffix.lower() in DOC_SUFFIXES and (
        (physical.parts and physical.parts[0] in DOC_DIRS)
        or physical.stem.upper() in DOC_STEMS
    ):
        return None

    return "not a documentation path" if physical == candidate else f"resolves to {physical.as_posix()}"


def classify_doc_paths(repo: Path, paths: list[str]) -> dict[str, object]:
    """Classify lexical and physical documentation paths, preserving input order."""

    root = repo.resolve()
    documentation: list[str] = []
    other: list[str] = []
    reasons: dict[str, str] = {}
    imports: dict[Path, tuple[Path, ...]] = {}

    for path in paths:
        reason = _doc_path_reason(root, path, imports)

        if reason is None:
            documentation.append(path)
        else:
            other.append(path)
            reasons[path] = reason

    return {"documentation": documentation, "other": other, "reasons": reasons}


class UsageError(ConfigError):
    """Invalid command syntax, without echoing user-provided values."""


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError("invalid command arguments; use --help")

    def format_help(self) -> str:
        return json.dumps({"help": super().format_help()}, sort_keys=True) + "\n"


def repo_option(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("--repo", type=Path, default=argparse.SUPPRESS)

    return parser


def parser() -> argparse.ArgumentParser:
    root = repo_option(Parser(description="Code-review auto-accept engine (JSON output)"))
    root.set_defaults(repo=None)
    commands = root.add_subparsers(dest="command", required=True)
    repo_option(commands.add_parser("config"))
    trust = repo_option(commands.add_parser("trust"))
    operations = trust.add_subparsers(dest="operation", required=True)
    accept = repo_option(operations.add_parser("accept"))
    accept.add_argument("hash")
    doc_paths = repo_option(commands.add_parser("doc-paths"))
    doc_paths.add_argument("paths", nargs="+")

    return root


def repository(explicit: Path | None) -> Path:
    if explicit is not None:
        if not explicit.is_dir():
            raise UsageError("repository root is not a directory")

        return explicit.resolve()

    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False,
    )

    if result.returncode:
        raise UsageError("repository root unavailable; supply --repo")

    return Path(result.stdout.strip()).resolve()


def execute(args: argparse.Namespace) -> tuple[dict[str, object], int]:
    repo = repository(args.repo)

    if args.command == "doc-paths":
        return classify_doc_paths(repo, args.paths), 0

    config = AutoAcceptConfig(repo)

    if args.command == "trust":
        return config.accept(args.hash), 0

    return config.report(), 2 if config.errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
        result, code = execute(args)
    except (UsageError, InvalidConfig) as error:
        result, code = {"error": str(error)}, 2
    except ConfigError as error:
        result, code = {"error": str(error)}, 1
    except (OSError, UnicodeError):
        # File/process errors may contain paths or values in their details.
        result, code = {"error": "auto-accept engine I/O operation failed"}, 1

    print(json.dumps(result, sort_keys=True))

    return code


if __name__ == "__main__":
    raise SystemExit(main())
