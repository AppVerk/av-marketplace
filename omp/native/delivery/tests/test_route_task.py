#!/usr/bin/env python3
"""Routing and QA eligibility contracts for delivery tasks.

Run: python3 omp/native/delivery/tests/test_route_task.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from route_task import check, layout, parse_plan, plan_findings, route, route_text, scan_delivery_log, split_testable  # noqa: E402

ROUTER = SCRIPTS / "route_task.py"


def write(root: Path, rel: str, content: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


class SplitTestableTest(unittest.TestCase):
    def test_excludes_docs_ci_tests_tooling_and_qa_configuration(self) -> None:
        paths = [
            "README.md",
            "docs/plans/x.md",
            "docs/testing/reports/r.md",
            "CHANGELOG.md",
            "LICENSE",
            "LICENSE.txt",
            "src/NOTICE.txt",
            "doc/parser.go",
            "docs/views.py",
            "spec/orders.rb",
            ".github/workflows/ci.yml",
            ".gitlab-ci.yml",
            "backend/tests/test_orders.py",
            "backend/app/conftest.py",
            "web/src/List.test.tsx",
            "web/e2e/login.spec.ts",
            "shop/tests/OrderTest.php",
            ".editorconfig",
            ".gitignore",
            "ruff.toml",
            "eslint.config.js",
            ".av/config.toml",
        ]
        self.assertEqual(split_testable(paths), ([], paths))

    def test_includes_code_dependencies_templates_and_runtime_configuration(self) -> None:
        paths = [
            "src/app.py",
            "backend/app/orders.py",
            "templates/index.html",
            "pyproject.toml",
            "requirements.txt",
            "package.json",
            "web/src/List.tsx",
            "migrations/0002_orders.sql",
            "Dockerfile",
            "config/settings.yaml",
            "shop/src/Controller/OrderController.php",
        ]
        self.assertEqual(split_testable(paths), (paths, []))

    def test_rule_boundaries(self) -> None:
        for path, excluded in (
            ("docs/conf.py", True),
            ("app/docs/views.py", False),
            ("src/doc/parser.go", False),
            ("api/spec/openapi.yaml", False),
            ("src/NOTICEBoard.tsx", False),
            ("src/LICENSEServer.ts", False),
            ("src/ABTest.php", False),
            ("src/Service/SpeedTest.php", False),
            ("src/attest.py", False),
            ("pkg/load_test.py", True),
        ):
            with self.subTest(path=path):
                expected = ([], [path]) if excluded else ([path], [])
                self.assertEqual(split_testable([path]), expected)

    def test_mixed_and_empty_inputs(self) -> None:
        for paths, expected in (
            (["README.md", "src/app.py"], (["src/app.py"], ["README.md"])),
            ([], ([], [])),
        ):
            with self.subTest(paths=paths):
                self.assertEqual(split_testable(paths), expected)


class RoutingFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        write(cls.root, "backend/pyproject.toml", '[project]\nname = "api"\ndependencies = ["fastapi"]\n')
        write(cls.root, "web/package.json", json.dumps({"dependencies": {"react": "^19", "@tanstack/react-query": "^5"}}))
        write(cls.root, "shop/composer.json", json.dumps({"require": {"symfony/framework-bundle": "^7"}}))
        write(cls.root, "tools/package.json", json.dumps({"dependencies": {"commander": "^12"}}))
        write(cls.root, "services/reports/pyproject.toml", '[project]\nname = "reports"\n')
        write(cls.root, "services/reports/web/package.json", json.dumps({"dependencies": {"react": "^19"}}))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def routed(self, *paths: str) -> dict:
        return route(self.root, list(paths))

    def run_router(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROUTER), *args], capture_output=True, text=True)


class RouteTest(RoutingFixture):
    def test_python_backend_task(self) -> None:
        r = self.routed("backend/app/orders.py", "backend/tests/test_orders.py")
        self.assertEqual((r["stack"], r["agent"]), ("python", "python-developer:developer"))

    def test_react_task(self) -> None:
        r = self.routed("web/src/List.tsx", "web/src/List.test.tsx")
        self.assertEqual((r["stack"], r["agent"]), ("frontend", "frontend-developer:developer"))

    def test_php_task(self) -> None:
        r = self.routed("shop/src/Controller/OrderController.php")
        self.assertEqual((r["stack"], r["agent"]), ("php", "php-developer:developer"))

    def test_new_file_in_missing_directory(self) -> None:
        self.assertEqual(self.routed("backend/app/billing/invoices.py")["stack"], "python")

    def test_backticks_and_line_range_are_stripped(self) -> None:
        r = self.routed("`backend/app/orders.py:120-145`")
        self.assertEqual(r["stack"], "python")
        self.assertEqual(r["files"], ["backend/app/orders.py"])

    def test_two_stacks_split(self) -> None:
        r = self.routed("backend/app/orders.py", "web/src/api.ts")
        self.assertEqual(r["stack"], "split")
        self.assertIsNone(r["agent"])
        self.assertEqual(set(r["groups"]), {"python", "frontend"})

    def test_docs_only_is_generic(self) -> None:
        r = self.routed("docs/a.md", "README.md")
        self.assertEqual((r["stack"], r["agent"]), ("generic", "delivery:implementer"))

    def test_node_without_react_is_generic(self) -> None:
        self.assertEqual(self.routed("tools/cli.ts")["stack"], "generic")

    def test_nearest_manifest_wins_for_nested_react_app(self) -> None:
        self.assertEqual(self.routed("services/reports/web/src/Chart.tsx")["stack"], "frontend")

    def test_python_file_of_nested_service(self) -> None:
        self.assertEqual(self.routed("services/reports/build.py")["stack"], "python")

    def test_python_file_outside_any_project(self) -> None:
        self.assertEqual(self.routed("scripts/gen.py")["stack"], "python")

    def test_web_file_under_python_project_is_generic(self) -> None:
        self.assertEqual(self.routed("backend/app/widget.ts")["stack"], "generic")

    def test_docs_beside_code_do_not_vote(self) -> None:
        r = self.routed("backend/app/orders.py", "docs/orders.md", "backend/pyproject.toml")
        self.assertEqual(r["stack"], "python")

    def test_no_paths_is_unknown(self) -> None:
        r = self.routed()
        self.assertEqual(r["stack"], "unknown")
        self.assertIsNone(r["agent"])


class RouteTextTest(RoutingFixture):
    """A task without a file list is routed from its text; the user is never asked."""

    def text(self, block: str, react: bool = True) -> dict:
        return route_text(self.root, block, react)

    def test_mentioned_code_path_routes_like_a_listed_file(self) -> None:
        r = self.text("### Task 1: Orders\nAdd pagination to `backend/app/orders.py`.")
        self.assertEqual((r["agent"], r["source"]), ("python-developer:developer", "text"))
        self.assertEqual(r["evidence"], ["python 1: `backend/app/orders.py`"])

    def test_uppercase_code_extensions_vote_like_listed_files(self) -> None:
        for path in ("SETUP.PY", "web/src/List.TSX"):
            with self.subTest(path=path):
                result = self.text(f"Rename `{path}`.")
                self.assertEqual((result["stack"], result["source"]), (self.routed(path)["stack"], "text"))

    def test_fenced_language_votes_for_its_stack(self) -> None:
        block = "### Task 1: Orders\n```php\n<?php\nfinal class Order {}\n```\n"
        self.assertEqual(self.text(block)["agent"], "php-developer:developer")

    def test_web_fence_is_frontend_only_in_a_react_repository(self) -> None:
        block = "### Task 1: List\n```tsx\nexport function List() {}\n```\n"
        self.assertEqual(self.text(block, react=True)["stack"], "frontend")
        self.assertEqual(self.text(block, react=False)["stack"], "generic")

    def test_web_path_follows_its_nearest_manifest(self) -> None:
        self.assertEqual(self.text("Update `tools/cli.ts`.")["stack"], "generic")
        self.assertEqual(self.text("Update `web/src/List.tsx`.")["stack"], "frontend")

    def test_bare_web_file_name_follows_the_repository(self) -> None:
        self.assertEqual(self.text("Update `List.tsx` and `useList.ts`.", react=True)["stack"], "frontend")
        self.assertEqual(self.text("Update `List.tsx` and `useList.ts`.", react=False)["stack"], "generic")

    def test_product_names_in_prose_are_not_code_paths(self) -> None:
        for name in ("Node.js", "Next.js", "Vue.js", "orders.py", "Order.php"):
            with self.subTest(name=name):
                r = self.text(f"### Task 1: CI\nUpgrade the CI runner to {name} 20.", react=True)
                self.assertEqual((r["stack"], r["source"]), ("generic", "default"))

    def test_schemeless_url_does_not_vote_as_code_path(self) -> None:
        r = self.text("See github.com/acme/api/blob/main/app/orders.py; write release notes.")
        self.assertEqual((r["stack"], r["source"]), ("generic", "default"))

    def test_dot_prefixed_paths_vote_like_listed_files(self) -> None:
        for path in ("./manage.py", ".github/scripts/check.py"):
            with self.subTest(path=path):
                r = self.text(f"Edit `{path}`.")
                self.assertEqual((r["stack"], r["source"]), ("python", "text"))

    def test_unquoted_directory_path_and_code_quoted_bare_name_still_vote(self) -> None:
        self.assertEqual(self.text("Update backend/app/orders.py.")["stack"], "python")
        self.assertEqual(self.text("Update `orders.py`.")["stack"], "python")
        self.assertEqual(self.text("```text\norders.py\n```")["stack"], "python")

    def test_bare_name_in_prose_does_not_hide_later_inline_code(self) -> None:
        r = self.text("The log says orders.py; update ``orders.py``.")
        self.assertEqual((r["stack"], r["source"]), ("python", "text"))
        self.assertEqual(r["evidence"], ["python 1: `orders.py`"])

    def test_majority_wins(self) -> None:
        block = "Touch `backend/app/orders.py`.\n```python\nx = 1\n```\n```tsx\n<List />\n```\n"
        r = self.text(block)
        self.assertEqual((r["stack"], r["source"]), ("python", "text"))
        self.assertEqual(r["evidence"], ["python 2: `backend/app/orders.py`, ```python", "frontend 1: ```tsx"])

    def test_tie_goes_to_the_generic_implementer(self) -> None:
        r = self.text("Wire `backend/app/orders.py` to `shop/src/Order.php`.")
        self.assertEqual((r["agent"], r["source"]), ("delivery:implementer", "default"))
        self.assertEqual(r["evidence"], ["php 1: `shop/src/Order.php`", "python 1: `backend/app/orders.py`"])

    def test_no_code_evidence_goes_to_the_generic_implementer(self) -> None:
        block = (
            "### Task 7: Deploy\n**Files:** none (journal).\n"
            "Open https://example.com/app.js and /srv/app/main.py, then update `README.md`.\n"
            "```bash\nssh root@host 'systemctl restart app'\n```\n```swift\nimport SwiftUI\n```\n"
        )
        self.assertEqual(self.text(block), {"stack": "generic", "agent": "delivery:implementer", "source": "default", "evidence": []})

    def test_code_in_the_task_does_not_split_it(self) -> None:
        block = "```python\nimport json\n```\n```python\nprint(json.dumps({}))\n```\n```css\n.list {}\n```\n"
        self.assertEqual(self.text(block, react=False)["stack"], "python")


PLAN = """# Plan

