"""Exercise the overview helper through its CLI in isolated Git repositories."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

PLUGIN = Path(__file__).resolve().parents[1]
SKILL = PLUGIN / "skills/overview-format"
SCRIPT = SKILL / "scripts/overview.py"
BASE_PR = """## Summary
Lock an account after five failed attempts.

## What must stay true
**1 violated · 0 at risk · 0 unverified · 2 hold**

- **Violated · Unchanged:** A password never reaches the logs. — Verified open finding SEC-001: the new message at `shop/login.py:58` logs the typed password at `DEBUG`; guarded by `redact_password()` and `test_password_never_logged` (INFO only); settings: `LOG_LEVEL`.
- **Holds · Changed:** After 5 failed attempts the account locks for 15 minutes. — `test_locks_after_max_attempts` and the QA lock scenario passed; guarded by `LoginGuard.check()` and `test_locks_after_max_attempts`; settings: `LOGIN_MAX_ATTEMPTS`, `LOCKOUT_MINUTES`.
- **Holds · New:** An administrator can unlock any locked account. — `test_admin_unlocks` and the QA unlock scenario passed; guarded by `POST /admin/users/{id}/unlock` and `test_admin_unlocks`; settings: `admin` role.

## Risk
- **High:** R1 is violated (SEC-001) — remove the password from the new log message and test at `DEBUG`.
- **Medium:** The lock can be switched off — keep the default setting.

## Verification
- `tests` → passed; QA passed; one open review finding (SEC-001).

## How to revert
Revert the merge commit.
"""
CSP_META = (
    """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; """
    """style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'">"""
)


class OverviewTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.repo = self.workspace / "repo"
        self.repo.mkdir()
        self.env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Overview Tests",
            "GIT_AUTHOR_EMAIL": "overview@example.invalid",
            "GIT_COMMITTER_NAME": "Overview Tests",
            "GIT_COMMITTER_EMAIL": "overview@example.invalid",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.git("init", "-q", "-b", "main")
        self.put("seed.py", "# base\n")
        self.base = self.commit("Base")
        self.git("checkout", "-qb", "feature/x")
        self.html = self.workspace / "overview.html"
        self.pr = self.workspace / "pr.md"

    def git(self, *args: str) -> str:
        return self.run_command("git", *args, check=True).stdout.strip()

    def run_command(self, *args: str | Path, check: bool = False) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(args), cwd=self.repo, env=self.env, check=check,
            capture_output=True, encoding="utf-8", timeout=10,
        )

    def cli(self, *args: str | Path, code: int = 0) -> str:
        result = self.run_command(sys.executable, SCRIPT, *args)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def put(self, name: str, text: str) -> Path:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def commit(self, title: str, trailers: str = "") -> str:
        self.git("add", "--all")
        self.git("commit", "-qm", f"{title}\n\n{trailers}" if trailers else title)
        return self.git("rev-parse", "HEAD")

    def example(self) -> str:
        return (SKILL / "example.html").read_text(encoding="utf-8")

    def check(
        self, html: str | None = None, pr: str = BASE_PR, *,
        mode: str = "full", code: int = 0, final: bool = False,
    ) -> str:
        if final:
            paths = json.loads(self.cli("paths", "--slug", "feature-x"))
            self.html = self.repo / paths["html"]
            self.pr = self.repo / paths["pr"]
            check_args = ("--final", paths["html"], paths["pr"])
        else:
            check_args = (self.html, self.pr)
        self.html.write_text(self.example() if html is None else html, encoding="utf-8")
        self.pr.write_text(pr, encoding="utf-8")
        return self.cli("check", "--base", self.base, "--mode", mode, *check_args, code=code)

    def test_explicit_range_and_small_change_is_short(self) -> None:
        self.put("seed.py", "# base\nx = 1\ny = 2\nz = 3\n")
        self.commit("Add three lines")
        scope = json.loads(self.cli("scope", "--range", f"{self.base}..HEAD"))
        self.assertEqual((scope["base"], scope["base_source"], scope["mode"], scope["slug"]),
                         (self.base, "range", "short", "feature-x"))
        self.assertEqual(scope["totals"], {"files": 1, "added": 3, "deleted": 0})

    def test_mode_boundaries(self) -> None:
        for name, count in (("a.py", 48), ("b.py", 1), ("c.py", 1)):
            self.put(name, "x\n" * count)
        scope = json.loads(self.cli("scope"))
        self.assertEqual((scope["totals"]["files"], scope["totals"]["added"], scope["mode"]), (3, 50, "short"))
        self.put("a.py", "x\n" * 49)
        scope = json.loads(self.cli("scope"))
        self.assertEqual((scope["totals"]["added"], scope["mode"]), (51, "full"))
        self.put("a.py", "x\n")
        self.put("d.py", "x\n")
        scope = json.loads(self.cli("scope"))
        self.assertEqual((scope["totals"]["files"], scope["totals"]["added"], scope["mode"]), (4, 4, "full"))

    def test_default_base_is_merge_base_with_main(self) -> None:
        self.put("feature.py", "x = 1\n")
        self.commit("Feature commit")
        self.git("checkout", "-q", "main")
        self.put("main.py", "x = 2\n")
        self.commit("New main commit")
        self.git("checkout", "-q", "feature/x")
        scope = json.loads(self.cli("scope"))
        self.assertEqual((scope["base"], scope["base_source"]), (self.base, "main"))

    def test_review_artifacts_are_excluded_and_inputs_discovered(self) -> None:
        plan = "docs/plans/p.md"
        qa = "docs/testing/reports/r.md"
        review = "docs/reviews/2026-12-04-feature-x.md"
        self.put(plan, "# Plan title\n\n## Context\nFirst line.\nSecond line.\n\n### Task 1: Do it\n")
        self.put("feature.py", "x = 1\n")
        self.commit("Implement", f"Delivery-Plan: {plan}\nDelivery-Task: 1")
        self.put(qa, "## Summary\n- QA passed\n\n### [HIGH] QA-001: Broken\n**Status:** ✅ Fixed (2026-12-04)\n")
        self.commit("Record QA", f"Delivery-QA: {qa}")
        report = self.put(review, "### [LOW] SEC-001: Leak\n\n### Checks\n- Tests pass\n")
        feedback = self.put(review.replace(".md", "-feedback.md"), "# Feedback\n")
        os.utime(report, (10000, 10000))
        os.utime(feedback, (13600, 13600))
        scope = json.loads(self.cli("scope"))
        self.assertEqual([entry["path"] for entry in scope["files"]], ["feature.py"])
        self.assertEqual(scope["excluded_artifacts"], 4)
        inputs = scope["inputs"]
        self.assertEqual(inputs["plans"], [{"path": plan, "title": "Plan title",
                                           "intro": "First line. Second line.", "tasks": ["Task 1: Do it"]}])
        self.assertEqual(inputs["review"], {"path": review, "checks": ["- Tests pass"], "findings": [
            {"id": "SEC-001", "title": "Leak", "severity": "LOW", "status": "open"},
        ]})
        self.assertEqual(inputs["qa"]["path"], qa)
        self.assertEqual(inputs["qa"]["summary"], ["- QA passed"])
        self.assertEqual(inputs["qa"]["findings"][0]["status"], "✅ Fixed (2026-12-04)")
        self.assertEqual([(commit["plan"], commit["task"]) for commit in scope["commits"]],
                         [(plan, "1"), (None, None)])

    def test_discovers_changed_plans_without_rejecting_deleted_plans(self) -> None:
        deleted_plan = "docs/plans/obsolete.md"
        self.put(deleted_plan, "# Obsolete plan\n")
        base = self.commit("Track an old plan")
        (self.repo / deleted_plan).unlink()
        current_plan = "docs/plans/current.md"
        self.put(current_plan, "# Current plan\n")

        scope_args = ("scope", "--range", f"{base}..HEAD")
        inputs = json.loads(self.cli(*scope_args))["inputs"]
        self.assertEqual([plan["path"] for plan in inputs["plans"]], [current_plan])
        self.assertEqual(inputs["errors"], [])

        explicit = json.loads(self.cli(*scope_args, "--plan", deleted_plan))["inputs"]
        self.assertEqual(explicit["errors"], [f"plan {deleted_plan} rejected: not a regular file"])

    def test_discovers_review_slug_without_changing_output_slug(self) -> None:
        self.git("checkout", "-qb", "fix/login_timeout")
        legacy = "docs/reviews/2026-12-04-fix-logintimeout.md"
        legacy_report = self.put(legacy, "# Review\n")
        os.utime(legacy_report, (10000, 10000))
        scope = json.loads(self.cli("scope"))
        self.assertEqual(scope["inputs"]["review"]["path"], legacy)

        review = "docs/reviews/2026-12-04-fix-login_timeout-2.md"
        report = self.put(review, "### [LOW] MAINT-001: Timeout\n")
        os.utime(report, (13600, 13600))
        scope = json.loads(self.cli("scope"))
        self.assertEqual(scope["slug"], "fix-logintimeout")
        self.assertEqual(scope["inputs"]["review"], {"path": review, "checks": [], "findings": [
            {"id": "MAINT-001", "title": "Timeout", "severity": "LOW", "status": "open"},
        ]})

    def test_none_disables_discovery_and_unsafe_paths_are_rejected(self) -> None:
        self.put("docs/reviews/2026-12-04-feature-x.md", "# Review\n")
        self.put("docs/testing/reports/r.md", "# QA\n")
        self.put("docs/plans/real.md", "# Plan\n")
        (self.repo / "docs/plans/link.md").symlink_to("real.md")
        scope = json.loads(self.cli("scope", "--review", "none", "--qa", "none",
                                    "--plan", "../x.md", "--plan", "docs/plans/link.md"))
        self.assertIsNone(scope["inputs"]["review"])
        self.assertIsNone(scope["inputs"]["qa"])
        self.assertEqual(scope["inputs"]["plans"], [])
        errors = scope["inputs"]["errors"]
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith("plan ../x.md rejected: "))
        self.assertTrue(errors[1].startswith("plan docs/plans/link.md rejected: "))

    def test_uncommitted_changes_are_listed(self) -> None:
        self.put("seed.py", "# edited\n")
        self.put("fresh.py", "x = 1\n")
        self.put("docs/reviews/report.md", "# Review\n")
        scope = json.loads(self.cli("scope"))
        self.assertEqual(scope["uncommitted"], ["fresh.py", "seed.py"])

    def test_empty_scope_exits_3(self) -> None:
        self.assertEqual(json.loads(self.cli("scope", code=3)),
                         {"empty": True, "base": self.base, "base_short": self.base[:7]})

    def test_added_tests_are_named(self) -> None:
        self.put("tests/test_a.py", "def test_locks():\n    pass\n")
        self.put("web/a.test.ts", 'it("unlocks the account", () => {})\n')
        self.commit("Add Python and TypeScript tests")
        self.put("tests/UnlockTest.php", "<?php\npublic function testUnlock(): void {}\n")
        scope = json.loads(self.cli("scope"))
        self.assertEqual(scope["tests_added"], ["test_locks", "unlocks the account", "testUnlock"])

    def test_paths_create_a_self_ignoring_directory_and_avoid_collisions(self) -> None:
        args = ("paths", "--slug", "feature-x", "--date", "2026-12-04")
        paths = json.loads(self.cli(*args))
        self.assertEqual(paths["dir"], "docs/reviews/overviews")
        self.assertEqual((self.repo / paths["dir"] / ".gitignore").read_text(encoding="utf-8"),
                         "# Created by /code-review:overview: change overviews stay local and are never committed.\n*\n")
        for kind in ("html", "pr"):
            self.git("check-ignore", "-q", "--", paths[kind])
            self.assertEqual(Path(paths[f"{kind}_abs"]), Path(os.path.realpath(self.repo / paths[kind])))
            self.put(paths[kind], "Draft\n")
        for kind in ("template", "example"):
            self.assertTrue(Path(paths[kind]).is_file())
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "")
        second = json.loads(self.cli(*args))
        self.assertEqual(Path(second["html"]).name, "2026-12-04-feature-x-2-overview.html")
        self.assertEqual(Path(second["pr"]).name, "2026-12-04-feature-x-2-pr.md")
        self.cli("paths", "--slug", "../x", code=2)

    def test_report_commands_still_pick_the_review_report(self) -> None:
        name = "docs/reviews/2026-12-04-feature-x.md"
        report = self.put(name, "# Review\n")
        html = self.put("docs/reviews/overviews/2026-12-04-feature-x-overview.html", "Overview\n")
        pr = self.put("docs/reviews/overviews/2026-12-04-feature-x-pr.md", "PR\n")
        os.utime(report, (10000, 10000))
        for artifact in (html, pr):
            os.utime(artifact, (13600, 13600))
        for command in ("fix-all.md", "fix-report.md", "fix.md"):
            with self.subTest(command=command):
                lines = (PLUGIN / "commands" / command).read_text(encoding="utf-8").splitlines()
                if command == "fix.md":
                    ls = next(line for line in lines if line.startswith('ls -t "$target_dir"/*.md'))
                    shell = f"target_dir=docs/reviews; {ls}"
                else:
                    line = next(line for line in lines if line.startswith("newest_review="))
                    shell = f'{line}; printf %s "$newest_review"'
                self.assertEqual(self.run_command("bash", "-c", shell, check=True).stdout.strip(), name)
        allocator = PLUGIN / "scripts/allocate-feedback-file.sh"
        self.assertEqual(self.run_command("bash", allocator, "feature-x", check=True).stdout.strip(), name)

    def test_check_blocks_a_secret_from_the_diff_and_never_prints_it(self) -> None:
        token, password = "ghp_" + "x" * 36, "s3cr3t-value-1"
        self.put("seed.py", f'API_TOKEN = "{token}"\n')
        self.put(".env", f"DB_PASSWORD={password}\n")
        html = self.example().replace("</footer>", f"<code>{token}</code></footer>")
        pr = BASE_PR + f"\nCheck `{password}`.\n"
        output = self.check(html, pr, code=1)
        self.assertEqual(sum(line.startswith("problem: ") for line in output.splitlines()), 2)
        self.assertIn("ghp_…[REDACTED]", output)
        self.assertIn("s3cr…[REDACTED]", output)
        self.assertNotIn(token, output)
        self.assertNotIn(password, output)
        self.assertIn("deleted: ", self.check(html, pr, code=1, final=True))
        self.assertFalse(self.html.exists())
        self.assertFalse(self.pr.exists())
        self.assertEqual(self.check(html.replace(token, "ghp_…[REDACTED]"),
                                    pr.replace(password, "s3cr…[REDACTED]")).strip(), "check: ok")

    def test_final_check_rejects_out_of_scope_paths_before_reading_either_file(self) -> None:
        paths = json.loads(self.cli("paths", "--slug", "feature-x"))
        html = self.repo / paths["html"]
        pr = self.repo / paths["pr"]
        outside = self.workspace / pr.name
        unrelated = pr.with_name("notes.md")
        # Invalid UTF-8 would produce a read error if either path were opened.
        for path in (html, outside, unrelated):
            path.write_bytes(b"\xff")
        pr.symlink_to(outside)
        wrong_pair = pr.with_name("2026-12-04-other-pr.md")
        wrong_pair.write_bytes(b"\xff")
        for disallowed in (outside, unrelated, pr, wrong_pair):
            with self.subTest(path=disallowed):
                output = self.cli("check", "--base", self.base, "--mode", "full",
                                  "--final", html, disallowed, code=2)
                self.assertIn("--final accepts only artifacts allocated by paths", output)
                self.assertEqual(html.read_bytes(), b"\xff")
                self.assertEqual(disallowed.read_bytes(), b"\xff")
                self.assertEqual(outside.read_bytes(), b"\xff")
        self.assertTrue(pr.is_symlink())

    def test_final_check_rejects_tracked_artifact_names(self) -> None:
        paths = json.loads(self.cli("paths", "--slug", "feature-x"))
        html = self.put(paths["html"], self.example())
        pr = self.put(paths["pr"], BASE_PR)
        self.git("add", "-f", "--", paths["pr"])

        output = self.cli("check", "--base", self.base, "--mode", "full", "--final",
                          paths["html"], paths["pr"], code=2)
        self.assertIn("is not ignored by git", output)
        self.assertTrue(html.is_file())
        self.assertTrue(pr.is_file())

    def test_output_directory_must_not_be_a_symlink(self) -> None:
        outside = self.workspace / "external"
        outside.mkdir()
        directory = self.repo / "docs/reviews/overviews"
        directory.parent.mkdir(parents=True)
        directory.symlink_to(outside, target_is_directory=True)
        html = directory / "2026-12-04-feature-x-overview.html"
        pr = directory / "2026-12-04-feature-x-pr.md"
        for path in (html, pr):
            path.write_bytes(b"\xff")

        output = self.cli("check", "--base", self.base, "--mode", "full", "--final", html, pr, code=2)
        self.assertIn("must not contain a symbolic link", output)
        self.assertEqual(html.read_bytes(), b"\xff")
        self.assertEqual(pr.read_bytes(), b"\xff")
        if hasattr(os, "fork"):
            error = json.loads(self.cli("serve", "--repo", self.repo, "--ttl", "1", code=2))
            self.assertIn("must not contain a symbolic link", error["error"])

    def test_check_scans_a_long_diff_line_and_detects_credentials(self) -> None:
        assignment_value, url_value = "quoted-fixture-value", "url-fixture-value"
        self.put(
            "seed.py",
            "a" * 100_000 + f' API_TOKEN="{assignment_value}" -https://demo:{url_value}@example.invalid\n',
        )
        # The CLI runner enforces a ten-second timeout, including credential scanning.
        output = self.check(pr=BASE_PR + f"\nCheck `{assignment_value}` and `{url_value}`.\n", code=1)
        self.assertIn(f"secret from seed.py appears in {self.pr}: quot…[REDACTED]", output)
        self.assertIn(f"secret from seed.py appears in {self.pr}: url-…[REDACTED]", output)
        self.assertNotIn(assignment_value, output)
        self.assertNotIn(url_value, output)

    def test_check_rejects_unsafe_or_incomplete_html(self) -> None:
        example = self.example()
        cases = {
            "script": ("why", example.replace('id="why">', 'id="why"><script></script>')),
            "stylesheet": ("why", example.replace('id="why">', 'id="why"><link rel=stylesheet href=https://example.invalid/x>')),
            "image": ("why", example.replace('id="why">', 'id="why"><img src="https://example.invalid/x">')),
            "SVG fill": ("what", example.replace('<rect class="lane"', '<rect fill="#ff0000" class="lane"', 1)),
            "SVG style": ("what", example.replace('<rect class="lane"', '<rect style="opacity:1" class="lane"', 1)),
            "placeholder": ("summary", example.replace("<h1>", "<h1>{{TITLE}}", 1)),
            "id": ("evidence", example.replace(' id="evidence"', "", 1)),
            "mode": ("mode", example.replace('data-overview-mode="full"', 'data-overview-mode="short"', 1)),
            "answer": ("rules", re.sub(r'(id="rules">.*?)<p class="answer">.*?</p>', r"\1", example, count=1, flags=re.S)),
            "rule status": ("rules", example.replace('data-status="changed" data-verdict="holds"',
                                                     'data-status="maybe" data-verdict="holds"', 1)),
            "diagram": ("what", re.sub(r"<svg\b.*?</svg>", "", example, count=1, flags=re.S)),
            "figure kind": ("what", example.replace('<figure class="diagram">', "<figure>", 1)),
            "figure caption": ("changes", re.sub(r'(<figure class="mockup">.*?)<figcaption>.*?</figcaption>', r"\1",
                                                 example, count=1, flags=re.S)),
            "policies": ("policies", re.sub(r'<table class="policy-matrix">.*?</table>', "", example, count=1, flags=re.S)),
            "facts": ("summary", re.sub(r'<div class="fact">.*?</div>', "", example, count=1, flags=re.S)),
        }
        for defect, (section, html) in cases.items():
            with self.subTest(defect=defect):
                self.assertNotEqual(html, example)
                self.assertRegex(self.check(html, code=1), rf"(?m)^problem: .*{section}")

    def test_check_accepts_a_full_overview_without_a_figure_in_what(self) -> None:
        html = re.sub(r'<figure class="diagram">.*?</figure>', "", self.example(), count=1, flags=re.S)
        self.assertEqual(self.check(html).strip(), "check: ok")

    def test_check_requires_alt_text_on_a_screenshot(self) -> None:
        for alt, code, expected in (("", 1, "problem: #what figure.shot needs an img with alt text"),
                                    (' alt="The login form with the lock message"', 0, "check: ok")):
            with self.subTest(alt=alt):
                shot = f'<figure class="shot"><img src="data:image/png;base64,iVBORw0KGgo="{alt}><figcaption>x</figcaption></figure>'
                html = re.sub(r'<figure class="diagram">.*?</figure>', shot, self.example(), count=1, flags=re.S)
                self.assertIn(expected, self.check(html, code=code))

    def test_check_requires_a_valid_rule_verdict(self) -> None:
        for attribute in ("", ' data-verdict="maybe"'):
            with self.subTest(attribute=attribute):
                html = self.example().replace(' data-verdict="holds"', attribute, 1)
                self.assertIn("problem: #rules card 2 needs a valid data-verdict", self.check(html, code=1))

    def test_check_requires_rule_evidence(self) -> None:
        html = self.example().replace(' class="evidence"', "", 1)
        self.assertIn("problem: #rules card 1 needs .evidence", self.check(html, code=1))

    def test_check_requires_a_nonempty_span_rule_id(self) -> None:
        for markup in ('<span class="rule-id"> </span>', '<b class="rule-id">R1</b>'):
            with self.subTest(markup=markup):
                html = self.example().replace('<span class="rule-id">R1</span>', markup, 1)
                self.assertIn("problem: #rules card 1 needs a nonempty span.rule-id", self.check(html, code=1))

    def test_check_requires_origin_for_a_violated_rule(self) -> None:
        for attribute in ("", ' data-origin="maybe"'):
            with self.subTest(attribute=attribute):
                html = self.example().replace(' data-origin="change"', attribute, 1)
                self.assertIn("problem: #rules card 1 needs a valid data-origin", self.check(html, code=1))

    def test_check_requires_cards_in_verdict_then_status_order(self) -> None:
        example = self.example()
        cards = re.findall(r'<article class="rule card".*?</article>', example, flags=re.S)
        for order in ((1, 0, 2), (0, 2, 1)):
            with self.subTest(order=order):
                replacements = dict(zip(cards, (cards[index] for index in order)))
                html = re.sub(r'<article class="rule card".*?</article>',
                              lambda match: replacements[match[0]], example, flags=re.S)
                self.assertIn("problem: #rules cards must be sorted by verdict, then status",
                              self.check(html, code=1))

    def test_check_requires_a_bad_callout_with_a_violated_rule(self) -> None:
        html = self.example().replace('class="callout bad"', 'class="callout warn"', 1)
        self.assertEqual(self.check(html, code=1).strip(),
                         "problem: #summary needs a .callout.bad for violated rules")

    def test_check_rejects_a_bad_callout_without_a_violated_rule(self) -> None:
        html = self.example().replace(' data-verdict="violated"', ' data-verdict="at-risk"', 1)
        pr = BASE_PR.replace("1 violated · 0 at risk", "0 violated · 1 at risk").replace(
            "**Violated · Unchanged:**", "**At risk · Unchanged:**", 1,
        )
        self.assertEqual(self.check(html, pr, code=1).strip(),
                         "problem: #summary has a .callout.bad without any violated rule")

    def test_check_requires_a_high_risk_naming_the_violated_rule(self) -> None:
        example = self.example()
        cases = {
            "different rule": re.sub(r'(<article class="risk card">.*?<p>)R1\b', r"\g<1>R10", example, count=1),
            "medium only": example.replace('<span class="chip bad">High</span>',
                                           '<span class="chip warn">Medium</span>', 1),
        }
        for defect, html in cases.items():
            with self.subTest(defect=defect):
                self.assertNotEqual(example, html)
                self.assertEqual(self.check(html, code=1).strip(),
                                 "problem: #risks needs a High risk naming violated rule R1")

    def test_check_requires_a_risk_naming_the_at_risk_rule(self) -> None:
        html = self.example().replace('data-status="changed" data-verdict="holds"',
                                      'data-status="changed" data-verdict="at-risk"', 1)
        pr = BASE_PR.replace("0 at risk · 0 unverified · 2 hold", "1 at risk · 0 unverified · 1 hold").replace(
            "**Holds · Changed:**", "**At risk · Changed:**", 1,
        )
        self.assertEqual(self.check(html, pr).strip(), "check: ok")
        html = html.replace("(R2)", "(R20)")
        self.assertEqual(self.check(html, pr, code=1).strip(), "problem: #risks needs a risk naming at-risk rule R2")

    def test_check_rejects_active_markup_and_external_resources(self) -> None:
        example = self.example()
        cases = (
            ('<img src="data:," OnError="">', "event handler attribute onerror"),
            ('<a href="javascript:">Link</a>', "unsafe URL scheme in href"),
            ('<a href="f&#9;ile:">Link</a>', "unsafe URL scheme in href"),
            ('<a xlink:href="file:">Link</a>', "unsafe URL scheme in xlink:href"),
            ('<form action="file:"></form>', "unsafe URL scheme in action"),
            ('<button formaction="file:">Save</button>', "unsafe URL scheme in formaction"),
            ('<img srcset="/asset.png 1x">', "external resource attribute srcset"),
            ('<video poster="/asset.png"></video>', "external resource attribute poster"),
            ('<table background="/asset.png"></table>', "external resource attribute background"),
            ('<a href="#why" ping="/ping">Link</a>', "external resource attribute ping"),
            ('<audio src="/asset.ogg"></audio>', "external resource in <audio>"),
            ('<p style="background:url(/asset.png)">Text</p>', "unsafe inline CSS"),
            ('<p style="background:image-set()">Text</p>', "unsafe inline CSS"),
            (r'<p style="opacity:\31">Text</p>', "unsafe inline CSS"),
            ('<style>p {background:image-set("/asset.png" 1x)}</style>', "external CSS resource"),
            (r'<style>p {background:url(\68ttps://example.invalid/asset.png)}</style>', "external CSS resource"),
            ('<meta http-equiv="refresh" content="0">', "forbidden meta http-equiv"),
        )
        for markup, reason in cases:
            with self.subTest(markup=markup):
                html = example.replace('id="why">', f'id="why">{markup}', 1)
                self.assertIn(f"problem: #why: {reason}", self.check(html, code=1))

    def test_check_requires_the_exact_csp_as_the_first_head_element(self) -> None:
        example = self.example()
        first = f"<head>\n{CSP_META}"
        cases = (
            example.replace(CSP_META, "", 1),
            example.replace(CSP_META, CSP_META.replace("<meta ", "<meta  "), 1),
            example.replace(CSP_META, CSP_META.replace("font-src data:;", ""), 1),
            example.replace(first, f'<head>\n<meta name="description">\n{CSP_META}', 1),
            example.replace(first, f"<head>\nNot head content\n{CSP_META}", 1),
            example.replace(first, "<head>", 1).replace("</head>", f"</head>\n{CSP_META}", 1),
        )
        for html in cases:
            with self.subTest(head=html.partition("</head>")[0][:400]):
                self.assertNotEqual(html, example)
                self.assertIn("problem: HTML must begin <head> with the template Content-Security-Policy meta tag",
                              self.check(html, code=1))
        duplicate = example.replace(CSP_META, f"{CSP_META}\n{CSP_META}", 1)
        self.assertIn("problem: document: forbidden meta http-equiv", self.check(duplicate, code=1))

    def test_check_allows_self_contained_markup_and_normal_links(self) -> None:
        markup = (
            '<img src="data:,">'
            '<style>p {mask: url("#mask"); background: url(data:,);}</style>'
            '<p style="opacity:1">Text</p>'
            '<a href="https://example.invalid/">Reference</a>'
            '<a href="mailto:review@example.invalid">Contact</a>'
            '<pre>&lt;img onerror=""&gt;</pre>'
        )
        html = self.example().replace("<head>", "<head>\n<!-- Kept from the template -->", 1)
        html = html.replace('id="why">', f'id="why">{markup}', 1)
        self.assertEqual(self.check(html).splitlines()[-1], "check: ok")

    def test_check_keeps_artifacts_with_quoted_jsx(self) -> None:
        jsx = '<div style={{ color: "red" }} />'
        escaped = jsx.replace("<", "&lt;").replace(">", "&gt;")
        html = self.example().replace(
            'id="changes">', f'id="changes"><details><pre><code>{escaped}</code></pre></details>', 1,
        )
        pr = BASE_PR + f"\n- Quote `{jsx}`.\n"
        self.assertEqual(self.check(html, pr, final=True).splitlines()[-1], "check: ok")
        self.assertTrue(self.html.is_file())
        self.assertTrue(self.pr.is_file())

    def test_check_rejects_an_unfilled_pr_placeholder(self) -> None:
        pr = BASE_PR + "\n{{REVERT_STEP_2}}\n"
        self.assertIn("problem: PR contains an unfilled placeholder", self.check(pr=pr, code=1))

    def test_check_pr_section_rules(self) -> None:
        cases = {
            "order": BASE_PR.replace("## Risk", "## Temporary").replace(
                "## Verification", "## Risk").replace("## Temporary", "## Verification"),
            "missing": BASE_PR.replace("## What must stay true\n", ""),
            "extra": BASE_PR + "\n## Notes\nOther text.\n",
            "HTML": BASE_PR + "\n<details>More</details>\n",
            "mermaid": BASE_PR + "\n```mermaid\nflowchart LR\n```\n",
            "table": BASE_PR + "\n| First | Second |\n",
            "checkbox": BASE_PR + "\n- [ ] Verify again\n",
            "image": BASE_PR + "\n![x](y)\n",
        }
        for defect, pr in cases.items():
            with self.subTest(defect=defect):
                self.assertIn("problem: ", self.check(pr=pr, code=1))
        self.assertEqual(self.check(pr=BASE_PR + "\nUse `<T>` for the type.\n").strip(), "check: ok")

    def test_check_rejects_a_pr_rule_bullet_in_the_wrong_format(self) -> None:
        pr = BASE_PR.replace("\n## Risk\n", "\n- **Unknown · Changed:** Invalid verdict.\n\n## Risk\n")
        self.assertRegex(self.check(pr=pr, code=1),
                         r"(?m)^problem: PR What must stay true line \d+: invalid rule bullet$")

    def test_check_ignores_pr_rule_bullets_inside_code_fences(self) -> None:
        for marker in ("```", "~~~"):
            with self.subTest(marker=marker):
                pr = BASE_PR.replace(
                    "\n## Risk\n",
                    f"\n{marker}\n- Not a rule bullet\n- **Holds · New:** Also not a rule\n{marker}\n\n## Risk\n",
                )
                self.assertEqual(self.check(pr=pr).strip(), "check: ok")

    def test_check_rejects_different_rule_verdict_counts_in_html_and_pr(self) -> None:
        pr = BASE_PR.replace("0 unverified · 2 hold", "1 unverified · 1 hold").replace(
            "**Holds · Changed:**", "**Unverified · Changed:**", 1,
        )
        self.assertIn(
            "problem: PR What must stay true verdict counts differ: "
            "HTML {'violated': 1, 'at-risk': 0, 'unverified': 0, 'holds': 2}; "
            "PR {'violated': 1, 'at-risk': 0, 'unverified': 1, 'holds': 1}",
            self.check(pr=pr, code=1),
        )

    def test_readability_warnings_do_not_fail(self) -> None:
        example = self.example()
        long_sentence = " ".join(["word"] * 31) + "."
        for tag in ("p", "pre", "details"):
            with self.subTest(tag=tag):
                html = example.replace('id="why">', f'id="why"><{tag}>{long_sentence}</{tag}>', 1)
                output = self.check(html)
                self.assertEqual("warning: long sentence in #why" in output, tag == "p")
                self.assertEqual(output.splitlines()[-1], "check: ok")
        html = re.sub(r'(id="why">.*?<p class="answer">).*?</p>',
                      r"\1First. Second. Third.</p>", example, count=1, flags=re.S)
        self.assertIn("warning: ", self.check(html))

    def test_check_requires_exactly_one_definition_per_term(self) -> None:
        definition = '<span class="def" role="tooltip">A temporary block on signing in.</span>'
        for definitions in ("", definition * 2):
            with self.subTest(definitions=definitions):
                term = f'<span class="term" tabindex="0">a term with many words beyond five{definitions}</span>'
                html = self.example().replace('id="why">', f'id="why"><p>{term}</p>', 1)
                self.assertEqual(self.check(html, code=1).strip(),
                                 'problem: #why: .term "a term with many words" needs one nonempty .def')

    def test_check_rejects_an_empty_definition(self) -> None:
        term = '<span class="term" tabindex="0">lock<span class="def" role="tooltip"> &nbsp; </span></span>'
        html = self.example().replace('id="why">', f'id="why"><p>{term}</p>', 1)
        self.assertEqual(self.check(html, code=1).strip(),
                         'problem: #why: .term "lock" needs one nonempty .def')

    def test_check_requires_a_definition_to_be_a_direct_child_of_a_term(self) -> None:
        definition = '<span class="def" role="tooltip">A temporary block on signing in.</span>'
        for markup in (definition, f'<span class="term" tabindex="0">lock{definition}<span>{definition}</span></span>'):
            with self.subTest(markup=markup):
                html = self.example().replace('id="summary">', f'id="summary"><p>{markup}</p>', 1)
                self.assertEqual(self.check(html, code=1).strip(),
                                 "problem: #summary: .def must sit directly inside a .term")

    def test_check_rejects_a_leftover_glossary_id(self) -> None:
        for tag in ("section", "div"):
            with self.subTest(tag=tag):
                html = self.example().replace('<footer id="sources">',
                                              f'<{tag} id="glossary"></{tag}><footer id="sources">', 1)
                self.assertEqual(self.check(html, code=1).strip(),
                                 "problem: #glossary is replaced by inline .term definitions")

    def test_long_definition_warns_without_failing_check(self) -> None:
        definition = " ".join(["word"] * 21) + "."
        term = f'<span class="term" tabindex="0">lock<span class="def" role="tooltip">{definition}</span></span>'
        html = self.example().replace('id="why">', f'id="why"><details><p>{term}</p></details>', 1)
        self.assertEqual(self.check(html).splitlines(),
                         ["warning: .def in #why exceeds 20 words", "check: ok"])

    def test_definitions_do_not_count_toward_answer_readability(self) -> None:
        definition = (
            "A temporary block on signing in that gives staff time to confirm who owns an account "
            "after multiple failed attempts."
        )
        term = f'<span class="term" tabindex="0">lock<span class="def" role="tooltip">{definition}</span></span>'
        answer = (
            "The customer can see how many tries remain. After several tries the system gives the customer "
            f"a warning before applying a {term} to the account."
        )
        html = re.sub(r'(id="why">.*?<p class="answer">).*?</p>',
                      rf"\g<1>{answer}</p>", self.example(), count=1, flags=re.S)
        self.assertEqual(self.check(html).strip(), "check: ok")

    def test_text_formats_inline_definitions(self) -> None:
        term = '<span class="term" tabindex="0"><em>lock</em><span class="def" role="tooltip">A temporary block on signing in.</span></span>'
        html = self.example().replace('id="why">', f'id="why"><p>Staff can remove the {term}.</p>', 1)
        self.html.write_text(html, encoding="utf-8")
        self.assertIn("Staff can remove the lock [A temporary block on signing in.].",
                      self.cli("text", self.html).splitlines())

    def test_template_and_example_pass_check(self) -> None:
        template = (SKILL / "template.html").read_text(encoding="utf-8")
        full = re.sub(r"\{\{[A-Z0-9_]+\}\}", "x", template)
        self.assertNotIn("#glossary", full)
        template_pr = """## Summary
x

## What must stay true
**0 violated · 0 at risk · 0 unverified · 1 hold**

- **Holds · Changed:** x — x; guarded by x; settings: none.

## Risk
x

## Verification
x

## How to revert
x
"""
        self.assertEqual(self.check(full, template_pr).strip(), "check: ok")
        short = re.sub(r"<!-- full only -->\s*<(nav|section)\b.*?</\1>", "", full, flags=re.S)
        short = short.replace('data-overview-mode="full"', 'data-overview-mode="short"').replace(" with-toc", "")
        self.assertEqual(self.check(short, template_pr, mode="short").strip(), "check: ok")
        self.assertEqual(self.check().strip(), "check: ok")

    def test_text_gives_a_readable_outline(self) -> None:
        outline = self.cli("text", SKILL / "example.html")
        self.assertIn("# Lock an account after failed logins", outline)
        self.assertNotIn("Terms used", outline)
        self.assertIn("## Which rules must always hold?", outline)
        self.assertIn("Violated Unchanged · code touched R1", outline)
        self.assertIn("Evidence: SEC-001", outline)
        self.assertRegex(outline, r"(?m)^LOGIN_MAX_ATTEMPTS = 5.* \| — \| holds \| —$")
        self.assertIn("Unlocks the account in the admin panel [The page staff use to manage customer accounts.]", outline)
        self.assertRegex(outline, r"(?m)^\[diagram\]")
        self.assertRegex(outline, r"(?m)^\[mockup\] Mockup of the login form")
        self.assertNotIn("--panel", outline)
        self.assertNotIn("Count failures", outline)

    def test_serve_rejects_a_positional_directory(self) -> None:
        output = self.cli("serve", self.repo, "--ttl", "0", code=2)
        self.assertIn("unrecognized arguments", output)

    @unittest.skipUnless(hasattr(os, "fork"), "serve requires fork")
    def test_serve_serves_only_its_directory_and_detaches(self) -> None:
        contents = "<!doctype html>\n<h1>Local page</h1>\n"
        self.put("outside.txt", "Not served\n")
        self.put("docs/reviews/overviews/a.html", contents)
        server = json.loads(self.cli("serve", "--repo", self.repo, "--ttl", "120"))
        self.addCleanup(os.kill, server["pid"], signal.SIGTERM)
        with urlopen(server["url"] + "a.html", timeout=5) as response:
            self.assertEqual((response.status, response.read()), (200, contents.encode("utf-8")))
        for path in ("../outside.txt", ""):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as error:
                    urlopen(server["url"] + path, timeout=5).close()
                with error.exception:
                    self.assertEqual(error.exception.code, 404)

    @unittest.skipUnless(hasattr(os, "fork"), "serve requires fork")
    def test_serve_keeps_playwright_output_out_of_git(self) -> None:
        self.put("docs/reviews/overviews/a.html", "<h1>Local page</h1>\n")
        server = json.loads(self.cli("serve", "--repo", self.repo, "--ttl", "120"))
        self.addCleanup(os.kill, server["pid"], signal.SIGTERM)
        self.assertEqual(server["browser_output"], {"dir": ".playwright-mcp", "ignored": True})
        self.put(".playwright-mcp/page-1.yml", "- heading\n")
        self.put(".playwright-mcp/element-1.png", "png\n")
        status = self.git("status", "--porcelain", "--untracked-files=all")
        self.assertNotIn(".playwright-mcp", status)

    @unittest.skipUnless(hasattr(os, "fork"), "serve requires fork")
    def test_serve_ignores_new_playwright_files_beside_tracked_ones(self) -> None:
        self.put(".playwright-mcp/console-1.log", "committed by accident\n")
        self.commit("Track a browser log")
        self.put("docs/reviews/overviews/a.html", "<h1>Local page</h1>\n")
        server = json.loads(self.cli("serve", "--repo", self.repo, "--ttl", "120"))
        self.addCleanup(os.kill, server["pid"], signal.SIGTERM)
        self.assertEqual(server["browser_output"], {"dir": ".playwright-mcp", "ignored": True})
        self.put(".playwright-mcp/page-1.png", "png\n")
        self.assertNotIn(".playwright-mcp", self.git("status", "--porcelain", "--untracked-files=all"))
        self.assertEqual(self.git("ls-files", ".playwright-mcp"), ".playwright-mcp/console-1.log")

    @unittest.skipUnless(hasattr(os, "fork"), "serve requires fork")
    def test_serve_keeps_an_existing_playwright_gitignore(self) -> None:
        rules = "*.log\n"
        self.put(".playwright-mcp/.gitignore", rules)
        self.commit("Ignore browser logs only")
        self.put("docs/reviews/overviews/a.html", "<h1>Local page</h1>\n")
        server = json.loads(self.cli("serve", "--repo", self.repo, "--ttl", "120"))
        self.addCleanup(os.kill, server["pid"], signal.SIGTERM)
        self.assertEqual(server["browser_output"], {"dir": ".playwright-mcp", "ignored": False})
        self.assertEqual((self.repo / ".playwright-mcp/.gitignore").read_text(encoding="utf-8"), rules)

    @unittest.skipUnless(hasattr(os, "fork"), "serve requires fork")
    def test_serve_requires_one_loopback_host_with_its_port(self) -> None:
        self.put("docs/reviews/overviews/a.html", "<h1>Local page</h1>\n")
        server = json.loads(self.cli("serve", "--repo", self.repo, "--ttl", "120"))
        self.addCleanup(os.kill, server["pid"], signal.SIGTERM)
        address = urlsplit(server["url"])
        localhost = f"localhost:{address.port}"
        connection = HTTPConnection(address.netloc, timeout=5)
        self.addCleanup(connection.close)

        for method in ("GET", "HEAD"):
            for hosts, status in (
                ((address.netloc,), 200),
                ((localhost,), 200),
                ((), 404),
                ((f"example.invalid:{address.port}",), 404),
                (("localhost",), 404),
                (("localhost:0",), 404),
                ((localhost, localhost), 404),
            ):
                with self.subTest(method=method, hosts=hosts):
                    connection.putrequest(method, "/a.html", skip_host=True)
                    for host in hosts:
                        connection.putheader("Host", host)
                    connection.endheaders()
                    with connection.getresponse() as response:
                        response.read()
                        self.assertEqual(response.status, status)


if __name__ == "__main__":
    unittest.main()
