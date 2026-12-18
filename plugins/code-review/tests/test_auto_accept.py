"""Behavioral checks for code-review's opt-in policy, secret masking and documentation paths.

Run: PYTHONDONTWRITEBYTECODE=1 uv run python3 plugins/code-review/tests/test_auto_accept.py
"""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import cast
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "skills/decision-gate/scripts/auto_accept.py"
sys.path.insert(0, str(SCRIPT.parent))

from av_config.errors import InvalidConfig
from auto_accept import AutoAcceptConfig
from auto_accept import classify_doc_paths

BASE = "version = 1\n[code-review]\n"
INSTRUCTION = "instruction file, not documentation"
KEY = "code-review.auto_accept_min_confidence"
GATE_KEY = "code-review.auto_accept_gate"
AFTER_KEY = "code-review.after_review"
OVERVIEW_KEY = "code-review.overview_after_review"


class AutoAcceptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.state = Path(self.tmp.name) / "state"
        self.config_home = Path(self.tmp.name) / "config"
        self.user_file = self.config_home / "av/config.toml"
        self.put(".av/local.toml\n", ".git/info/exclude")

    def put(self, text: str, name: str = ".av/config.toml") -> Path:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def put_user(self, text: str) -> None:
        self.user_file.parent.mkdir(parents=True, exist_ok=True)
        self.user_file.write_text(text, encoding="utf-8")

    def tree(self) -> dict[str, tuple[str, bytes, int]]:
        """Every entry under the repository, .git included, without following links."""

        snapshot = {".": ("dir", b"", self.repo.lstat().st_mtime_ns)}
        for directory, names, files in os.walk(self.repo):
            for name in (*names, *files):
                path = Path(directory) / name
                status = path.lstat()
                key = path.relative_to(self.repo).as_posix()
                if path.is_symlink():
                    snapshot[key] = ("link", os.fsencode(os.readlink(path)), status.st_mtime_ns)
                elif path.is_dir():
                    snapshot[key] = ("dir", b"", status.st_mtime_ns)
                else:
                    snapshot[key] = ("file", path.read_bytes(), status.st_mtime_ns)

        return snapshot

    def cli(self, *args: str, repo: Path | None = None) -> subprocess.CompletedProcess[str]:
        # Insert before doc-paths' --, never among its path arguments.
        index = 3 if args[:2] == ("trust", "accept") else 1
        command = [*args[:index], "--repo", str(repo or self.repo), *args[index:]]
        return self.raw_cli(*command)

    def raw_cli(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=cwd or self.repo,
            env={
                **os.environ, "XDG_STATE_HOME": str(self.state),
                "XDG_CONFIG_HOME": str(self.config_home),
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def report(self, result: subprocess.CompletedProcess[str], code: int = 0) -> dict[str, object]:
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        self.assertEqual(result.stderr, "")
        value = json.loads(result.stdout)
        self.assertIsInstance(value, dict)
        return cast(dict[str, object], value)

    def test_missing_file_uses_disabled_policy(self) -> None:
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "missing-file")
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": None, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
        self.assertEqual(report["trust"], "not-required")

    def test_missing_table_uses_disabled_policy(self) -> None:
        self.put("version = 1\n")
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "missing-table")
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": None, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
        self.assertEqual(report["trust"], "not-required")

    def test_empty_table_does_not_need_trust(self) -> None:
        self.put(BASE)
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": None, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
        self.assertEqual(report["trust_subset"], {})
        self.assertEqual(report["trust"], "not-required")

    def test_threshold_is_trusted_and_changes_require_new_approval(self) -> None:
        self.put(BASE + "auto_accept_min_confidence = 90\n")
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": 90, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
        self.assertEqual(report["trust"], "new")
        self.assertEqual(report["trust_subset"], {KEY: 90})
        approved_hash = cast(str, report["trust_hash"])
        self.assertEqual(
            self.report(self.cli("trust", "accept", approved_hash)),
            {"trusted": approved_hash},
        )
        self.assertEqual(self.report(self.cli("config"))["trust"], "trusted")
        self.put(BASE + "auto_accept_min_confidence = 80\n")
        self.assertEqual(self.report(self.cli("config"))["trust"], "changed")

    def test_trust_is_scoped_to_each_worktree_real_path(self) -> None:
        self.put(BASE + "auto_accept_min_confidence = 90\n")
        subprocess.run(["git", "add", ".av/config.toml"], cwd=self.repo, check=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "config"],
            cwd=self.repo,
            check=True,
        )
        approved_hash = cast(str, self.report(self.cli("config"))["trust_hash"])
        self.report(self.cli("trust", "accept", approved_hash))
        worktree = Path(self.tmp.name) / "wt"
        subprocess.run(["git", "worktree", "add", "-q", str(worktree)], cwd=self.repo, check=True)
        self.assertEqual(self.report(self.cli("config", repo=worktree))["trust"], "new")
        self.assertEqual(self.report(self.cli("config"))["trust"], "trusted")

    def test_threshold_rejects_wrong_types_and_out_of_range_values(self) -> None:
        for value in ("69", "101", "-1", "0", '"90"', '"false"', "true", "90.5"):
            with self.subTest(value=value):
                self.put(BASE + f"auto_accept_min_confidence = {value}\n")
                report = self.report(self.cli("config"), 2)
                self.assertEqual(report["state"], "invalid")
                self.assertIn(
                    {"file": ".av/config.toml", "key": KEY, "error": "expected an integer from 70 to 100, or false"},
                    cast(list[dict[str, str]], report["errors"]),
                )
                self.assertNotIn("policy", report)
                self.assertEqual(report["trust_subset"], {})

    def test_threshold_accepts_both_boundaries(self) -> None:
        for value in (70, 100):
            with self.subTest(value=value):
                self.put(BASE + f"auto_accept_min_confidence = {value}\n")
                report = self.report(self.cli("config"))
                self.assertEqual(report["state"], "ok")
                self.assertEqual(report["policy"], {"auto_accept_min_confidence": value, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
                self.assertEqual(report["trust_subset"], {KEY: value})

    def test_unknown_plugin_key_is_invalid(self) -> None:
        self.put(BASE + "foo = 1\n")
        report = self.report(self.cli("config"), 2)
        self.assertIn(
            {"file": ".av/config.toml", "key": "code-review.foo", "error": "unknown key"},
            cast(list[dict[str, str]], report["errors"]),
        )
        self.assertNotIn("policy", report)

    def test_plugin_value_must_be_a_table(self) -> None:
        self.put("version = 1\ncode-review = 5\n")
        report = self.report(self.cli("config"), 2)
        self.assertIn(
            {"file": ".av/config.toml", "key": "code-review", "error": "expected a table"},
            cast(list[dict[str, str]], report["errors"]),
        )
        self.assertNotIn("policy", report)

    def test_stale_hash_cannot_record_trust(self) -> None:
        self.put(BASE + "auto_accept_min_confidence = 90\n")
        self.assertEqual(
            self.report(self.cli("trust", "accept", "0" * 64), 1),
            {"error": "trust hash changed; preview the current configuration"},
        )
        self.assertEqual(self.report(self.cli("config"))["trust"], "new")

    def test_invalid_configuration_cannot_be_trusted(self) -> None:
        self.put(BASE + "auto_accept_min_confidence = 69\n")
        self.assertEqual(
            self.report(self.cli("trust", "accept", "0" * 64), 2),
            {"error": "invalid config cannot be trusted"},
        )

    def test_local_override_has_local_provenance(self) -> None:
        self.put(BASE)
        self.put("[code-review]\nauto_accept_min_confidence = 95\n", ".av/local.toml")
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": 95, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
        self.assertEqual(cast(dict[str, str], report["provenance"])[KEY], ".av/local.toml")

    def test_local_override_cannot_supply_shared_plugin_presence(self) -> None:
        for value in ("95", '"x"'):
            with self.subTest(value=value, state="missing-file"):
                self.put(
                    f"[code-review]\nauto_accept_min_confidence = {value}\n",
                    ".av/local.toml",
                )
                report = self.report(self.cli("config"))
                self.assertEqual(report["state"], "missing-file")
                self.assertEqual(report["policy"], {"auto_accept_min_confidence": None, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
                self.assertEqual(report["trust_subset"], {})
                self.assertEqual(report["trust"], "not-required")

        self.put("[code-review]\nauto_accept_min_confidence = 95\n", ".av/local.toml")
        self.put("version = 1\n")
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "missing-table")
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": None, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
        self.assertEqual(report["trust_subset"], {})
        self.assertEqual(report["trust"], "not-required")

        self.put('version = 1\n[env.values]\nGREETING = "env:AV_GREETING"\n')
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "missing-table")
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": None, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})
        self.assertEqual(report["trust_subset"], {"env.values.GREETING": "env:AV_GREETING"})
        self.assertEqual(report["trust"], "new")

    def test_user_only_policy_does_not_require_repository_trust(self) -> None:
        self.put_user(BASE + "auto_accept_min_confidence = 90\n")
        report = self.report(self.cli("config"))
        self.assertFalse((self.repo / ".av").exists())
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["policy"], {
            "auto_accept_min_confidence": 90, "auto_accept_gate": "analyst",
            "after_review": "ask",
            "overview_after_review": True,
        })
        self.assertEqual(report["trust"], "not-required")
        self.assertEqual(report["trust_subset"], {})
        self.assertEqual(cast(dict[str, str], report["provenance"])[KEY], str(self.user_file))

    def test_user_decision_model_gate_does_not_require_trust(self) -> None:
        self.put_user(BASE + 'auto_accept_min_confidence = 90\nauto_accept_gate = "decision-model"\n')
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["policy"], {
            "auto_accept_min_confidence": 90, "auto_accept_gate": "decision-model",
            "after_review": "ask",
            "overview_after_review": True,
        })
        self.assertEqual(report["trust"], "not-required")
        self.assertEqual(report["trust_subset"], {})
        provenance = cast(dict[str, str], report["provenance"])
        self.assertEqual(provenance[KEY], str(self.user_file))
        self.assertEqual(provenance[GATE_KEY], str(self.user_file))

    def test_repository_decision_model_gate_is_pinned_but_analyst_is_not(self) -> None:
        self.put_user(BASE + "auto_accept_min_confidence = 90\n")
        for gate, subset, trust in (
            ("decision-model", {GATE_KEY: "decision-model"}, "new"),
            ("analyst", {}, "not-required"),
        ):
            with self.subTest(gate=gate):
                self.put(BASE + f'auto_accept_gate = "{gate}"\n')
                report = self.report(self.cli("config"))
                self.assertEqual(report["policy"], {
                    "auto_accept_min_confidence": 90, "auto_accept_gate": gate,
                    "after_review": "ask",
                    "overview_after_review": True,
                })
                self.assertEqual(report["trust_subset"], subset)
                self.assertEqual(report["trust"], trust)
                self.assertEqual(cast(dict[str, str], report["provenance"])[GATE_KEY], ".av/config.toml")

    def test_shared_false_vetoes_user_threshold_and_local_can_override(self) -> None:
        self.put_user(BASE + "auto_accept_min_confidence = 90\n")
        self.put(BASE + "auto_accept_min_confidence = false\n")
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["policy"], {
            "auto_accept_min_confidence": None, "auto_accept_gate": "analyst",
            "after_review": "ask",
            "overview_after_review": True,
        })
        self.assertEqual(report["trust"], "not-required")
        self.assertEqual(report["trust_subset"], {})
        self.assertEqual(cast(dict[str, str], report["provenance"])[KEY], ".av/config.toml")
        self.put("[code-review]\nauto_accept_min_confidence = 95\n", ".av/local.toml")
        report = self.report(self.cli("config"))
        self.assertEqual(report["policy"], {
            "auto_accept_min_confidence": 95, "auto_accept_gate": "analyst",
            "after_review": "ask",
            "overview_after_review": True,
        })
        self.assertEqual(report["trust_subset"], {KEY: 95})
        self.assertEqual(report["trust"], "new")
        self.assertEqual(cast(dict[str, str], report["provenance"])[KEY], ".av/local.toml")

    def test_local_policy_overrides_user_only_table_and_is_pinned(self) -> None:
        self.put_user(BASE + "auto_accept_min_confidence = 90\n")
        self.put(
            '[code-review]\nauto_accept_min_confidence = 95\nauto_accept_gate = "decision-model"\n',
            ".av/local.toml",
        )
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["policy"], {
            "auto_accept_min_confidence": 95, "auto_accept_gate": "decision-model",
            "after_review": "ask",
            "overview_after_review": True,
        })
        self.assertEqual(report["trust_subset"], {KEY: 95, GATE_KEY: "decision-model"})
        self.assertEqual(report["trust"], "new")
        provenance = cast(dict[str, str], report["provenance"])
        self.assertEqual(provenance[KEY], ".av/local.toml")
        self.assertEqual(provenance[GATE_KEY], ".av/local.toml")

    def test_false_is_allowed_in_every_layer_without_pinning(self) -> None:
        for layer in ("user", "shared", "local"):
            with self.subTest(layer=layer):
                self.put_user(BASE + "auto_accept_min_confidence = false\n")
                if layer == "shared":
                    self.put(BASE + "auto_accept_min_confidence = false\n")
                elif layer == "local":
                    self.put("[code-review]\nauto_accept_min_confidence = false\n", ".av/local.toml")
                report = self.report(self.cli("config"))
                self.assertEqual(report["state"], "ok")
                self.assertEqual(report["policy"], {
                    "auto_accept_min_confidence": None, "auto_accept_gate": "analyst",
                    "after_review": "ask",
                    "overview_after_review": True,
                })
                self.assertEqual(report["trust_subset"], {})
                self.assertEqual(report["trust"], "not-required")

    def test_gate_rejects_unknown_names_and_wrong_types(self) -> None:
        for value in ('"jev"', "1", "false"):
            with self.subTest(value=value):
                self.put(BASE + f"auto_accept_gate = {value}\n")
                report = self.report(self.cli("config"), 2)
                self.assertEqual(report["state"], "invalid")
                self.assertIn(
                    {"file": ".av/config.toml", "key": GATE_KEY, "error": 'expected "analyst" or "decision-model"'},
                    cast(list[dict[str, str]], report["errors"]),
                )
                self.assertNotIn("policy", report)
                self.assertEqual(report["trust_subset"], {})

    def test_after_review_accepts_each_action(self) -> None:
        for value in ("ask", "fix-all", "fix-report", "none"):
            with self.subTest(value=value):
                self.put(BASE + f'after_review = "{value}"\n')
                report = self.report(self.cli("config"))
                self.assertEqual(report["state"], "ok")
                self.assertEqual(cast(dict[str, object], report["policy"])["after_review"], value)
                self.assertEqual(cast(dict[str, str], report["provenance"])[AFTER_KEY], ".av/config.toml")

    def test_after_review_rejects_unknown_values_and_wrong_types(self) -> None:
        for value in ('"fix"', '"FIX-ALL"', '"fix_all"', '""', "1", "true"):
            with self.subTest(value=value):
                self.put(BASE + f"after_review = {value}\n")
                report = self.report(self.cli("config"), 2)
                self.assertEqual(report["state"], "invalid")
                self.assertIn(
                    {
                        "file": ".av/config.toml", "key": AFTER_KEY,
                        "error": 'expected "ask", "fix-all", "fix-report" or "none"',
                    },
                    cast(list[dict[str, str]], report["errors"]),
                )
                self.assertNotIn("policy", report)
                self.assertEqual(report["trust_subset"], {})

    def test_overview_after_review_is_a_boolean_from_either_file_and_never_pinned(self) -> None:
        for repository, user in ((BASE + "overview_after_review = false\n", None),
                                 ("version = 1\n", BASE + "overview_after_review = false\n")):
            with self.subTest(user_file=user is not None):
                self.put(repository)
                if user is not None:
                    self.put_user(user)
                report = self.report(self.cli("config"))
                self.assertEqual(report["state"], "ok")
                self.assertIs(cast(dict[str, object], report["policy"])["overview_after_review"], False)
                self.assertEqual(report["trust_subset"], {})
        for value in ('"false"', "0"):
            with self.subTest(value=value):
                self.put(BASE + f"overview_after_review = {value}\n")
                report = self.report(self.cli("config"), 2)
                self.assertIn(
                    {"file": ".av/config.toml", "key": OVERVIEW_KEY, "error": "expected true or false"},
                    cast(list[dict[str, str]], report["errors"]),
                )
                self.assertNotIn("policy", report)

    def test_repository_fix_all_is_pinned_but_other_actions_are_not(self) -> None:
        self.put(BASE + 'after_review = "fix-all"\n')
        report = self.report(self.cli("config"))
        self.assertEqual(report["trust_subset"], {AFTER_KEY: "fix-all"})
        self.assertEqual(report["trust"], "new")
        approved_hash = cast(str, report["trust_hash"])
        self.assertEqual(
            self.report(self.cli("trust", "accept", approved_hash)),
            {"trusted": approved_hash},
        )
        self.assertEqual(self.report(self.cli("config"))["trust"], "trusted")

        for value in ("ask", "fix-report", "none"):
            with self.subTest(value=value):
                self.put(BASE + f'after_review = "{value}"\n')
                report = self.report(self.cli("config"))
                self.assertEqual(report["trust_subset"], {})
                self.assertEqual(report["trust"], "not-required")

        self.put(BASE)
        self.put('[code-review]\nafter_review = "fix-all"\n', ".av/local.toml")
        report = self.report(self.cli("config"))
        self.assertEqual(report["trust_subset"], {AFTER_KEY: "fix-all"})
        self.assertEqual(cast(dict[str, str], report["provenance"])[AFTER_KEY], ".av/local.toml")

    def test_one_approval_covers_threshold_and_after_review(self) -> None:
        self.put(BASE + 'auto_accept_min_confidence = 90\nafter_review = "fix-all"\n')
        report = self.report(self.cli("config"))
        self.assertEqual(report["trust_subset"], {KEY: 90, AFTER_KEY: "fix-all"})
        approved_hash = cast(str, report["trust_hash"])
        self.assertEqual(
            self.report(self.cli("trust", "accept", approved_hash)),
            {"trusted": approved_hash},
        )
        self.assertEqual(self.report(self.cli("config"))["trust"], "trusted")

        for threshold, action in ((80, "fix-all"), (90, "ask")):
            with self.subTest(threshold=threshold, action=action):
                self.put(BASE + f'auto_accept_min_confidence = {threshold}\nafter_review = "{action}"\n')
                self.assertEqual(self.report(self.cli("config"))["trust"], "changed")

    def test_user_fix_all_is_not_pinned(self) -> None:
        self.put_user(BASE + 'after_review = "fix-all"\n')
        report = self.report(self.cli("config"))
        self.assertFalse((self.repo / ".av").exists())
        self.assertEqual(report["state"], "ok")
        self.assertEqual(cast(dict[str, object], report["policy"])["after_review"], "fix-all")
        self.assertEqual(report["trust_subset"], {})
        self.assertEqual(report["trust"], "not-required")
        self.assertEqual(cast(dict[str, str], report["provenance"])[AFTER_KEY], str(self.user_file))

    def test_local_after_review_cannot_supply_shared_plugin_presence(self) -> None:
        self.put('[code-review]\nafter_review = "fix-all"\n', ".av/local.toml")
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "missing-file")
        self.assertEqual(cast(dict[str, object], report["policy"])["after_review"], "ask")
        self.assertEqual(report["trust_subset"], {})

        self.put("version = 1\n")
        report = self.report(self.cli("config"))
        self.assertEqual(report["state"], "missing-table")
        self.assertEqual(cast(dict[str, object], report["policy"])["after_review"], "ask")
        self.assertEqual(report["trust_subset"], {})

    def test_user_values_use_policy_validation_with_user_provenance(self) -> None:
        for text, key, message in (
            ("auto_accept_min_confidence = true\n", KEY, "expected an integer from 70 to 100, or false"),
            ('auto_accept_gate = "jev"\n', GATE_KEY, 'expected "analyst" or "decision-model"'),
            ('after_review = "fix"\n', AFTER_KEY, 'expected "ask", "fix-all", "fix-report" or "none"'),
        ):
            with self.subTest(key=key):
                self.put_user(BASE + text)
                report = self.report(self.cli("config"), 2)
                self.assertEqual(report["state"], "invalid")
                self.assertIn(
                    {"file": str(self.user_file), "key": key, "error": message},
                    cast(list[dict[str, str]], report["errors"]),
                )
                self.assertNotIn("policy", report)

    def test_user_forbidden_keys_and_environment_disable_the_policy(self) -> None:
        for text, key in (("foo = 1\n", "code-review.foo"), ("[env]\n", "env")):
            with self.subTest(key=key):
                self.put_user(BASE + text)
                report = self.report(self.cli("config"), 2)
                self.assertEqual(report["state"], "invalid")
                self.assertIn(
                    {"file": str(self.user_file), "key": key, "error": "not allowed in the user config"},
                    cast(list[dict[str, str]], report["errors"]),
                )
                self.assertNotIn("policy", report)

    def test_explicit_config_home_is_preserved_when_accepting_trust(self) -> None:
        self.put_user(BASE + "auto_accept_min_confidence = 90\n")
        self.put(BASE + 'auto_accept_gate = "decision-model"\n')
        config = AutoAcceptConfig(self.repo, state_home=self.state, config_home=self.config_home)
        self.assertEqual(config.trust_subset, {GATE_KEY: "decision-model"})
        self.assertEqual(config.accept(config.trust_hash), {"trusted": config.trust_hash})
        reloaded = AutoAcceptConfig(self.repo, state_home=self.state, config_home=self.config_home)
        self.assertEqual(reloaded.trust, "trusted")
        self.assertEqual(reloaded.report()["policy"], {
            "auto_accept_min_confidence": 90, "auto_accept_gate": "decision-model",
            "after_review": "ask",
            "overview_after_review": True,
        })
        self.put_user(BASE + "foo = 1\n")
        with self.assertRaisesRegex(InvalidConfig, "invalid config cannot be trusted"):
            config.accept(config.trust_hash)

    def test_shared_environment_sources_are_trust_pinned(self) -> None:
        self.put(BASE + 'auto_accept_min_confidence = 90\n[env.values]\nGREETING = "env:AV_GREETING"\n')
        report = self.report(self.cli("config"))
        self.assertEqual(report["trust_subset"], {KEY: 90, "env.values.GREETING": "env:AV_GREETING"})
        self.assertEqual(report["trust"], "new")

    def test_literal_store_password_is_masked_in_trust_report(self) -> None:
        self.put(
            BASE + 'auto_accept_min_confidence = 90\n'
            '[env.stores.db]\nkind = "sql"\nengine = "postgres"\n'
            'host = "localhost"\nuser = "u"\nname = "db"\npassword = "literal:hunter2"\n'
        )
        result = self.cli("config")
        report = self.report(result)
        self.assertEqual(report["state"], "ok")
        self.assertEqual(
            cast(dict[str, object], report["trust_subset"])["env.stores.db.password"],
            "literal:***",
        )
        self.assertNotIn("hunter2", result.stdout)

    def test_regular_file_is_not_a_repository_directory(self) -> None:
        regular_file = self.put("text", "regular-file")
        self.assertEqual(
            self.report(self.cli("config", repo=regular_file), 2),
            {"error": "repository root is not a directory"},
        )

    def test_repository_defaults_to_git_root(self) -> None:
        self.put(BASE + "auto_accept_min_confidence = 90\n")
        nested = self.repo / "nested"
        nested.mkdir()
        report = self.report(self.raw_cli("config", cwd=nested))
        self.assertEqual(report["policy"], {"auto_accept_min_confidence": 90, "auto_accept_gate": "analyst", "after_review": "ask", "overview_after_review": True})

    def test_repository_outside_git_needs_explicit_root(self) -> None:
        self.assertEqual(
            self.report(self.raw_cli("config", cwd=Path(self.tmp.name)), 2),
            {"error": "repository root unavailable; supply --repo"},
        )

    def test_documentation_paths_use_positive_lexical_identification(self) -> None:
        documentation = [
            "docs/guide.md", "./docs/api/index.mdx", "README.md", "src/pkg/readme.rst",
            "CHANGELOG.md", "doc/x.adoc",
        ]
        other = [
            "requirements.txt", "CMakeLists.txt", "plugins/x/skills/y/SKILL.md", "CLAUDE.md",
            "notes.md", "docs/conf.py", "../docs/a.md", "/etc/docs/a.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *documentation, *other))
        self.assertEqual(report["documentation"], documentation)
        self.assertEqual(report["other"], other)
        reasons = cast(dict[str, str], report["reasons"])
        self.assertEqual(reasons["requirements.txt"], "not a documentation path")
        self.assertEqual(reasons["../docs/a.md"], "outside the repository")
        self.assertEqual(reasons["/etc/docs/a.md"], "outside the repository")

    def test_doc_paths_reject_loop_records_case_insensitively(self) -> None:
        documentation = [
            "docs/guide.md", "doc/guide.md", "README.md",
            "docs/reviews-guide.md", "docs/reviews-archive/guide.md",
            "docs/testing-guide/README.md", "docs/plans-archive/index.mdx",
        ]
        records = [
            "docs/reviews/finding.md", "docs/reviews/README.md",
            "docs/testing/reports/QA-001.md", "docs/testing/guide.mdx",
            "docs/plans/delivery.rst", "./docs/plans/CONTRIBUTING.adoc",
            "docs/Reviews/review.md", "DOCS/TESTING/reports/QA-001.md",
            "Docs/Plans/CHANGELOG.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *documentation, *records))
        self.assertEqual(report, {
            "documentation": documentation,
            "other": records,
            "reasons": {path: "review or QA record, not documentation" for path in records},
        })

    def test_doc_paths_reject_physical_record_targets_through_parent_aliases(self) -> None:
        (self.repo / "doc").mkdir()
        (self.repo / "src").mkdir()
        records = []

        for name in ("reviews", "testing", "plans"):
            target = self.put("# Record\n", f"docs/{name}/README.md")
            (self.repo / "doc" / name).symlink_to(target.parent, target_is_directory=True)
            records.append(f"doc/{name}/README.md")

        (self.repo / "docs/ordinary").symlink_to("reviews", target_is_directory=True)
        (self.repo / "src/records").symlink_to("../docs/reviews", target_is_directory=True)
        (self.repo / "doc/dangling").symlink_to("../docs/plans/missing", target_is_directory=True)
        records.extend([
            "docs/ordinary/README.md", "src/records/README.md", "doc/dangling/new.md",
        ])
        report = self.report(self.cli("doc-paths", "--", *records))
        self.assertEqual(report, {
            "documentation": [],
            "other": records,
            "reasons": {path: "review or QA record, not documentation" for path in records},
        })

    def test_documentation_paths_follow_parent_symlinks_and_reject_file_symlinks(self) -> None:
        self.put("# Guide\n", "docs/guide.md")
        (self.repo / "src").mkdir()
        (self.repo / "docs/link").symlink_to("../src", target_is_directory=True)
        (self.repo / "docs/sym.md").symlink_to("../src/app.py")
        external = Path(self.tmp.name) / "external"
        external.mkdir()
        (self.repo / "docs/external").symlink_to(external, target_is_directory=True)
        (self.repo / "docs/dangling").symlink_to("../src/missing", target_is_directory=True)
        (self.repo / "docs/dangling-out").symlink_to(external / "missing", target_is_directory=True)
        documentation = ["docs/guide.md", "docs/new/page.md"]
        other = [
            "docs/link/notes.md", "docs/sym.md", "docs/external/guide.md",
            "docs/dangling/page.md", "docs/dangling-out/page.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *documentation, *other))
        self.assertEqual(report["documentation"], documentation)
        self.assertEqual(report["other"], other)
        self.assertEqual(report["reasons"], {
            "docs/link/notes.md": "resolves to src/notes.md",
            "docs/sym.md": "symbolic link",
            "docs/external/guide.md": "outside the repository",
            "docs/dangling/page.md": "resolves to src/missing/page.md",
            "docs/dangling-out/page.md": "outside the repository",
        })

    def test_documentation_alias_may_resolve_to_another_documentation_directory(self) -> None:
        (self.repo / "docs").mkdir()
        (self.repo / "doc/shared").mkdir(parents=True)
        (self.repo / "docs/shared").symlink_to("../doc/shared", target_is_directory=True)
        report = self.report(self.cli("doc-paths", "--", "docs/shared/notes.md"))
        self.assertEqual(report, {"documentation": ["docs/shared/notes.md"], "other": [], "reasons": {}})

    def test_doc_paths_reject_symlink_loops_in_any_parent(self) -> None:
        (self.repo / "docs").mkdir()
        (self.repo / "docs/loop").symlink_to("loop", target_is_directory=True)
        (self.repo / "docs/cycle-a").symlink_to("cycle-b", target_is_directory=True)
        (self.repo / "docs/cycle-b").symlink_to("cycle-a", target_is_directory=True)
        paths = [
            "docs/loop/x.md",
            "docs/loop/new/deep/x.md",
            "docs/cycle-a/x.md",
            "docs/cycle-b/new/x.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [],
            "other": paths,
            "reasons": {path: "unresolvable path" for path in paths},
        })

    def test_doc_paths_reject_unsafe_characters_before_other_rules(self) -> None:
        for path in ("docs/it's.md", "docs/a\tb.md", "docs/a\x7fb.md", "/outside/it's.md"):
            with self.subTest(path=path):
                report = self.report(self.cli("doc-paths", "--", path))
                self.assertEqual(report, {"documentation": [], "other": [path], "reasons": {path: "unsafe characters"}})

    def test_doc_paths_reject_empty_and_parent_segments(self) -> None:
        paths = ["", "./../docs/a.md", "docs/../README.md"]
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [], "other": paths,
            "reasons": {path: "outside the repository" for path in paths},
        })

    def test_doc_paths_refuse_instruction_files_before_documentation_rules(self) -> None:
        paths = [
            ".claude/commands/README.md",
            "plugins/x/agents/CHANGELOG.md",
            "plugins-omp/x/commands/sub/Contributing.md",
            ".claude/rules/README.md",
            "docs/CLAUDE.md",
            "doc/AGENTS.md",
            "docs/guide/SKILL.md",
            "src/pkg/REVIEW.md",
            ".omp/agents/README.md",
            ".claude/skills/role/README.md",
            "plugins/x/skills/y/references/CHANGELOG.md",
            "pkg/.claude/commands/deep/README.md",
            "vendor/plugins/x/rules/README.md",
            ".omp/instructions/README.md",
            ".omp/prompts/README.md",
            ".omp/tools/README.md",
            ".claude/output-styles/README.md",
            ".opencode/commands/README.md",
            ".opencode/skills/topic/README.md",
            ".codex/skills/topic/README.md",
            ".agent/skills/topic/README.md",
            ".agents/skills/topic/README.md",
            "plugins-omp/x/prompts/README.md",
            "plugins-omp/x/tools/README.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [], "other": paths,
            "reasons": {path: INSTRUCTION for path in paths},
        })

    def test_doc_paths_refuse_prose_imports_but_keep_literal_examples(self) -> None:
        self.put(
            "Read @docs/architecture.md.\n"
            "Use ``see @docs/inline.md`` as an example.\n"
            "```markdown\nRead @docs/fenced.md\n```\n"
            "~~~markdown\nRead @docs/tilde.md\n~~~\n"
            "Contact user@docs/email.md and see @docs/new.md.\n",
            "AGENTS.md",
        )
        self.put("See @README.md, @notes.md and @docs/design\\ notes.md.\n", "CLAUDE.md")
        blocked = ["docs/architecture.md", "README.md", "notes.md", "docs/design notes.md", "docs/new.md"]
        allowed = ["docs/inline.md", "docs/fenced.md", "docs/tilde.md", "docs/email.md"]

        for path in blocked[:-1] + allowed:
            self.put("# Guide\n", path)

        report = self.report(self.cli("doc-paths", "--", *blocked, *allowed))
        self.assertEqual(report, {
            "documentation": allowed, "other": blocked,
            "reasons": {path: INSTRUCTION for path in blocked},
        })

    def test_doc_paths_refuse_config_context_imports_through_aliases(self) -> None:
        guide = self.put("# Guide\n", "docs/guide.md")
        self.put("See @../links/guide.md.\n", ".omp/AGENTS.md")
        self.put("See @../nested-guide.md.\n", "docs/topic/.claude/CLAUDE.md")
        self.put("# Guide\n", "docs/topic/nested-guide.md")
        self.put("See @../README.md.\n", ".agent/AGENTS.md")
        self.put("See @../CHANGELOG.md.\n", ".agents/AGENTS.md")
        self.put("# Guide\n", "docs/topic/unrelated.md")
        self.put("# Guide\n", "docs/topic/local.md")
        self.put("See @local.md.\n", "docs/topic/CLAUDE.md")
        (self.repo / "links").mkdir()
        (self.repo / "links/guide.md").symlink_to(guide)
        (self.repo / "manual").symlink_to("docs", target_is_directory=True)
        blocked = [
            "manual/guide.md", "manual/topic/local.md", "docs/topic/nested-guide.md", "README.md", "CHANGELOG.md",
        ]

        report = self.report(self.cli("doc-paths", "--", *blocked, "docs/topic/unrelated.md"))
        self.assertEqual(report, {
            "documentation": ["docs/topic/unrelated.md"], "other": blocked,
            "reasons": {path: INSTRUCTION for path in blocked},
        })

    def test_doc_paths_refuse_nested_imports_up_to_five_hops(self) -> None:
        self.put("Read @context/one.md.\n", "AGENTS.md")
        self.put("@two.md\n", "context/one.md")
        self.put("@one.md @three.md\n", "context/two.md")
        self.put("@four.md\n", "context/three.md")
        self.put("@../docs/guide.md\n", "context/four.md")
        self.put("@too-deep.md\n", "docs/guide.md")
        self.put("# Guide\n", "docs/too-deep.md")

        report = self.report(self.cli("doc-paths", "--", "docs/guide.md", "docs/too-deep.md"))
        self.assertEqual(report, {
            "documentation": ["docs/too-deep.md"], "other": ["docs/guide.md"],
            "reasons": {"docs/guide.md": INSTRUCTION},
        })

    def test_doc_paths_ask_when_context_imports_cannot_be_checked_inside_repo(self) -> None:
        external = Path(self.tmp.name) / "external.md"
        external.write_text("# Shared instructions\n", encoding="utf-8")
        self.put("See @../external.md.\n", "CLAUDE.md")
        self.put("# Guide\n", "README.md")

        report = self.report(self.cli("doc-paths", "--", "README.md"))
        self.assertEqual(report, {
            "documentation": [], "other": ["README.md"],
            "reasons": {"README.md": "instruction imports leave the repository"},
        })

    def test_doc_paths_match_instruction_names_and_segments_in_any_case(self) -> None:
        paths = [
            ".Claude/Commands/readme.md",
            "PLUGINS/x/AGENTS/changelog.md",
            "Plugins-OMP/x/Rules/sub/README.MD",
            ".OMP/Skills/s/Readme.rst",
            ".Claude/Output-Styles/readme.md",
            ".OpenCode/Skills/topic/readme.md",
            "docs/claude.md",
            "doc/Agents.md",
            "Docs/Skill.md",
            "docs/api/Review.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [], "other": paths,
            "reasons": {path: INSTRUCTION for path in paths},
        })

    def test_doc_paths_keep_ordinary_documentation_beside_instruction_names(self) -> None:
        paths = [
            "README.md",
            "docs/README.md",
            "src/README.md",
            "src/pkg/readme.rst",
            "doc/guide.md",
            "src/commands-guide/README.md",
            "src/commands/README.md",
            "docs/tools/guide.md",
            "docs/agents/guide.md",
            "docs/skills/index.md",
            ".claude-old/commands/README.md",
            "plugins-guide/x/agents/README.md",
            "plugins/x/README.md",
            "docs/CLAUDE-notes.md",
            "docs/agents-overview.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {"documentation": paths, "other": [], "reasons": {}})

    def test_doc_paths_refuse_instruction_files_in_manifest_plugins(self) -> None:
        self.put("{}\n", ".claude-plugin/plugin.json")
        self.put("{}\n", "omp/native/p/.omp-plugin/plugin.json")
        self.put("{}\n", "pkg/tool/.claude-plugin/plugin.json")
        paths = [
            "README.md",
            "commands/README.md",
            "omp/native/p/README.md",
            "omp/native/p/agents/README.md",
            "omp/native/q/agents/README.md",
            "omp/native/p/skills/s/README.md",
            "src/agents/README.md",
            "pkg/tool/commands/sub/CHANGELOG.md",
            "pkg/tool/docs/README.md",
        ]
        other = [
            "commands/README.md",
            "omp/native/p/agents/README.md",
            "omp/native/p/skills/s/README.md",
            "pkg/tool/commands/sub/CHANGELOG.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [
                "README.md", "omp/native/p/README.md", "omp/native/q/agents/README.md",
                "src/agents/README.md", "pkg/tool/docs/README.md",
            ],
            "other": other,
            "reasons": {path: INSTRUCTION for path in other},
        })

    def test_doc_paths_refuse_manifest_plugin_instructions_through_case_variant_absolute_link(self) -> None:
        repo = self.repo.resolve()
        upper_plugin = repo.parent / "REPO/PKG/TOOL"
        self.put("{}\n", "pkg/tool/.claude-plugin/plugin.json")

        if not upper_plugin.is_dir():
            self.skipTest("needs a case-insensitive file system")

        self.put("# Guide\n", "docs/README.md")
        (repo / "pkg/tool/commands").mkdir()
        (repo / "docs/tool").symlink_to(upper_plugin, target_is_directory=True)
        # Re-enter through the canonical path so final containment alone cannot
        # mask a missed inspection of the traversed plugin.
        (repo / "pkg/tool/commands/back").symlink_to(repo / "docs", target_is_directory=True)

        instruction = "docs/tool/commands/back/README.md"
        report = self.report(self.cli("doc-paths", "--", instruction, "docs/README.md"))
        self.assertEqual(report, {
            "documentation": ["docs/README.md"],
            "other": [instruction],
            "reasons": {instruction: INSTRUCTION},
        })

    def test_doc_paths_refuse_instruction_files_through_directory_aliases_both_ways(self) -> None:
        for directory in (
            ".claude/commands/sub", "plugins/x/agents", "docs/landing", "doc/rules-copy",
            "src", "plugins-omp/x",
        ):
            (self.repo / directory).mkdir(parents=True)

        self.put("{}\n", "pkg/tool/.claude-plugin/plugin.json")
        (self.repo / "pkg/tool/commands").mkdir()
        self.put("# Shared\n", "docs/shared-agents/README.md")

        for alias, target in (
            ("docs/guide", "../.claude/commands"),
            ("doc/team", "../plugins/x/agents"),
            ("src/tool", "../pkg/tool"),
            (".claude/agents", "../docs/shared-agents"),
            ("plugins-omp/x/rules", "../../doc/rules-copy"),
            ("docs/harness", "../.claude"),
            (".claude/commands/sub/b", "../../../docs/landing"),
            ("docs/through", "../.claude/commands/sub"),
            ("docs/shortcut", "../.claude/agents"),
        ):
            (self.repo / alias).symlink_to(target, target_is_directory=True)

        paths = [
            "docs/guide/README.md",
            "doc/team/notes.md",
            "src/tool/commands/README.md",
            ".claude/agents/README.md",
            "plugins-omp/x/rules/guide.md",
            "docs/harness/agents/README.md",
            "docs/through/b/README.md",
            "docs/shortcut/README.md",
        ]
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [], "other": paths,
            "reasons": {path: INSTRUCTION for path in paths},
        })

    def test_doc_paths_fold_unicode_in_instruction_names_and_link_targets(self) -> None:
        # Create directories with the exact target spelling so this also runs
        # on filesystems that do not fold Unicode case.
        (self.repo / "docs").mkdir()
        paths = []
        for alias, directory in (
            ("guide", ".claude/\u017fkills"),
            ("handbook", ".agent\u017f/rules"),
            ("reference", "plugin\u017f/tool/commands"),
        ):
            self.put("# Guide\n", f"{directory}/README.md")
            (self.repo / "docs" / alias).symlink_to(f"../{directory}", target_is_directory=True)
            paths.append(f"docs/{alias}/README.md")

        paths.append("docs/\u017fkill.md")
        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [], "other": paths,
            "reasons": {path: INSTRUCTION for path in paths},
        })

    def test_doc_paths_refuse_instruction_files_behind_aliased_roots(self) -> None:
        for directory in (".claude-real/sub", "packages/x", "docs", "plugins", "packages/w", "omp-real/y"):
            (self.repo / directory).mkdir(parents=True)

        for alias, target in (
            (".claude", ".claude-real"),
            ("docs/x", "../.claude"),
            ("plugins/x", "../packages/x"),
            ("docs/p", "../plugins/x"),
            ("docs/z", "../.claude/sub/.."),
            ("plugins-omp", "omp-real"),
            ("docs/po", "../plugins-omp"),
            ("omp-real/w", "../packages/w"),
        ):
            (self.repo / alias).symlink_to(target, target_is_directory=True)

        other = [
            "docs/x/commands/README.md",
            "docs/p/commands/README.md",
            "docs/z/commands/README.md",
            "docs/po/y/skills/README.md",
            "docs/po/w/agents/README.md",
        ]
        documentation = ["docs/x/README.md"]
        report = self.report(self.cli("doc-paths", "--", *other, *documentation))
        self.assertEqual(report, {
            "documentation": documentation, "other": other,
            "reasons": {path: INSTRUCTION for path in other},
        })

    def test_doc_paths_remember_names_when_a_link_reenters_a_directory(self) -> None:
        for directory in ("real", "pkgs/x"):
            (self.repo / directory).mkdir(parents=True)

        for alias, target in (
            (".claude", "real"),
            ("real/b", "../real/commands"),
            ("plugins", "pkgs"),
            ("pkgs/x/b", "../../pkgs/x/agents"),
        ):
            (self.repo / alias).symlink_to(target, target_is_directory=True)

        other = [".claude/b/README.md", "plugins/x/b/README.md"]
        documentation = [".claude/README.md"]
        report = self.report(self.cli("doc-paths", "--", *other, *documentation))
        self.assertEqual(report, {
            "documentation": documentation, "other": other,
            "reasons": {path: INSTRUCTION for path in other},
        })

    def test_doc_paths_remember_names_when_a_link_reenters_a_directory_in_another_case(self) -> None:
        (self.repo / "real").mkdir()

        if not (self.repo / "REAL").exists():
            self.skipTest("needs a case-insensitive file system")

        (self.repo / ".claude").symlink_to("real", target_is_directory=True)
        (self.repo / "real/b").symlink_to("../REAL/commands", target_is_directory=True)

        report = self.report(self.cli("doc-paths", "--", ".claude/b/README.md", ".claude/README.md"))
        self.assertEqual(report, {
            "documentation": [".claude/README.md"],
            "other": [".claude/b/README.md"],
            "reasons": {".claude/b/README.md": INSTRUCTION},
        })

    def test_doc_paths_flag_one_instruction_edit_in_a_mixed_list_without_writing(self) -> None:
        self.put("# Project\n", "README.md")
        self.put("# Guide\n", "docs/guide.md")
        self.put("# Commands\n", ".claude/commands/README.md")
        before = self.tree()
        documentation = ["README.md", "docs/guide.md"]
        other = [".claude/commands/README.md", ".claude/agents/new/README.md", "docs/AGENTS.md"]

        report = self.report(self.cli("doc-paths", "--", *documentation, *other))
        self.assertEqual(report, {
            "documentation": documentation, "other": other,
            "reasons": {path: INSTRUCTION for path in other},
        })
        self.assertEqual(self.tree(), before)
        self.assertFalse((self.repo / ".claude/agents").exists())
        self.assertFalse((self.repo / "docs/AGENTS.md").exists())

    def test_doc_paths_refuse_plugins_whose_manifest_cannot_be_inspected(self) -> None:
        (self.repo / "pkg/locked/.claude-plugin").mkdir(parents=True)
        (self.repo / "pkg/open").mkdir()
        real = os.lstat

        def fake(path: str | os.PathLike[str]) -> os.stat_result:
            if os.fspath(path).endswith("pkg/locked/.claude-plugin/plugin.json"):
                raise PermissionError(errno.EACCES, "denied")

            return real(path)

        with mock.patch.object(os, "lstat", side_effect=fake):
            report = classify_doc_paths(
                self.repo, ["pkg/locked/commands/README.md", "pkg/open/commands/README.md"],
            )

        self.assertEqual(report, {
            "documentation": ["pkg/open/commands/README.md"],
            "other": ["pkg/locked/commands/README.md"],
            "reasons": {"pkg/locked/commands/README.md": INSTRUCTION},
        })

    def test_doc_paths_refuse_plugins_with_aliased_manifest_directories(self) -> None:
        external = Path(self.tmp.name) / "external-manifest"
        external.mkdir()
        (external / "plugin.json").write_text("{}\n", encoding="utf-8")
        (self.repo / "pkg/linked").mkdir(parents=True)
        (self.repo / "pkg/dangling").mkdir()
        (self.repo / "pkg/linked/.claude-plugin").symlink_to(external, target_is_directory=True)
        (self.repo / "pkg/dangling/.omp-plugin").symlink_to("missing", target_is_directory=True)
        paths = ["pkg/linked/commands/README.md", "pkg/dangling/agents/README.md"]

        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": [], "other": paths,
            "reasons": {path: INSTRUCTION for path in paths},
        })

    def test_doc_paths_refuse_symlink_chains_too_long_to_inspect(self) -> None:
        (self.repo / "real").mkdir()
        (self.repo / "c40").symlink_to("real", target_is_directory=True)
        for index in range(39, -1, -1):
            (self.repo / f"c{index}").symlink_to(f"c{index + 1}", target_is_directory=True)

        (self.repo / "d1").symlink_to("real", target_is_directory=True)
        (self.repo / "d0").symlink_to("d1", target_is_directory=True)
        paths = ["c0/README.md", "d0/README.md"]

        report = self.report(self.cli("doc-paths", "--", *paths))
        self.assertEqual(report, {
            "documentation": ["d0/README.md"],
            "other": ["c0/README.md"],
            "reasons": {"c0/README.md": "unresolvable path"},
        })

    def test_doc_paths_require_at_least_one_path(self) -> None:
        self.assertEqual(
            self.report(self.cli("doc-paths", "--"), 2),
            {"error": "invalid command arguments; use --help"},
        )

    def test_command_help_and_usage_are_json(self) -> None:
        help_report = self.report(self.raw_cli("--help"))
        self.assertIn("doc-paths", cast(str, help_report["help"]))
        self.assertIn("trust", cast(str, help_report["help"]))
        self.assertEqual(
            self.report(self.raw_cli("unknown-command"), 2),
            {"error": "invalid command arguments; use --help"},
        )


if __name__ == "__main__":
    unittest.main()