## Goal
Something.

### Task 1: Orders endpoint
**Commit:** feat: add orders endpoint

**Files:**
- Create: `backend/app/orders.py`
- Modify: `backend/app/main.py:10-20`
- Test: `backend/tests/test_orders.py`

Steps.

### Task 2: Docs
**Files:**
- Create: docs/orders.md

## Notes
Not part of task 2: `- Create: ignored.py`
"""


class ParsePlanTest(unittest.TestCase):
    def test_tasks_paths_and_commit(self) -> None:
        tasks = parse_plan(PLAN)
        self.assertEqual([t["task"] for t in tasks], [1, 2])
        self.assertEqual(tasks[0]["title"], "Orders endpoint")
        self.assertEqual(tasks[0]["commit"], "feat: add orders endpoint")
        self.assertEqual(
            tasks[0]["paths"],
            ["backend/app/orders.py", "backend/app/main.py:10-20", "backend/tests/test_orders.py"],
        )
        self.assertIsNone(tasks[1]["commit"])
        self.assertEqual(tasks[1]["paths"], ["docs/orders.md"])
        self.assertNotIn("Notes", tasks[1]["block"])

    def test_fenced_markdown_stays_inside_the_task(self) -> None:
        tasks = parse_plan(FENCED_PLAN)
        self.assertEqual([t["task"] for t in tasks], [1])
        self.assertEqual(tasks[0]["paths"], ["README.md"])
        self.assertIn("## Usage", tasks[0]["block"])
        self.assertTrue(tasks[0]["block"].endswith("Append it after the intro."), tasks[0]["block"])


class PlanFindingsTest(unittest.TestCase):
    def test_items_of_the_section_without_its_intro_fences_or_later_sections(self) -> None:
        self.assertEqual(plan_findings(FINDINGS_PLAN), FINDINGS)

    def test_plan_without_the_section_has_no_findings(self) -> None:
        self.assertEqual(plan_findings(PLAN), [])


FENCED_PLAN = """# Plan

