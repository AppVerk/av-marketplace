#!/usr/bin/env python3
"""Check the debug fixture through its CLI and the repository it creates."""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FIXTURE = Path(__file__).with_name("debug_fixture.py").resolve()
TEST_SUITE = ("-m", "unittest", "discover", "-s", "tests", "-t", ".")
REPRODUCTION = (
    "from invoices.totals import invoice_total; "
    "assert invoice_total([(1, 5), (1, 5)], 10) == 9"
)
REFERENCE_FIX = """def invoice_total(lines: list[tuple[int, int]], discount_percent: int = 0) -> int:
    subtotal = sum(q * u for q, u in lines)
    return (subtotal * (100 - discount_percent) + 50) // 100
"""


class DebugFixtureTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name) / "fixture"

    def generate(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, FIXTURE, self.repo], capture_output=True, text=True,
        )

    def create_fixture(self) -> None:
        result = self.generate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.repo, capture_output=True, text=True, check=True,
        ).stdout.strip()

    def python(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", *args], cwd=self.repo, capture_output=True, text=True,
        )

    def test_creates_clean_repo_on_main_with_two_commits(self) -> None:
        self.create_fixture()

        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(
            self.git("log", "--reverse", "--format=%s | %an <%ae>").splitlines(),
            [
                "Initial invoices package | fixture <fixture@example.com>",
                "Format amounts with thousands separators | fixture <fixture@example.com>",
            ],
        )
        self.assertEqual(self.git("diff", "--name-only", "HEAD^", "HEAD"), "invoices/money.py")

    def test_accepts_existing_empty_directory(self) -> None:
        self.repo.mkdir()
        self.create_fixture()

    def test_existing_invoice_tests_pass(self) -> None:
        self.create_fixture()

        result = self.python(*TEST_SUITE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ran 2 tests", result.stderr)

    def test_reported_invoice_total_fails_to_match_expected_total(self) -> None:
        self.create_fixture()

        result = self.python("-c", REPRODUCTION)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AssertionError", result.stderr)

    def test_reference_fix_passes_reproduction_and_existing_tests(self) -> None:
        self.create_fixture()
        totals = self.repo / "invoices" / "totals.py"
        prefix, separator, _ = totals.read_text(encoding="utf-8").partition("def invoice_total(")
        self.assertTrue(separator, "invoice_total is missing from the fixture")
        totals.write_text(prefix + REFERENCE_FIX, encoding="utf-8")

        for command in (("-c", REPRODUCTION), TEST_SUITE):
            with self.subTest(command=command):
                result = self.python(*command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_export_writes_a_csv_row_for_each_sample_invoice(self) -> None:
        self.create_fixture()

        result = self.python("-m", "invoices.export", "out.csv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (self.repo / "out.csv").read_text(encoding="utf-8").splitlines(),
            ["invoice,currency,amount_cents", "A,EUR,8", "B,JPY,500"],
        )

    def test_contains_six_numbered_issues(self) -> None:
        self.create_fixture()

        issues = (self.repo / "ISSUES.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^## Issue .*", issues, re.MULTILINE), [
            f"## Issue {number}" for number in range(1, 7)
        ])

    def test_rejects_nonempty_directory_without_initializing_git(self) -> None:
        self.repo.mkdir()
        marker = self.repo / ".keep"
        marker.touch()

        result = self.generate()

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(list(self.repo.iterdir()), [marker])

    def test_rejects_second_run_without_changing_repo(self) -> None:
        self.create_fixture()
        head = self.git("rev-parse", "HEAD")

        result = self.generate()

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
