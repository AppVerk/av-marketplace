#!/usr/bin/env python3
"""Debug report CLI, snapshot and outcome contracts."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from debug_report import check, snapshot, start  # noqa: E402
from route_task import check as check_plan  # noqa: E402

ENGINE = SCRIPTS / "debug_report.py"
TODAY = date(2026, 12, 9)
TITLE = "Invoice total is a cent low"
TASK = """### Task 1: Round the invoice total once
**Commit:** fix: round the invoice total once

**Files:**
- Test: `tests/test_invoices.py`
- Modify: `invoices.py`
"""


class DebugReportTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name).resolve() / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.write("invoices.py", "total = 299\n")
        self.write("old name.txt", "old\n")
        self.git("add", ".")
        self.head = self.commit("Initial commit")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), *args], capture_output=True, text=True, check=True,
        ).stdout.strip()

    def commit(self, message: str) -> str:
        self.git(
            "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
            "commit", "-qm", message, "--allow-empty",
        )
        return self.git("rev-parse", "HEAD")

    def write(self, rel: str, text: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ENGINE), *args], cwd=self.repo, capture_output=True, text=True,
        )

    def title_file(self, title: str) -> str:
        path = self.repo.parent / "report's title.txt"
        path.write_text(title, encoding="utf-8")
        return str(path)

    def state(self, report: Path) -> Path:
        return self.repo / self.git("rev-parse", "--git-path", "av-debug") / f"{report.stem}.json"

    def report(self, outcome: str, title: str = TITLE) -> Path:
        """Fill a real starter report with evidence sufficient for the given outcome."""
        report = Path(start(self.repo, "fix", title, TODAY)["report"])
        text = (self.repo / report).read_text(encoding="utf-8")
        text = text.replace("**Outcome:** pending", f"**Outcome:** {outcome}")
        for heading, content in {
            "Problem": "The displayed total is 2.99; the expected total is 3.00.",
            "Evidence": "- E1: The total was one cent low. [source: request]",
            "Unknowns": "- Production data was not examined.",
        }.items():
            text = text.replace(f"## {heading}\n", f"## {heading}\n\n{content}\n")

        if outcome != "needs-plan":
            text = text.replace("**Status:** not-attempted", "**Status:** reproduced")
            text = text.replace("**Command:** none", "**Command:** `python -m unittest`")
            text = text.replace("**Before fix:** none", f"**Before fix:** exit 1 at {self.head[:12]}")
            verdict = "rejected" if outcome == "unresolved" else "confirmed"
            text = text.replace(
                "## Hypotheses\n",
                f"## Hypotheses\n\n### H1: Each invoice line is truncated\n**Status:** {verdict}\n"
                "**Test:** Compare per-line and total rounding.\n**Result:** Compared both totals.\n**Evidence:** E1\n",
            )
        if outcome not in {"unresolved", "needs-plan"}:
            text = text.replace("## Root cause\n", "## Root cause\n\nH1 explains E1.\n")
            text = text.replace("## Fix\n", f"## Fix\n\n{TASK}")
            text = text.replace(
                "## Verification\n",
                "## Verification\n\n- Reported case: `python -m unittest` passes.\n"
                "- Affected checks: the invoices suite passes.\n",
            )
        if outcome == "needs-plan":
            text = text.replace("## Handoff\n", "## Handoff\n\nPlan a coordinated change to the API and UI.\n")
        if outcome in {"fixed", "fixed-unverified", "fix-failed"}:
            reported = {
                "fixed": "pass reproduction exited 0",
                "fixed-unverified": "not verified: production data is unavailable",
                "fix-failed": "fail reproduction exited 1",
            }[outcome]
            text += (
                "\n**Delivery:** fix/rounding; QA: pass\n**Regression test:** pass one test\n"
                f"**Reported case:** {reported}\n**Affected checks:** pass invoices suite\n"
            )
        self.write(report.as_posix(), text)
        return report

    def change(self, report: Path, *edits: tuple[str, str]) -> None:
        text = (self.repo / report).read_text(encoding="utf-8")
        for old, new in edits:
            self.assertIn(old, text)
            text = text.replace(old, new, 1)
        self.write(report.as_posix(), text)

    def test_start_writes_skeleton_and_git_local_state(self) -> None:
        result = start(self.repo, "fix", TITLE, today=TODAY)
        report = Path("docs/debugging/2026-12-09-invoice-total-is-a-cent-low.md")
        self.assertEqual(result, {
            "report": report.as_posix(), "slug": "invoice-total-is-a-cent-low", "head": self.head,
            "branch": "main", "clean": True,
        })
        self.assertEqual(json.loads(self.state(report).read_text(encoding="utf-8")), {
            "version": 1, "report": report.as_posix(), "head": self.head, "branch": "main", "status": {},
        })
        text = (self.repo / report).read_text(encoding="utf-8")
        self.assertIn("**Scope:** fix\n**Outcome:** pending\n", text)
        self.assertIn(f"**Started:** {TODAY} at {self.head[:12]} on main\n", text)
        self.assertEqual(self.git("status", "--short", "--untracked-files=all"), f"?? {report.as_posix()}")

    def test_start_collapses_multiline_title_before_writing_skeleton(self) -> None:
        result = start(self.repo, "fix", "Crash\n## Evidence", today=TODAY)
        report = Path(result["report"])
        text = (self.repo / report).read_text(encoding="utf-8")
        self.assertEqual(text.splitlines()[0], "# Debug report: Crash ## Evidence")
        validation = check(self.repo, report)
        self.assertEqual(validation["outcome"], "pending")
        self.assertIn("Outcome is pending: set the final outcome.", validation["problems"])
        self.assertNotIn("Scope must be 'fix' or 'analysis'.", validation["problems"])

    def test_cli_analysis_and_duplicate_report_name(self) -> None:
        first = self.cli("start", ".", "--scope", "analysis", "--title-file", self.title_file(TITLE))
        self.assertEqual(first.returncode, 0, first.stderr)
        report = Path(json.loads(first.stdout)["report"])
        self.assertIn("**Scope:** analysis", (self.repo / report).read_text(encoding="utf-8"))
        second = start(self.repo, "analysis", TITLE, today=date.fromisoformat(report.name[:10]))
        self.assertEqual(second["report"], report.with_name(f"{report.stem}-2.md").as_posix())
        self.assertEqual(second["slug"], "invoice-total-is-a-cent-low-2")
        self.assertIs(second["clean"], False)

    def test_cli_preserves_punctuation_in_the_title_file(self) -> None:
        title = "KeyError: 'user_id' on $HOME (draft); needs review"
        process = self.cli("start", ".", "--scope", "fix", "--title-file", self.title_file(title + "\n"))
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertIs(result["clean"], True)
        report = (self.repo / result["report"]).read_text(encoding="utf-8")
        self.assertEqual(report.splitlines()[0], f"# Debug report: {title}")

    def test_cli_treats_help_option_in_title_file_as_title(self) -> None:
        process = self.cli("start", ".", "--scope", "fix", "--title-file", self.title_file("--help\n"))
        self.assertEqual(process.returncode, 0, process.stderr)
        report = self.repo / json.loads(process.stdout)["report"]
        self.assertEqual(report.read_text(encoding="utf-8").splitlines()[0], "# Debug report: --help")

    def test_cli_rejects_empty_or_multiline_title_files_before_creating_a_report(self) -> None:
        for title in ("", " \t\n", "First line\nSecond line\n"):
            with self.subTest(title=title):
                result = self.cli("start", ".", "--scope", "fix", "--title-file", self.title_file(title))
                self.assertEqual(result.returncode, 2, result)
                self.assertIn("one non-empty line", result.stderr)
        self.assertFalse((self.repo / "docs" / "debugging").exists())

    def test_slug_uses_fallback_and_trims_after_limit(self) -> None:
        for title, expected in (("!!!", "problem"), ("A" * 59 + " / Z", "a" * 59)):
            with self.subTest(title=title):
                result = start(self.repo, "fix", title, TODAY)
                self.assertEqual(result["slug"], expected)
                self.assertEqual(result["report"], f"docs/debugging/{TODAY}-{expected}.md")

    def test_cli_errors_return_two(self) -> None:
        outside = self.repo.parent / "outside.md"
        outside.write_text("Not a report\n", encoding="utf-8")
        (self.repo / "outside.md").symlink_to(outside)
        (self.repo / "invalid.md").write_bytes(b"\xff")
        for args, message in (
            (("start", str(self.repo.parent), "--scope", "fix", "--title-file", self.title_file(TITLE)),
             "Debugging needs a git repository:"),
            (("start", ".", "--scope", "other", "--title-file", self.title_file(TITLE)), "invalid choice"),
            (("start", ".", "--scope", "fix", TITLE), "--title-file"),
            (("check", str(self.repo), "../outside.md"), "Report must be inside the repository:"),
            (("check", str(self.repo), "outside.md"), "Report must be inside the repository:"),
            (("check", str(self.repo), "missing.md"), "Report"),
            (("check", str(self.repo), "invalid.md"), "Report"),
        ):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 2, result)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_start_requires_a_commit(self) -> None:
        empty = self.repo.parent / "empty"
        subprocess.run(["git", "init", "-q", str(empty)], check=True)
        result = self.cli("start", str(empty), "--scope", "fix", "--title-file", self.title_file(TITLE))
        self.assertEqual(result.returncode, 2, result)
        self.assertEqual(result.stderr.strip(), "Debugging needs a commit to start from.")

    def test_start_from_linked_worktree_subdirectory_with_detached_head(self) -> None:
        worktree = self.repo.parent / "linked worktree"
        self.git("worktree", "add", "--quiet", "--detach", str(worktree), self.head)
        subdir = worktree / "empty subdirectory"
        subdir.mkdir()
        result = start(subdir, "analysis", TITLE, TODAY)
        report = worktree / result["report"]
        self.assertTrue(report.is_file())
        self.assertEqual(result["branch"], "")
        self.assertIn(f"at {self.head[:12]} on detached HEAD", report.read_text(encoding="utf-8"))
        state_dir = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "--git-path", "av-debug"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertTrue((worktree / state_dir / f"{report.stem}.json").is_file())

    def test_pending_skeleton_has_problems_but_cli_succeeds(self) -> None:
        report = start(self.repo, "fix", TITLE, TODAY)["report"]
        process = self.cli("check", str(self.repo), report)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["outcome"], "pending")
        self.assertIn("Outcome is pending: set the final outcome.", result["problems"])
        self.assertIn("Evidence has no items.", result["problems"])

    def test_cli_check_blocks_secrets_even_in_fenced_output(self) -> None:
        report = self.report("diagnosed")
        unsafe_lines = (
            "Authorization: Bearer synthetic-bearer",
            '"password": "synthetic-password"',
            "SERVICE_API_KEY=synthetic-key",
            "AWS_SECRET_ACCESS_KEY=synthetic-key",
            "Set-Cookie: session=synthetic-session",
            "postgresql://app:synthetic-password@db/test",
            "redis://:synthetic-password@cache",
            "AKIA" + "0" * 16,
            "-----BEGIN OPENSSH PRIVATE KEY-----",
        )
        self.change(report, ("## Evidence\n", "## Evidence\n\n```text\n" + "\n".join(unsafe_lines) + "\n```\n"))
        lines = (self.repo / report).read_text(encoding="utf-8").splitlines()
        process = self.cli("check", str(self.repo), report.as_posix())
        self.assertEqual(process.returncode, 1)
        self.assertEqual(process.stderr, "")
        self.assertEqual(json.loads(process.stdout), {
            "outcome": "",
            "redaction_required": True,
            "problems": [
                f"Line {lines.index(line) + 1} looks like a secret: replace the value with <redacted>."
                for line in unsafe_lines
            ],
        })

    def test_cli_check_accepts_redacted_values_and_environment_names(self) -> None:
        report = self.report("diagnosed")
        safe_lines = (
            "Authorization:  <redacted>",
            '"password": "<redacted>"',
            "SERVICE_API_KEY",
            "DB_PASSWORD=<redacted>",
            "Set-Cookie: <redacted>",
            "postgresql://app:<redacted>@db/test",
            "postgresql://db/test",
        )
        self.change(report, ("## Evidence\n", "## Evidence\n\n```text\n" + "\n".join(safe_lines) + "\n```\n"))
        process = self.cli("check", str(self.repo), report.as_posix())
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), {"outcome": "diagnosed", "problems": []})

    def test_check_blocks_secrets_added_to_the_fix_result(self) -> None:
        report = self.report("fixed")
        self.change(report, ("pass invoices suite", "pass invoices suite; token=synthetic-token"))
        lines = (self.repo / report).read_text(encoding="utf-8").splitlines()
        self.assertEqual(check(self.repo, report)["problems"], [
            f"Line {len(lines)} looks like a secret: replace the value with <redacted>.",
        ])

    def test_completed_outcomes(self) -> None:
        for outcome in ("fixed", "fixed-unverified", "fix-failed", "diagnosed", "unresolved", "needs-plan"):
            with self.subTest(outcome=outcome):
                report = self.report(outcome, title=outcome)
                self.assertEqual(check(self.repo, report), {"outcome": outcome, "problems": []})

    def test_report_requires_valid_header_and_section_content(self) -> None:
        for old, new, problem in (
            ("**Scope:** fix", "**Scope:** both", "Scope must be 'fix' or 'analysis'."),
            ("**Outcome:** diagnosed", "**Outcome:** done", "Unknown outcome 'done'."),
            ("## Handoff\n", "", "Missing section '## Handoff'."),
            ("The displayed total is 2.99; the expected total is 3.00.", "", "Problem is empty."),
            ("- Production data was not examined.", "", "Unknowns has no items."),
        ):
            with self.subTest(problem=problem):
                report = self.report("diagnosed")
                self.change(report, (old, new))
                self.assertEqual(check(self.repo, report)["problems"], [problem])

    def test_reproduction_rejects_unknown_status(self) -> None:
        report = self.report("diagnosed")
        self.change(report, ("**Status:** reproduced", "**Status:** maybe"))
        self.assertEqual(check(self.repo, report)["problems"], [
            "Reproduction **Status:** must be reproduced, not-reproduced or not-attempted.",
        ])

    def test_reproduced_problem_requires_command_and_nonzero_exit(self) -> None:
        short_head = self.head[:12]
        for old, new in (
            ("**Command:** `python -m unittest`", "**Command:** none"),
            (f"**Before fix:** exit 1 at {short_head}", f"**Before fix:** exit 0 at {short_head}"),
        ):
            with self.subTest(field=new):
                report = self.report("diagnosed")
                self.change(report, (old, new))
                self.assertEqual(check(self.repo, report)["problems"], [
                    "A reproduced problem needs a **Command:** in backticks "
                    "and **Before fix:** 'exit <non-zero> at <commit>'.",
                ])

    def test_hypothesis_requires_valid_heading_status_and_test(self) -> None:
        for old, new, problem in (
            (
                "### H1: Each invoice line is truncated", "### Cause A",
                "Hypothesis heading needs 'H<n>: <cause>': ### Cause A",
            ),
            ("**Status:** rejected\n", "", "H1 needs **Status:** open, confirmed or rejected."),
            ("**Test:** Compare per-line and total rounding.\n", "", "H1 needs **Test:**."),
        ):
            with self.subTest(problem=problem):
                report = self.report("unresolved")
                self.change(report, (old, new))
                self.assertEqual(check(self.repo, report)["problems"], [problem])

    def test_rejected_hypothesis_requires_result_and_valid_evidence(self) -> None:
        for old, new in (
            ("**Result:** Compared both totals.\n", ""),
            ("**Evidence:** E1\n", ""),
            ("**Evidence:** E1\n", "**Evidence:** E1, x\n"),
        ):
            with self.subTest(edit=(old, new)):
                report = self.report("unresolved")
                self.change(report, (old, new))
                self.assertEqual(check(self.repo, report)["problems"], ["H1 needs **Result:** and **Evidence:**."])

    def test_diagnosed_requires_a_confirmed_hypothesis(self) -> None:
        report = self.report("diagnosed")
        self.change(report, ("**Status:** confirmed", "**Status:** rejected"))
        self.assertIn("Outcome diagnosed needs a confirmed hypothesis.", check(self.repo, report)["problems"])

    def test_diagnosed_requires_both_verification_items(self) -> None:
        report = self.report("diagnosed")
        self.change(report, (
            "- Reported case: `python -m unittest` passes.\n- Affected checks: the invoices suite passes.\n",
            "",
        ))
        self.assertCountEqual(check(self.repo, report)["problems"], [
            "Verification needs a '- Reported case:' item.",
            "Verification needs a '- Affected checks:' item.",
        ])

    def test_fixed_requires_reproduction_and_passed_checks(self) -> None:
        report = self.report("fixed")
        self.change(report, ("**Status:** reproduced", "**Status:** not-reproduced"),
                    ("pass reproduction exited 0", "not verified: access unavailable"))
        self.assertEqual(check(self.repo, report)["problems"], [
            "Outcome fixed needs a reproduced problem.",
            "Outcome fixed needs **Reported case:** pass.",
        ])

    def test_fixed_requires_delivery_and_affected_checks_results(self) -> None:
        for field, value in (("Delivery", "fix/rounding; QA: pass"), ("Affected checks", "pass invoices suite")):
            with self.subTest(field=field):
                report = self.report("fixed")
                self.change(report, (f"**{field}:** {value}\n", ""))
                self.assertIn(f"Result needs **{field}:**.", check(self.repo, report)["problems"])

    def test_none_regression_test_requires_reason(self) -> None:
        report = self.report("fixed")
        self.change(report, ("pass one test", "none: CI configuration only"))
        self.assertEqual(check(self.repo, report)["problems"], [])
        self.change(report, ("none: CI configuration only", "none:  "))
        self.assertIn(
            "Result **Regression test:** must start with pass, fail, none: <why>, not run: <why>.",
            check(self.repo, report)["problems"],
        )

    def test_failed_check_cannot_be_fixed_but_allows_fix_failed(self) -> None:
        report = self.report("fixed")
        self.change(report, ("pass invoices suite", "fail invoice overflow"))
        self.assertIn("Outcome fixed cannot have a failed check.", check(self.repo, report)["problems"])
        self.change(report, ("**Outcome:** fixed", "**Outcome:** fix-failed"))
        self.assertEqual(check(self.repo, report), {"outcome": "fix-failed", "problems": []})

    def test_failed_delivery_cannot_be_fixed_but_allows_fix_failed(self) -> None:
        for delivery in ("fail: QA rejected the task", "fail QA rejected the task"):
            with self.subTest(delivery=delivery):
                report = self.report("fixed")
                self.change(report, ("**Delivery:** fix/rounding; QA: pass", f"**Delivery:** {delivery}"))
                self.assertEqual(check(self.repo, report)["problems"], ["Outcome fixed cannot have a failed check."])
                self.change(report, ("**Outcome:** fixed", "**Outcome:** fix-failed"))
                self.assertEqual(check(self.repo, report), {"outcome": "fix-failed", "problems": []})

    def test_stopped_delivery_is_a_failure(self) -> None:
        report = self.report("fixed-unverified")
        self.change(report, ("fix/rounding; QA: pass", "stopped: the task was not committed"))
        self.assertIn("Outcome fixed-unverified cannot have a failed check.", check(self.repo, report)["problems"])
        self.change(report, ("**Outcome:** fixed-unverified", "**Outcome:** fix-failed"))
        self.assertEqual(check(self.repo, report)["problems"], [])

    def test_result_must_agree_with_failed_or_unverified_outcome(self) -> None:
        report = self.report("fixed")
        for outcome, problem in (
            ("fix-failed", "Outcome fix-failed needs a failed check or a stopped delivery."),
            ("fixed-unverified", "Outcome fixed-unverified needs an unverified check or an unreproduced problem."),
        ):
            with self.subTest(outcome=outcome):
                self.change(report, ("**Outcome:** fixed\n", f"**Outcome:** {outcome}\n"))
                self.assertEqual(check(self.repo, report)["problems"], [problem])
                self.change(report, (f"**Outcome:** {outcome}\n", "**Outcome:** fixed\n"))

    def test_fixed_unverified_must_list_unknowns(self) -> None:
        report = self.report("fixed-unverified")
        self.change(report, ("- Production data was not examined.", "- NONE"))
        self.assertEqual(check(self.repo, report)["problems"], [
            "Unknowns cannot be 'none': outcome fixed-unverified.",
        ])

    def test_unreproduced_problem_must_list_unknowns(self) -> None:
        report = self.report("needs-plan")
        self.change(report, ("**Status:** not-attempted", "**Status:** not-reproduced"),
                    ("- Production data was not examined.", "- none"))
        self.assertEqual(check(self.repo, report)["problems"], [
            "Unknowns cannot be 'none': the problem was not reproduced.",
        ])

    def test_unresolved_cannot_confirm_a_cause_or_propose_a_task(self) -> None:
        report = self.report("unresolved")
        self.change(report, ("**Status:** rejected", "**Status:** confirmed"),
                    ("## Fix\n", f"## Fix\n\n{TASK}"), ("- Production data was not examined.", "- none"))
        self.assertCountEqual(check(self.repo, report)["problems"], [
            "Outcome unresolved cannot have a confirmed hypothesis.",
            "Outcome unresolved cannot have '### Task' headings.",
            "Unknowns cannot be 'none': outcome unresolved.",
        ])

    def test_diagnosed_detects_changed_tracked_and_untracked_paths_and_head(self) -> None:
        report = self.report("diagnosed")
        new_head = self.commit("Other commit")
        self.write("invoices.py", "total = 300\n")
        self.write("a new file.txt", "new\n")
        self.assertEqual(check(self.repo, report)["problems"], [
            f"HEAD moved from {self.head} to {new_head} since the start.",
            "Working tree changed since the start: a new file.txt, invoices.py.",
        ])

    def test_tree_changes_only_invalidate_outcomes_without_a_fix(self) -> None:
        for outcome, requires_unchanged_tree in (
            ("unresolved", True),
            ("needs-plan", True),
            ("fixed", False),
            ("fixed-unverified", False),
            ("fix-failed", False),
        ):
            with self.subTest(outcome=outcome):
                head = self.git("rev-parse", "HEAD")
                report = self.report(outcome, title=outcome)
                new_head = self.commit(f"Commit after {outcome} report")
                self.write("invoices.py", f"total = 300  # after {outcome}\n")
                expected = [
                    f"HEAD moved from {head} to {new_head} since the start.",
                    "Working tree changed since the start: invoices.py.",
                ] if requires_unchanged_tree else []
                self.assertEqual(check(self.repo, report)["problems"], expected)

    def test_start_captures_dirty_file_contents(self) -> None:
        self.write("invoices.py", "total = 299  # temporary change\n")
        report = self.report("diagnosed")
        self.assertEqual(check(self.repo, report)["problems"], [])
        self.write("invoices.py", "total = 299  # different temporary change\n")
        self.assertEqual(check(self.repo, report)["problems"], ["Working tree changed since the start: invoices.py."])

    def test_missing_snapshot_is_reported(self) -> None:
        report = self.report("diagnosed")
        self.state(report).unlink()
        self.assertEqual(check(self.repo, report)["problems"], [
            f"No start snapshot for {report.as_posix()}: start the run with 'debug_report.py start'.",
        ])

    def test_snapshot_preserves_git_paths_and_hashes_file_contents(self) -> None:
        self.git("mv", "old name.txt", "new\nname.txt")
        (self.repo / "dangling link").symlink_to("missing target")
        self.write("excluded.md", "excluded\n")
        self.assertEqual(snapshot(self.repo, "excluded.md"), {
            "old name.txt": "missing",
            "new\nname.txt": hashlib.sha256(b"old\n").hexdigest(),
            "dangling link": "link:missing target",
        })

    def test_needs_plan_requires_handoff_without_task_headings(self) -> None:
        report = self.report("needs-plan")
        self.change(report, ("Plan a coordinated change to the API and UI.", ""),
                    ("## Fix\n", f"## Fix\n\n{TASK}"))
        self.assertCountEqual(check(self.repo, report)["problems"], [
            "Outcome needs-plan needs a non-empty '## Handoff'.",
            "Outcome needs-plan cannot have '### Task' headings.",
        ])

    def test_evidence_accepts_source_command_with_list_literal(self) -> None:
        report = self.report("diagnosed")
        command = 'python3 -c "assert invoice_total([(1, 5)]) == 5"'
        self.change(report, ("[source: request]", f"[source: {command}]"),
                    ("`python -m unittest`", f"`{command}`"))
        self.assertEqual(check(self.repo, report)["problems"], [])

    def test_invalid_evidence_duplicate_and_unknown_reference(self) -> None:
        report = self.report("diagnosed")
        self.change(report, ("[source: request]", "[source: request]\n- E1: Duplicate. [source: request]\n- Uncited item."),
                    ("**Evidence:** E1", "**Evidence:** E1, E9"))
        self.assertEqual(check(self.repo, report)["problems"], [
            "Duplicate evidence id E1.",
            "Evidence item needs 'E<n>: <observation> [source: <where>]': - Uncited item.",
            "H1 cites unknown evidence E9.",
        ])

    def test_open_hypothesis_can_omit_result_and_evidence(self) -> None:
        report = self.report("unresolved")
        self.change(report, ("**Status:** rejected", "**Status:** open"),
                    ("**Result:** Compared both totals.\n**Evidence:** E1\n", ""))
        self.assertEqual(check(self.repo, report)["problems"], [])

    def test_fenced_headings_fields_and_evidence_are_not_structure(self) -> None:
        report = self.report("diagnosed")
        self.change(report, (
            "## Evidence\n", "## Evidence\n\n```text\n# Ignore this H1\n## Ignore this H2\n"
            "- invalid evidence item\n### Task 2: Fake task\n```\n  - indented note\n",
        ), (
            "### H1: Each invoice line is truncated\n",
            "### H1: Each invoice line is truncated\n\n~~~text\n### H2: Fake heading\n**Status:** rejected\n~~~\n",
        ))
        self.assertEqual(check(self.repo, report)["problems"], [])

    def test_wrong_section_or_hypothesis_citation_does_not_count(self) -> None:
        report = self.report("diagnosed")
        self.change(report, (f"## Fix\n\n{TASK}", f"## Fix\n\n# Appendix\n\n{TASK}"),
                    ("H1 explains E1.", "H10 explains E1."))
        self.assertEqual(check(self.repo, report)["problems"], [
            "Root cause must cite a confirmed hypothesis.",
            "Outcome diagnosed needs exactly one '### Task 1:' heading in '## Fix'.",
        ])

    def test_diagnosed_is_a_routable_plan_and_propagates_router_problems(self) -> None:
        self.write("web/package.json", '{"dependencies":{"react":"^19"}}\n')
        report = self.report("diagnosed")
        self.assertEqual(check_plan(self.repo, (self.repo / report).read_text(encoding="utf-8")), {
            "tasks": 1, "problems": [], "no_files": [], "debug": False,
        })
        self.change(report, ("- Modify: `invoices.py`", "- Modify: `invoices.py`\n- Modify: `web/App.tsx`"))
        problems = check(self.repo, report)["problems"]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("Fix: Task 1"), problems)
        self.assertIn("touches several stacks", problems[0])

    def test_task_with_no_files_propagates_router_problem(self) -> None:
        report = self.report("diagnosed")
        self.change(report, ("- Test: `tests/test_invoices.py`\n- Modify: `invoices.py`\n", ""))
        problems = check(self.repo, report)["problems"]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("Fix: Task 1"), problems)
        self.assertIn("lists no files", problems[0])


if __name__ == "__main__":
    unittest.main()