### Task 1: Usage docs
**Files:**
- Modify: `README.md`

````markdown
## Usage

```python
from calc.ops import add
```

### Task 9: Not a task
- Create: `not/a/task/file.py`
````

Append it after the intro.

## Verification
- pytest
"""


FINDINGS_PLAN = """# Plan

### Task 1: Orders endpoint
**Files:**
- Modify: `backend/app/orders.py`

````markdown
## Open review findings

- [concern] Fenced example, not a finding.
````

## Verification
- pytest

## Open review findings

Plan Review (openai-codex/gpt-6-astra, round 1 of 3) found no blockers. These concerns remain open and do not block approval: decide on them when you approve the plan. The plan-review plugin wrote this section; any later review of the plan replaces it.

- [concern] Task 1: No test covers the change. Fix: Add a test.
- [blocker] Task 2: The script it runs does not exist.
  Fix: Name the existing script.

```text
## Fenced line, not a heading
```

### Notes
- [concern] Verification: The suite is not named. Fix: Run `pytest -q`.

## Appendix
- [concern] Outside the section.
"""

FINDINGS = [
    "- [concern] Task 1: No test covers the change. Fix: Add a test.",
    "- [blocker] Task 2: The script it runs does not exist.\n  Fix: Name the existing script.",
    "- [concern] Verification: The suite is not named. Fix: Run `pytest -q`.",
]


SPLIT_PLAN = """# Plan

### Task 1: Orders
**Files:**
- Modify: `backend/app/orders.py`
- Modify: `web/src/api.ts`

### Task 2: Notes
Write the release notes.

### Task 2: Docs
**Files:**
- Create: `docs/orders.md`
"""


class CheckTest(RoutingFixture):
    def test_reports_every_unroutable_task(self) -> None:
        result = check(self.root, SPLIT_PLAN)
        self.assertEqual(result["tasks"], 3)
        problems = result["problems"]
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(problems[0].startswith("Task 1 (Orders): touches several stacks"), problems[0])
        self.assertIn("python: backend/app/orders.py; frontend: web/src/api.ts", problems[0])
        self.assertTrue(problems[1].startswith("Task 2 appears 2 times"), problems[1])
        self.assertEqual(len(result["no_files"]), 1, result)
        self.assertTrue(result["no_files"][0].startswith("Task 2 (Notes): lists no files"), result)

    def test_routable_plan_has_no_problems(self) -> None:
        self.assertEqual(check(self.root, PLAN), {"tasks": 2, "problems": [], "no_files": [], "debug": False})

    def test_empty_task_title_does_not_consume_files_heading(self) -> None:
        plan = """### Task 1:
**Files:**
- Modify: `backend/app/orders.py`
"""
        self.assertEqual(parse_plan(plan), [])
        result = check(self.root, plan)
        self.assertEqual(result["tasks"], 0)
        self.assertTrue(any("### Task 1:" in problem for problem in result["problems"]), result)

    def test_empty_title_does_not_consume_commit_line(self) -> None:
        plan = """### Task 1:
**Commit:** feat: add orders
**Files:**
- Modify: `backend/app/orders.py`
"""
        self.assertEqual(parse_plan(plan), [])
        self.assertTrue(check(self.root, plan)["problems"])

    def test_empty_commit_does_not_consume_files_heading(self) -> None:
        plan = """### Task 1: Orders
**Commit:**
**Files:**
- Modify: `backend/app/orders.py`
"""
        tasks = parse_plan(plan)
        self.assertEqual(tasks[0]["commit"], None)
        result = check(self.root, plan)
        self.assertEqual(result["tasks"], 1)
        self.assertTrue(any("Commit" in problem for problem in result["problems"]), result)

    def test_empty_file_entry_does_not_consume_next_line(self) -> None:
        plan = """### Task 1: Orders
**Files:**
- Modify:
`backend/app/orders.py`
"""
        self.assertEqual(parse_plan(plan)[0]["paths"], [])
        result = check(self.root, plan)
        self.assertEqual(result["problems"], [])
        self.assertTrue(any("lists no files" in message for message in result["no_files"]), result)

    def test_invalid_task_heading_in_fence_is_not_reported(self) -> None:
        plan = """### Task 1: Orders
**Files:**
- Modify: `backend/app/orders.py`
```
### Task 2:
**Commit:**
```
"""
        self.assertEqual(check(self.root, plan), {"tasks": 1, "problems": [], "no_files": [], "debug": False})

    def test_malformed_numbered_heading_is_reported_beside_valid_task(self) -> None:
        plan = """### Task 1: Orders
**Files:**
- Modify: `backend/app/orders.py`
### Task 2 Docs
**Files:**
- Modify: `docs/orders.md`
"""
        result = check(self.root, plan)
        self.assertEqual(result["tasks"], 1)
        self.assertTrue(any("### Task 2 Docs" in problem for problem in result["problems"]), result)

    def test_non_task_headings_do_not_invalidate_research_plan(self) -> None:
        self.assertEqual(
            check(self.root, "# Research\n\n### Task queue\n\n### Task runner\n"),
            {"tasks": 0, "problems": [], "no_files": [], "debug": False},
        )


DEBUG_PLAN = """# Debug: Invoice total is a cent low

**Scope:** fix

## Problem
An invoice total is a cent lower than the sum of its line items.

## Initial research
- The reported difference is one cent. [source: the request]

## Hypotheses to test
1. The total is rounded before adding tax. Test: compare the intermediate totals.

## Reproduction
unknown
"""


class DebugPlanTest(RoutingFixture):
    def test_complete_debug_plan_passes_check(self) -> None:
        for scope in ("fix", "analysis"):
            for newline in ("\n", "\r\n"):
                with self.subTest(scope=scope, newline=newline):
                    plan = DEBUG_PLAN.replace("**Scope:** fix", f"**Scope:** {scope}").replace("\n", newline)
                    result = check(self.root, plan)
                    self.assertIs(result["debug"], True)
                    self.assertEqual(result, {"tasks": 0, "problems": [], "no_files": [], "debug": True})

    def test_missing_scope_and_section_and_empty_section_are_reported_in_order(self) -> None:
        plan = DEBUG_PLAN.replace("**Scope:** fix", "").replace(
            "An invoice total is a cent lower than the sum of its line items.", " \t"
        ).replace("## Reproduction\nunknown\n", "")
        result = check(self.root, plan)
        self.assertIs(result["debug"], True)
        self.assertEqual(result["problems"], [
            "Debug plan: add a '**Scope:** fix' or '**Scope:** analysis' line.",
            "Debug plan: add a '## Reproduction' section.",
            "Debug plan: the '## Problem' section is empty.",
        ])

        write(self.root, "invalid-debug-plan.md", plan)
        cli = self.run_router("check", str(self.root), "invalid-debug-plan.md")
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertEqual(json.loads(cli.stdout), result)

    def test_whitespace_only_section_is_empty_with_crlf(self) -> None:
        plan = DEBUG_PLAN.replace("## Reproduction\nunknown\n", "## Reproduction\n \t\n")
        self.assertEqual(check(self.root, plan.replace("\n", "\r\n"))["problems"], [
            "Debug plan: the '## Reproduction' section is empty.",
        ])

    def test_debug_title_with_valid_task_is_a_task_plan(self) -> None:
        plan = """# Debug: x

### Task 1: Correct the invoice total
**Files:**
- Modify: `backend/app/orders.py`
"""
        result = check(self.root, plan)
        self.assertIs(result["debug"], False)
        self.assertEqual(result["tasks"], 1)
        self.assertEqual(result["problems"], [])

    def test_malformed_task_candidate_still_prevents_debug_detection(self) -> None:
        result = check(self.root, "# Debug: x\n\n### Task 1\n")
        self.assertIs(result["debug"], False)
        self.assertEqual(result["problems"], [
            "Invalid task heading '### Task 1'. Use '### Task N: <title>' on one line.",
        ])

    def test_requires_the_first_unfenced_h1_to_have_a_debug_title(self) -> None:
        for plan in (
            "# Plan\n\n# Debug: x\n",
            "```markdown\n# Debug: x\n```\n",
            "# Debug report: x\n",
            "# Debug: \t\nA description on the next line.\n",
        ):
            with self.subTest(plan=plan):
                result = check(self.root, plan)
                self.assertIs(result["debug"], False)
                self.assertEqual(result["problems"], [])

    def test_fenced_heading_is_content_not_structure(self) -> None:
        plan = "~~~markdown\n# Plan\n### Task 1: Example\n~~~\n" + DEBUG_PLAN.replace(
            "## Reproduction\nunknown\n", "## Reproduction \t\n```sh\n## Comment\nreproduce\n```\n"
        )
        self.assertEqual(check(self.root, plan), {"tasks": 0, "problems": [], "no_files": [], "debug": True})

    def test_fenced_scope_and_required_heading_do_not_count(self) -> None:
        plan = DEBUG_PLAN.replace("**Scope:** fix", "```\n**Scope:** fix\n```").replace(
            "## Reproduction\nunknown\n", "~~~markdown\n## Reproduction\nunknown\n~~~\n"
        )
        self.assertEqual(check(self.root, plan)["problems"], [
            "Debug plan: add a '**Scope:** fix' or '**Scope:** analysis' line.",
            "Debug plan: add a '## Reproduction' section.",
        ])

    def test_existing_task_problems_are_unchanged(self) -> None:
        result = check(self.root, SPLIT_PLAN)
        self.assertIs(result["debug"], False)
        self.assertEqual(result["problems"], [
            "Task 1 (Orders): touches several stacks (python: backend/app/orders.py; "
            "frontend: web/src/api.ts). Split it into one task per stack.",
            "Task 2 appears 2 times. Number tasks 1, 2, 3… once each.",
        ])


class LayoutTest(RoutingFixture):
    def test_stacks_and_framework_evidence(self) -> None:
        result = layout(self.root)
        self.assertEqual(result["stacks"], ["python", "frontend", "php"])
        self.assertIn("backend/: python (fastapi)", result["lines"])
        self.assertIn("tools/: node (package.json)", result["lines"])


class CliTest(RoutingFixture):
    def test_plan_findings_prints_the_items_of_the_section(self) -> None:
        write(self.root, "findings-plan.md", FINDINGS_PLAN)
        result = self.run_router("plan-findings", str(self.root), "findings-plan.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"findings": FINDINGS})

    def test_plan_without_tasks_exits_2(self) -> None:
        write(self.root, "empty-plan.md", "# Nothing here\n")
        result = self.run_router("plan", str(self.root), "empty-plan.md")
        self.assertEqual(result.returncode, 2)
        self.assertIn("no '### Task N:' headings", result.stderr)

    def test_plan_rejects_duplicate_task_numbers(self) -> None:
        write(self.root, "duplicate-plan.md", """### Task 1: Orders
**Files:**
- Modify: `backend/app/orders.py`

### Task 1: Docs
**Files:**
- Modify: `docs/orders.md`
""")
        result = self.run_router("plan", str(self.root), "duplicate-plan.md")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Task 1 appears 2 times", result.stderr)

    def test_check_without_tasks_reports_zero(self) -> None:
        write(self.root, "empty-plan.md", "# Nothing here\n")
        result = self.run_router("check", str(self.root), "empty-plan.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"tasks": 0, "problems": [], "no_files": [], "debug": False})

    def test_check_cli_separates_tasks_without_files(self) -> None:
        write(self.root, "notes-plan.md", """### Task 1: Notes
Write release notes.

### Task 2: Orders
**Files:**
- Modify: `backend/app/orders.py`
""")
        result = self.run_router("check", str(self.root), "notes-plan.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        checked = json.loads(result.stdout)
        self.assertEqual(checked["tasks"], 2)
        self.assertEqual(checked["problems"], [])
        self.assertEqual(len(checked["no_files"]), 1, checked)
        self.assertIn("Task 1 (Notes)", checked["no_files"][0])

    def test_check_cli_reports_empty_title_and_commit(self) -> None:
        write(self.root, "invalid-plan.md", """### Task 1:
**Files:**
- Modify: `backend/app/orders.py`
### Task 2: Orders
**Commit:**
**Files:**
- Modify: `backend/app/orders.py`
""")
        result = self.run_router("check", str(self.root), "invalid-plan.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        checked = json.loads(result.stdout)
        self.assertEqual(checked["tasks"], 1)
        self.assertEqual(len(checked["problems"]), 2, checked)
        self.assertTrue(any("### Task 1:" in problem for problem in checked["problems"]), checked)
        self.assertTrue(any("empty **Commit:**" in problem for problem in checked["problems"]), checked)

    def test_plan_routes_every_task(self) -> None:
        write(self.root, "plan.md", PLAN)
        result = self.run_router("plan", str(self.root), "plan.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        routed = json.loads(result.stdout)
        self.assertEqual([(t["task"], t["agent"]) for t in routed], [(1, "python-developer:developer"), (2, "delivery:implementer")])

    def test_plan_routes_a_task_without_files_by_its_text(self) -> None:
        write(self.root, "text-plan.md", """### Task 1: Orders
Add pagination to `backend/app/orders.py`.

### Task 2: Deploy
Upgrade the CI runner to Node.js 20.
```bash
ssh root@host 'systemctl restart api'
```

### Task 3: Docs
**Files:**
- Modify: `docs/orders.md`
""")
        result = self.run_router("plan", str(self.root), "text-plan.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        routed = [(t["task"], t["agent"], t["source"]) for t in json.loads(result.stdout)]
        self.assertEqual(routed, [
            (1, "python-developer:developer", "text"),
            (2, "delivery:implementer", "default"),
            (3, "delivery:implementer", "files"),
        ])

    def test_plan_finds_react_package_below_three_levels(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write(root, "apps/shop/client/web/package.json", json.dumps({"dependencies": {"react": "^19"}}))
            write(root, "plan.md", "### Task 1: List\nUpdate `List.tsx`.\n")

            result = self.run_router("plan", str(root), "plan.md")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)[0]["agent"], "frontend-developer:developer")


class SlugTest(RoutingFixture):
    def test_external_heading_slug_drops_code_spans(self) -> None:
        with tempfile.TemporaryDirectory() as elsewhere:
            external = Path(elsewhere) / "random-name.md"
            external.write_text("# Fix `make clean` deleting `dist/`\n")
            result = self.run_router("slug", str(external))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "fix-make-clean-deleting-dist\n")

    def test_in_repo_plan_uses_filename_not_heading(self) -> None:
        plan = "docs/plans/2026-09-28-fix-orders-plan.md"
        write(self.root, plan, "# Different heading\n")
        result = self.run_router("slug", str(self.root / plan), "--in-repo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "fix-orders\n")

    def test_external_heading_strips_date_prefix_and_plan_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as elsewhere:
            external = Path(elsewhere) / "unhelpful.md"
            external.write_text("# 2026-09-28-Fix `make clean` Plan\n")
            result = self.run_router("slug", str(external))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "fix-make-clean\n")


class MessageTest(RoutingFixture):
    def setUp(self) -> None:
        write(self.root, "plan.md", PLAN)

    def test_message_uses_commit_and_exact_trailers(self) -> None:
        result = self.run_router("message", str(self.root), "plan.md", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "feat: add orders endpoint\n\nDelivery-Plan: plan.md\n"
            "Delivery-Task: 1\nDelivery-Task-Title: Orders endpoint\n",
        )

    def test_message_falls_back_to_chore_and_adds_review_trailer(self) -> None:
        result = self.run_router("message", str(self.root), "plan.md", "2", "--open-findings")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("chore: Docs\n\n"), result.stdout)
        self.assertTrue(
            result.stdout.endswith("Delivery-Task-Title: Docs\nDelivery-Review: accepted-with-open-findings\n"),
            result.stdout,
        )

    def test_message_rejects_unknown_task(self) -> None:
        result = self.run_router("message", str(self.root), "plan.md", "3")
        self.assertEqual(result.returncode, 2)
        self.assertIn("task 3 is not in", result.stderr)

    def test_message_rejects_unknown_option(self) -> None:
        result = self.run_router("message", str(self.root), "plan.md", "1", "--bogus")
        self.assertEqual(result.returncode, 2)

    def test_message_rejects_plan_outside_root(self) -> None:
        with tempfile.TemporaryDirectory() as elsewhere:
            external = Path(elsewhere) / "plan.md"
            external.write_text(PLAN)
            result = self.run_router("message", str(self.root), str(external), "1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("plan must be inside", result.stderr)

    def test_message_rejects_plan_without_tasks(self) -> None:
        write(self.root, "empty.md", "# Empty\n")
        result = self.run_router("message", str(self.root), "empty.md", "1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("no '### Task N:' headings", result.stderr)

    def test_message_rejects_duplicate_task_numbers(self) -> None:
        write(self.root, "duplicate.md", "### Task 1: First\n### Task 1: Second\n")
        result = self.run_router("message", str(self.root), "duplicate.md", "1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Task 1 appears 2 times", result.stderr)


class ScanDeliveryLogTest(unittest.TestCase):
    def test_exact_plan_and_titles_with_conflicts(self) -> None:
        rel = "docs/plans/plan.md"
        titles = {1: "Orders endpoint", 2: "Docs"}
        log = (
            "other\0feat: other\n\nDelivery-Plan: docs/plans/plan.md.bak\n"
            "Delivery-Task: 1\nDelivery-Task-Title: Orders endpoint\n\0\n"
            "first\0feat: docs\n\nDelivery-Plan: docs/plans/plan.md\n"
            "Delivery-Task: 2\nDelivery-Task-Title: Docs\n\0\n"
            "unknown\0Delivery-Plan: docs/plans/plan.md\nDelivery-Task: 9\n"
            "Delivery-Task-Title: Other\n\0\n"
            "changed\0Delivery-Plan: docs/plans/plan.md\nDelivery-Task: 1\n"
            "Delivery-Task-Title: Old name\n\0\n"
            "missing\0Delivery-Plan: docs/plans/plan.md\nDelivery-Task: 1\n\0\n"
            "matched\0Delivery-Plan: docs/plans/plan.md\nDelivery-Task: 1\n"
            "Delivery-Task-Title: Orders endpoint\n\0\n"
        )

        done, conflicts, first = scan_delivery_log(log, rel, titles)

        self.assertEqual(done, {1, 2})
        self.assertEqual(conflicts, [
            {"commit": "changed", "task": 1, "committed_title": "Old name", "plan_title": "Orders endpoint"},
            {"commit": "missing", "task": 1, "committed_title": None, "plan_title": "Orders endpoint"},
        ])
        self.assertEqual(first, "first")

    def test_qa_fix_commit_is_neither_done_nor_conflict(self) -> None:
        rel = "docs/plans/plan.md"
        log = (
            f"task-sha\0feat: orders\n\nDelivery-Plan: {rel}\n"
            "Delivery-Task: 1\nDelivery-Task-Title: Orders endpoint\n\0\n"
            f"qa-sha\0fix: apply QA fixes of delivery plan\n\nDelivery-Plan: {rel}\n"
            "Delivery-QA: docs/testing/reports/r.md\nDelivery-QA-Result: Pass\n\0\n"
        )

        done, conflicts, first_commit = scan_delivery_log(log, rel, {1: "Orders endpoint"})

        self.assertEqual(done, {1})
        self.assertEqual(conflicts, [])
        self.assertEqual(first_commit, "task-sha")

    def test_empty_log_has_no_first_commit(self) -> None:
        self.assertEqual(scan_delivery_log("", "docs/plans/plan.md", {1: "Orders"}), (set(), [], None))


class TestableCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        write(self.root, "README.md", "initial docs\n")
        write(self.root, "src/app.py", "initial code\n")
        self.commit(self.root, "init\n")
        write(self.root, "README.md", "changed docs\n")
        self.commit(self.root, "docs\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def commit(self, repo: Path, message: str) -> str:
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.com",
             "-c", "commit.gpgsign=false", "commit", "-q", "-F", "-"],
            input=message, text=True, check=True,
        )
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()

    def run_router(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(ROUTER), *args], capture_output=True, text=True)

    def test_docs_only_range_and_empty_range(self) -> None:
        for base, excluded in (("HEAD~1", ["README.md"]), ("HEAD", [])):
            with self.subTest(base=base):
                result = self.run_router("testable", str(self.root), base)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {
                    "testable": False, "files": [], "excluded": excluded,
                })

    def test_code_change_is_included_with_and_without_docs(self) -> None:
        write(self.root, "src/app.py", "changed code\n")
        self.commit(self.root, "code\n")

        for base, excluded in (("HEAD~2", ["README.md"]), ("HEAD~1", [])):
            with self.subTest(base=base):
                result = self.run_router("testable", str(self.root), base)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {
                    "testable": True, "files": ["src/app.py"], "excluded": excluded,
                })

    def test_move_into_tests_keeps_the_production_deletion_testable(self) -> None:
        (self.root / "tests").mkdir()
        subprocess.run(["git", "-C", str(self.root), "config", "diff.renames", "true"], check=True)
        subprocess.run(["git", "-C", str(self.root), "mv", "src/app.py", "tests/app.py"], check=True)
        self.commit(self.root, "move code into tests\n")

        result = self.run_router("testable", str(self.root), "HEAD~1")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "testable": True, "files": ["src/app.py"], "excluded": ["tests/app.py"],
        })

    def test_invalid_base_reports_git_error(self) -> None:
        result = self.run_router("testable", str(self.root), "no-such-ref")
        self.assertEqual(result.returncode, 2)
        self.assertRegex(result.stderr, r"bad revision|unknown revision")

    def test_option_like_base_cannot_write_output(self) -> None:
        output = self.root / "git-output"

        result = self.run_router("testable", str(self.root), f"--output={output}")

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(output.exists())
        self.assertEqual(result.stdout, "")

    def test_missing_base_reports_usage(self) -> None:
        result = self.run_router("testable", str(self.root))
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage: route_task.py testable <root> <base>", result.stderr)


class DoneTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        write(self.root, "docs/plans/plan.md", PLAN)
        self.initial = self.commit(self.root, "init\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def commit(self, repo: Path, message: str, signed: bool = False) -> str:
        subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.com",
             "-c", f"commit.gpgsign={'true' if signed else 'false'}", "commit", "-q", "--allow-empty", "-F", "-"],
            input=message, text=True, check=True,
        )
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()

    def run_router(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROUTER), *args], capture_output=True, text=True)

    def done(self) -> dict:
        result = self.run_router("done", str(self.root), "docs/plans/plan.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def delivery_message(self, number: int, title: str | None, plan: str = "docs/plans/plan.md") -> str:
        message = f"feat: x\n\nDelivery-Plan: {plan}\nDelivery-Task: {number}\n"
        if title is not None:
            message += f"Delivery-Task-Title: {title}\n"
        return message

    def test_done_without_delivery_commits_uses_head_as_base(self) -> None:
        self.assertEqual(self.done(), {"done": [], "conflicts": [], "base": self.initial})

    def test_done_recognizes_matching_title_and_uses_parent_as_base(self) -> None:
        self.commit(self.root, self.delivery_message(1, "Orders endpoint"))
        self.assertEqual(self.done(), {"done": [1], "conflicts": [], "base": self.initial})

    def test_done_ignores_signature_output_from_git_log(self) -> None:
        signing_key = self.root / ".git" / "signing-key"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(signing_key)],
            check=True, capture_output=True,
        )
        for option, value in (
            ("gpg.format", "ssh"),
            ("user.signingkey", str(signing_key)),
            ("log.showSignature", "true"),
        ):
            subprocess.run(["git", "-C", str(self.root), "config", option, value], check=True)
        self.commit(self.root, self.delivery_message(1, "Orders endpoint"), signed=True)
        sha = self.commit(self.root, self.delivery_message(1, "Old name"), signed=True)
        self.assertEqual(self.done(), {
            "done": [1],
            "conflicts": [{"commit": sha, "task": 1, "committed_title": "Old name", "plan_title": "Orders endpoint"}],
            "base": self.initial,
        })

    def test_done_ignores_substring_plan_match(self) -> None:
        sha = self.commit(self.root, self.delivery_message(1, "Orders endpoint", "docs/plans/plan.md.bak"))
        self.assertEqual(self.done(), {"done": [], "conflicts": [], "base": sha})

    def test_done_ignores_unknown_task_but_uses_its_commit_as_base(self) -> None:
        self.commit(self.root, self.delivery_message(9, "Other"))
        self.assertEqual(self.done(), {"done": [], "conflicts": [], "base": self.initial})

    def test_done_sorts_tasks_and_uses_first_delivery_parent(self) -> None:
        self.commit(self.root, self.delivery_message(2, "Docs"))
        self.commit(self.root, self.delivery_message(1, "Orders endpoint"))
        self.assertEqual(self.done(), {"done": [1, 2], "conflicts": [], "base": self.initial})

    def test_done_matches_backticks_in_title_byte_for_byte(self) -> None:
        write(self.root, "docs/plans/plan.md", "### Task 1: Rename `foo`\n")
        self.commit(self.root, self.delivery_message(1, "Rename `foo`"))
        self.assertEqual(self.done(), {"done": [1], "conflicts": [], "base": self.initial})

    def test_done_preserves_unicode_line_separator_in_title(self) -> None:
        title = "A\u2028B"
        write(self.root, "docs/plans/plan.md", f"### Task 1: {title}\n")
        message = self.run_router("message", str(self.root), "docs/plans/plan.md", "1")
        self.assertEqual(message.returncode, 0, message.stderr)
        self.commit(self.root, message.stdout)
        self.assertEqual(self.done(), {"done": [1], "conflicts": [], "base": self.initial})


    def test_done_reports_git_failure(self) -> None:
        with tempfile.TemporaryDirectory() as elsewhere:
            root = Path(elsewhere)
            write(root, "plan.md", PLAN)
            result = self.run_router("done", str(root), "plan.md")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a git repository", result.stderr)


if __name__ == "__main__":
    unittest.main()
