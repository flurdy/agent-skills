#!/usr/bin/env python3
"""Filesystem-isolated tests for the shared skill assembler."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
ASSEMBLER = REPOSITORY / "assemble.sh"
MAKEFILE = REPOSITORY / "Makefile"
MANAGED_ENV = (
    "SKILLS_DIR",
    "CLAUDE_SKILLS_DIR",
    "LEGACY_CODEX_SKILLS_DIR",
    "AGENTS_DIR",
    "PROMPTS_DIR",
    "PI_PROMPTS_DIR",
    "CLAUDE_COMMANDS_DIR",
    "SKIP_AGENTS",
    "SKIP_PROMPTS",
    "LAYERS_ORDER",
    "MACHINE",
    "CLIENTS",
    "PI_SETTINGS_FILE",
)


class AssembleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.shared = self.root / "shared"
        self.private = self.root / "private"
        self.home.mkdir()
        self.shared.mkdir()
        self.private.mkdir()
        self.skill(self.shared / "skills", "alpha", "shared")
        self.agent(self.shared / "agents", "reviewer.md", "shared")
        self.prompt(self.shared / "prompts", "about.md", "shared")

    @property
    def canonical(self) -> Path:
        return self.home / ".agents" / "skills"

    @property
    def claude(self) -> Path:
        return self.home / ".claude" / "skills"

    @property
    def codex(self) -> Path:
        return self.home / ".codex" / "skills"

    @property
    def agents(self) -> Path:
        return self.home / ".claude" / "agents"

    @property
    def prompts(self) -> Path:
        return self.home / ".agents" / "prompts"

    @property
    def pi_prompts(self) -> Path:
        return self.home / ".pi" / "agent" / "prompts"

    @property
    def claude_commands(self) -> Path:
        return self.home / ".claude" / "commands"

    def skill(self, root: Path, name: str, marker: str) -> Path:
        path = root / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {marker}\n---\n", encoding="utf-8"
        )
        return path

    def agent(self, root: Path, name: str, marker: str) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        path = root / name
        path.write_text(marker, encoding="utf-8")
        return path

    def prompt(self, root: Path, name: str, marker: str) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        path = root / name
        path.write_text(marker, encoding="utf-8")
        return path

    def environment(self, **overrides: str) -> dict[str, str]:
        environment = os.environ.copy()
        for name in MANAGED_ENV:
            environment.pop(name, None)
        environment.update(
            {
                "HOME": str(self.home),
                "SHARED_REPO": str(self.shared),
                "PRIVATE_REPO": str(self.private),
                "MACHINE": "test-machine",
            }
        )
        environment.update(overrides)
        return environment

    def run_assembler(
        self, *arguments: str, check: bool = True, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(ASSEMBLER), *arguments],
            capture_output=True,
            check=check,
            env=self.environment(**environment),
            text=True,
        )

    def run_make(
        self, target: str, *variables: str, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "make",
                "-f",
                str(MAKEFILE),
                target,
                f"SHARED_REPO={self.shared}",
                f"PRIVATE_REPO={self.private}",
                *variables,
            ],
            capture_output=True,
            check=check,
            cwd=REPOSITORY,
            env=self.environment(),
            text=True,
        )

    def assert_link(self, path: Path, target: Path) -> None:
        self.assertTrue(path.is_symlink(), f"expected symlink: {path}")
        self.assertEqual(str(target), os.readlink(path))

    def plan(self, **environment: str) -> tuple[dict, str]:
        result = self.run_assembler("apply", "--plan", **environment)
        return json.loads(result.stdout), hashlib.sha256(result.stdout.encode()).hexdigest()

    def managed_roots(self) -> list[Path]:
        return [
            self.canonical, self.claude, self.codex, self.agents,
            self.prompts, self.pi_prompts, self.claude_commands,
        ]

    def links(self) -> dict[str, str]:
        return {
            str(entry): os.readlink(entry)
            for root in self.managed_roots() if root.is_dir()
            for entry in root.iterdir() if entry.is_symlink()
        }

    def observed_operations(self, before: dict[str, str], after: dict[str, str]) -> list[dict]:
        operations = []
        for path in sorted(before.keys() | after.keys()):
            old, new = before.get(path), after.get(path)
            if old is None:
                operations.append({"action": "create", "path": path, "target": new})
            elif new is None:
                operations.append({"action": "remove", "path": path, "currentTarget": old})
            elif old != new:
                operations.append({"action": "replace", "path": path, "target": new, "currentTarget": old})
        return operations

    def link_operations(self, plan: dict) -> list[dict]:
        return [operation for operation in plan["operations"] if operation["action"] != "mkdir"]

    def test_plan_is_read_only_and_matches_a_fresh_apply(self) -> None:
        plan, digest = self.plan()

        self.assertEqual("apply-plan/v1", plan["schemaVersion"])
        self.assertEqual("agent-skills", plan["installer"])
        self.assertEqual("test-machine", plan["inputs"]["machine"])
        self.assertEqual([], [path for path in (".agents", ".claude", ".pi", ".codex") if (self.home / path).exists()])
        self.assertEqual(
            sorted(str(root) for root in self.managed_roots()),
            sorted(destination["path"] for destination in plan["destinations"]),
        )
        self.assertTrue(all(not destination["exists"] for destination in plan["destinations"]))
        self.assertEqual(
            sorted(str(root) for root in self.managed_roots() if root != self.codex),
            sorted(operation["path"] for operation in plan["operations"] if operation["action"] == "mkdir"),
        )
        self.assertEqual(0, plan["unchanged"])

        self.run_assembler("apply", "--expect-plan", digest)

        self.assertEqual(self.observed_operations({}, self.links()), self.link_operations(plan))
        self.assert_link(self.claude / "alpha", self.canonical / "alpha")
        settled, _ = self.plan()
        self.assertEqual([], settled["operations"])
        self.assertEqual(6, settled["unchanged"])
        self.assertEqual([], [path.name for root in self.managed_roots() if root.is_dir() for path in root.glob(".agent-skills-stage.*")])

    def test_plan_lists_the_replacements_and_removals_apply_performs(self) -> None:
        self.run_assembler("apply")
        self.skill(self.private / "skills", "alpha", "private override")
        self.skill(self.shared / "skills", "beta", "shared")
        (self.shared / "prompts" / "about.md").unlink()
        self.prompt(self.shared / "prompts", "next.md", "shared")
        (self.shared / "agents" / "reviewer.md").unlink()
        self.codex.mkdir(parents=True)
        (self.codex / "alpha").symlink_to(self.shared / "skills" / "alpha")
        (self.claude / "personal").mkdir()
        (self.claude / "third-party").symlink_to(self.root)
        before = self.links()

        plan, digest = self.plan()
        self.assertEqual(before, self.links())
        alias = self.claude / "alpha"
        original = alias.lstat().st_ino
        self.run_assembler("apply", "--expect-plan", digest)
        self.assertEqual(original, alias.lstat().st_ino, "unchanged aliases must not be replaced")

        observed = self.observed_operations(before, self.links())
        self.assertEqual(observed, self.link_operations(plan))
        self.assertEqual(
            {"create": 5, "remove": 5, "replace": 1},
            {action: sum(1 for operation in observed if operation["action"] == action) for action in ("create", "remove", "replace")},
        )
        self.assertEqual(1, plan["unchanged"], "the Claude alias still points at the canonical alpha link")
        self.assertTrue((self.claude / "third-party").is_symlink())

    def test_expected_plan_mismatch_and_unsupported_plan_options_change_nothing(self) -> None:
        _, digest = self.plan()
        self.skill(self.shared / "skills", "beta", "shared")

        stale = self.run_assembler("apply", "--expect-plan", digest, check=False)
        self.assertNotEqual(0, stale.returncode)
        self.assertIn("no longer matches", stale.stderr)
        for arguments in (
            ("apply", "--expect-plan", "not-a-digest"),
            ("apply", "--plan", "--dry-run"),
            ("apply", "--plan", "--profile", "work"),
            ("apply", "--expect-plan", digest, "--profile", "work"),
        ):
            with self.subTest(arguments=arguments):
                self.assertNotEqual(0, self.run_assembler(*arguments, check=False).returncode)
        self.assertFalse((self.home / ".agents").exists())
        self.assertFalse((self.home / ".claude").exists())

    def test_make_plan_target_prints_only_the_plan_that_make_apply_accepts(self) -> None:
        planned = self.run_make("-s", "apply-plan")
        plan = json.loads(planned.stdout)
        digest = hashlib.sha256(planned.stdout.encode()).hexdigest()

        self.assertEqual("apply-plan/v1", plan["schemaVersion"])
        self.assertFalse((self.home / ".agents").exists())
        rejected = self.run_make("apply", f"EXPECT_PLAN_SHA256={'0' * 64}", check=False)
        self.assertNotEqual(0, rejected.returncode)
        self.assertFalse((self.home / ".agents").exists())
        self.run_make("apply", f"EXPECT_PLAN_SHA256={digest}")
        self.assert_link(self.canonical / "alpha", self.shared / "skills" / "alpha")

    def test_fresh_apply_uses_canonical_root_and_preserves_user_content(self) -> None:
        self.claude.mkdir(parents=True)
        (self.claude / "claude-only").mkdir()
        self.codex.mkdir(parents=True)
        (self.codex / ".system").mkdir()
        (self.codex / "alpha").symlink_to(self.shared / "skills" / "alpha")
        self.canonical.mkdir(parents=True)
        (self.canonical / "personal").mkdir()

        self.run_assembler("apply")

        self.assert_link(self.canonical / "alpha", self.shared / "skills" / "alpha")
        self.assert_link(self.claude / "alpha", self.canonical / "alpha")
        self.assert_link(self.agents / "reviewer.md", self.shared / "agents" / "reviewer.md")
        self.assert_link(self.prompts / "about.md", self.shared / "prompts" / "about.md")
        self.assert_link(self.pi_prompts / "about.md", self.prompts / "about.md")
        self.assert_link(self.claude_commands / "about.md", self.prompts / "about.md")
        self.assertTrue((self.canonical / "personal").is_dir())
        self.assertTrue((self.claude / "claude-only").is_dir())
        self.assertTrue((self.codex / ".system").is_dir())
        self.assertFalse((self.codex / "alpha").exists())
        self.assertFalse((self.codex / "alpha").is_symlink())

    def test_shared_prompts_install_via_managed_aliases_after_dry_run(self) -> None:
        names = ("ask-astra.md", "draft-message.md", "find-skill.md")
        sources = [REPOSITORY / "prompts" / name for name in names]
        for source in sources:
            shutil.copyfile(source, self.shared / "prompts" / source.name)
        preview = self.run_assembler("apply", "--dry-run")
        for source in sources:
            self.assertIn(source.name, preview.stdout)
        self.assertFalse(self.prompts.exists())
        self.assertFalse(self.pi_prompts.exists())
        self.assertFalse(self.claude_commands.exists())
        self.run_assembler("apply")
        for source in sources:
            with self.subTest(prompt=source.name):
                self.assert_link(self.prompts / source.name, self.shared / "prompts" / source.name)
                self.assert_link(self.pi_prompts / source.name, self.prompts / source.name)
                self.assert_link(self.claude_commands / source.name, self.prompts / source.name)
                for alias in (self.pi_prompts, self.claude_commands):
                    self.assertEqual((alias / source.name).read_text(), source.read_text())
        self.run_assembler("doctor")

    def test_retired_skills_migrate_to_yesterday_prompt_without_losing_overlays(self) -> None:
        prompt = REPOSITORY / "prompts" / "yesterday.md"
        self.assertTrue(prompt.is_file(), "missing yesterday prompt")
        shutil.copyfile(prompt, self.shared / "prompts" / "yesterday.md")
        for name in ("today", "rebase"):
            target = self.shared / "skills" / name
            target.mkdir()
            shutil.copyfile(REPOSITORY / "skills" / name / "SKILL.md", target / "SKILL.md")
        retired = ("rebase-main", "rebase-parent", "rebase-merged-parent", "yesterday")
        stale = []
        for destination in (self.canonical, self.claude, self.codex):
            destination.mkdir(parents=True)
            for name in retired:
                link = destination / name
                target = (self.canonical if destination == self.claude else self.shared / "skills") / name
                link.symlink_to(target)
                stale.append((link, str(target)))
        private = self.skill(self.private / "skills", "alpha", "private override")
        personal = self.canonical / "personal"
        personal.mkdir()
        sentinel = personal / "SKILL.md"
        sentinel.write_text("user-owned", encoding="utf-8")
        external = self.root / "external-skill"
        external.mkdir()
        (external / "SKILL.md").write_text("third-party", encoding="utf-8")
        bookmark_skill = self.canonical / "bookmark"
        bookmark_skill.symlink_to(external, target_is_directory=True)
        bookmark_alias = self.claude / "bookmark"
        bookmark_alias.symlink_to(bookmark_skill, target_is_directory=True)
        self.pi_prompts.mkdir(parents=True)
        bookmark = self.pi_prompts / "personal.md"
        bookmark.symlink_to(sentinel)
        before = sorted(self.home.rglob("*"))

        dry_run = self.run_assembler("apply", "--dry-run")

        self.assertEqual(before, sorted(self.home.rglob("*")))
        for link, target in stale:
            self.assert_link(link, Path(target))
            self.assertIn(f"DRY: rm '{link}'", dry_run.stderr)
        self.assertIn(str(self.pi_prompts / "yesterday.md"), dry_run.stdout)
        self.assertIn(str(self.claude_commands / "yesterday.md"), dry_run.stdout)

        self.run_assembler("apply")
        self.run_assembler("doctor")

        for link, _ in stale:
            self.assertFalse(link.exists() or link.is_symlink(), f"retired alias remains: {link}")
        self.assert_link(self.prompts / "yesterday.md", self.shared / "prompts" / "yesterday.md")
        self.assert_link(self.pi_prompts / "yesterday.md", self.prompts / "yesterday.md")
        self.assert_link(self.claude_commands / "yesterday.md", self.prompts / "yesterday.md")
        self.assertEqual(prompt.read_bytes(), (self.pi_prompts / "yesterday.md").read_bytes())
        self.assert_link(self.canonical / "alpha", private)
        self.assert_link(self.claude / "alpha", self.canonical / "alpha")
        self.assertEqual("user-owned", sentinel.read_text(encoding="utf-8"))
        self.assert_link(bookmark_skill, external)
        self.assert_link(bookmark_alias, bookmark_skill)
        self.assert_link(bookmark, sentinel)
        for name in ("today", "rebase"):
            self.assert_link(self.canonical / name, self.shared / "skills" / name)
        self.assertFalse((self.codex.parent / "prompts").exists())

    def test_yesterday_command_collision_preserves_existing_installation(self) -> None:
        self.run_assembler("apply")
        prompt = REPOSITORY / "prompts" / "yesterday.md"
        self.assertTrue(prompt.is_file(), "missing yesterday prompt")
        shutil.copyfile(prompt, self.shared / "prompts" / "yesterday.md")
        existing = self.claude_commands / "yesterday.md"
        existing.write_text("user-owned command", encoding="utf-8")

        result = self.run_assembler("apply", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("Collision", result.stderr)
        self.assertIn(str(existing), result.stderr)
        self.assertEqual("user-owned command", existing.read_text(encoding="utf-8"))
        self.assert_link(self.canonical / "alpha", self.shared / "skills" / "alpha")
        self.assertFalse((self.prompts / "yesterday.md").is_symlink())
        self.assertFalse((self.pi_prompts / "yesterday.md").is_symlink())

    def test_layer_overrides_are_shared_by_canonical_and_claude_paths(self) -> None:
        private = self.skill(self.private / "skills", "alpha", "private")
        machine = self.skill(
            self.private / "machines" / "test-machine" / "skills", "alpha", "machine"
        )
        client = self.skill(
            self.private / "clients" / "acme" / "skills", "alpha", "client"
        )

        self.run_assembler("apply", "--clients", "acme")

        self.assertNotEqual(private, machine)
        self.assert_link(self.canonical / "alpha", client)
        self.assert_link(self.claude / "alpha", self.canonical / "alpha")
        self.assertEqual(client / "SKILL.md", (self.claude / "alpha" / "SKILL.md").resolve())

    def test_collision_preflight_leaves_existing_installation_unchanged(self) -> None:
        self.run_assembler("apply")
        canonical_target = os.readlink(self.canonical / "alpha")
        (self.claude / "alpha").unlink()
        (self.claude / "alpha").mkdir()
        sentinel = self.claude / "alpha" / "sentinel"
        sentinel.write_text("keep", encoding="utf-8")

        result = self.run_assembler("apply", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("Collision", result.stderr)
        self.assertEqual(canonical_target, os.readlink(self.canonical / "alpha"))
        self.assertEqual("keep", sentinel.read_text(encoding="utf-8"))

    def test_symlinked_destination_root_is_rejected_without_traversal(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        sentinel = outside / "sentinel"
        sentinel.write_text("keep", encoding="utf-8")
        self.canonical.parent.mkdir(parents=True)
        self.canonical.symlink_to(outside, target_is_directory=True)

        result = self.run_assembler("apply", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("is a symlink", result.stderr)
        self.assertEqual("keep", sentinel.read_text(encoding="utf-8"))
        self.assertFalse(self.claude.exists())

    def test_clean_removes_dangling_managed_links_in_safe_order(self) -> None:
        self.run_assembler("apply")
        shutil.rmtree(self.shared / "skills" / "alpha")
        self.assertTrue((self.canonical / "alpha").is_symlink())
        self.assertTrue((self.claude / "alpha").is_symlink())

        self.run_assembler("clean")

        self.assertFalse((self.claude / "alpha").is_symlink())
        self.assertFalse((self.canonical / "alpha").is_symlink())
        self.assertFalse((self.agents / "reviewer.md").is_symlink())
        self.assertFalse((self.pi_prompts / "about.md").is_symlink())
        self.assertFalse((self.claude_commands / "about.md").is_symlink())
        self.assertFalse((self.prompts / "about.md").is_symlink())

    def test_legacy_direct_pi_prompt_links_migrate_to_canonical_aliases(self) -> None:
        self.pi_prompts.mkdir(parents=True)
        legacy = self.pi_prompts / "about.md"
        legacy.symlink_to(self.shared / "prompts" / "about.md")

        self.run_assembler("apply")
        self.run_assembler("doctor")

        self.assert_link(legacy, self.prompts / "about.md")
        self.assert_link(self.prompts / "about.md", self.shared / "prompts" / "about.md")

    def test_apply_is_idempotent_and_clean_preserves_unmanaged_entries(self) -> None:
        self.canonical.mkdir(parents=True)
        personal = self.canonical / "personal"
        personal.mkdir()
        self.pi_prompts.mkdir(parents=True)
        personal_prompt = self.pi_prompts / "personal.md"
        personal_prompt.write_text("keep", encoding="utf-8")

        self.run_assembler("apply")
        self.run_assembler("apply")
        self.run_assembler("doctor")
        self.run_assembler("clean")

        self.assertTrue(personal.is_dir())
        self.assertEqual([personal], list(self.canonical.iterdir()))
        self.assertEqual("keep", personal_prompt.read_text(encoding="utf-8"))

    def test_third_party_symlinks_are_preserved(self) -> None:
        self.canonical.mkdir(parents=True)
        personal = self.canonical / "personal"
        personal.mkdir()
        bookmark = self.canonical / "bookmark"
        bookmark.symlink_to(personal, target_is_directory=True)
        private_prompt = self.prompt(
            self.private / "personal-prompts", "private.md", "keep"
        )
        self.pi_prompts.mkdir(parents=True)
        prompt_link = self.pi_prompts / "private.md"
        prompt_link.symlink_to(private_prompt)

        self.run_assembler("apply")
        self.codex.mkdir(parents=True, exist_ok=True)
        codex_alias = self.codex / "personal-alpha"
        codex_alias.symlink_to(self.canonical / "alpha")
        directory_alias = self.claude / "personal"
        directory_alias.symlink_to(personal)
        bookmark_alias = self.claude / "bookmark"
        bookmark_alias.symlink_to(bookmark)
        self.run_assembler("clean")

        self.assert_link(directory_alias, personal)
        self.assert_link(bookmark_alias, bookmark)
        self.assertTrue(bookmark.is_symlink())
        self.assertEqual(str(personal), os.readlink(bookmark))
        self.assertTrue(codex_alias.is_symlink())
        self.assertEqual(str(self.canonical / "alpha"), os.readlink(codex_alias))
        self.assertTrue(prompt_link.is_symlink())
        self.assertEqual(str(private_prompt), os.readlink(prompt_link))

    def test_missing_canonical_target_does_not_prove_claude_alias_ownership(self) -> None:
        self.run_assembler("apply")
        canonical = self.canonical / "alpha"
        canonical.unlink()
        wanted_alias = self.claude / "alpha"
        unknown_alias = self.claude / "unknown"
        unknown_alias.symlink_to(self.canonical / "unknown")

        result = self.run_assembler("apply", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("Collision", result.stderr)
        self.assertIn(str(wanted_alias), result.stderr)
        self.assertFalse(canonical.exists() or canonical.is_symlink())
        for name in ("alpha", "unknown"):
            self.assert_link(self.claude / name, self.canonical / name)
        doctor = self.run_assembler("doctor", check=False)
        self.assertNotEqual(0, doctor.returncode)
        self.assertIn(f"Missing managed link: {wanted_alias}", doctor.stdout)

        self.run_assembler("clean")

        for name in ("alpha", "unknown"):
            self.assert_link(self.claude / name, self.canonical / name)
        self.assertFalse((self.prompts / "about.md").is_symlink())

    def test_all_links_stage_before_existing_installation_is_replaced(self) -> None:
        self.run_assembler("apply")
        existing_target = os.readlink(self.canonical / "alpha")
        self.skill(self.shared / "skills", "beta", "new")
        self.claude.chmod(0o500)
        self.addCleanup(self.claude.chmod, 0o700)

        result = self.run_assembler("apply", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertEqual(existing_target, os.readlink(self.canonical / "alpha"))
        self.assertFalse((self.canonical / "beta").exists())
        self.assertFalse((self.canonical / "beta").is_symlink())

    def test_nested_prompt_destination_is_rejected_before_changes(self) -> None:
        result = self.run_assembler(
            "apply",
            check=False,
            PI_PROMPTS_DIR=str(self.home / ".agents"),
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("PI_PROMPTS_DIR must not overlap", result.stderr)
        self.assertFalse(self.canonical.exists())
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.agents.exists())

    def test_physical_root_alias_cannot_overlap_agents_root(self) -> None:
        home_alias = self.root / "home-alias"
        home_alias.symlink_to(self.home, target_is_directory=True)

        result = self.run_assembler(
            "apply",
            check=False,
            AGENTS_DIR=str(home_alias / ".agents" / "skills"),
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("AGENTS_DIR must differ", result.stderr)

    def test_destination_cannot_overlap_source_repository(self) -> None:
        destination = self.shared / "skills" / "installed"

        result = self.run_assembler(
            "apply", check=False, SKILLS_DIR=str(destination)
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("overlaps a source repository", result.stderr)
        self.assertFalse(destination.exists())

    def test_codex_make_target_uses_shared_root_without_agents(self) -> None:
        self.run_make("apply-codex")

        self.assert_link(self.canonical / "alpha", self.shared / "skills" / "alpha")
        self.assert_link(self.claude / "alpha", self.canonical / "alpha")
        self.assertFalse(self.agents.exists())
        self.assertFalse(self.prompts.exists())
        self.assertFalse(self.pi_prompts.exists())
        self.assertFalse(self.claude_commands.exists())

    def test_clean_dry_run_is_read_only_and_clean_migrates_legacy_link(self) -> None:
        self.run_assembler("apply")
        self.codex.mkdir(parents=True, exist_ok=True)
        legacy = self.codex / "alpha"
        legacy.symlink_to(self.shared / "skills" / "alpha")

        self.run_assembler("clean", "--dry-run")
        self.assertTrue((self.canonical / "alpha").is_symlink())
        self.assertTrue((self.claude / "alpha").is_symlink())
        self.assertTrue(legacy.is_symlink())

        self.run_assembler("clean")
        self.assertFalse((self.canonical / "alpha").is_symlink())
        self.assertFalse((self.claude / "alpha").is_symlink())
        self.assertFalse(legacy.is_symlink())

    def test_dry_run_reports_migration_without_writing(self) -> None:
        result = self.run_assembler("apply", "--dry-run")

        self.assertIn("DRY: mkdir -p", result.stdout)
        self.assertIn(str(self.canonical), result.stdout)
        self.assertIn(str(self.pi_prompts), result.stdout)
        self.assertIn(str(self.claude_commands), result.stdout)
        self.assertFalse((self.home / ".agents").exists())
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".pi").exists())

    def test_prompt_collision_preflight_leaves_installation_unchanged(self) -> None:
        self.pi_prompts.mkdir(parents=True)
        existing = self.pi_prompts / "about.md"
        existing.write_text("keep", encoding="utf-8")

        result = self.run_assembler("apply", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("Collision", result.stderr)
        self.assertEqual("keep", existing.read_text(encoding="utf-8"))
        self.assertFalse(self.canonical.exists())

    def test_configured_prompt_directory_blocks_apply_without_changes(self) -> None:
        settings = self.home / ".pi" / "agent" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            '{"prompts":["' + str(self.shared / "prompts") + '"]}\n',
            encoding="utf-8",
        )

        result = self.run_assembler("apply", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("already load", result.stderr)
        self.assertFalse(self.canonical.exists())
        self.assertFalse(self.pi_prompts.exists())

    def test_doctor_reports_legacy_codex_links_and_pi_duplicate_settings(self) -> None:
        self.codex.mkdir(parents=True)
        (self.codex / "alpha").symlink_to(self.shared / "skills" / "alpha")
        settings = self.home / ".pi" / "agent" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            '{"skills":["'
            + str(self.claude)
            + '/"],"prompts":["'
            + str(self.shared / "prompts")
            + '"]}\n',
            encoding="utf-8",
        )

        result = self.run_assembler("doctor", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("legacy managed Codex link", result.stdout)
        self.assertIn("Pi settings still load", result.stdout)
        self.assertIn("Pi settings also load managed prompts", result.stdout)
        self.assertIn("Doctor: FAIL", result.stdout)

    def test_doctor_rejects_incorrect_claude_alias_target(self) -> None:
        self.run_assembler("apply")
        (self.claude / "alpha").unlink()
        (self.claude / "alpha").symlink_to(self.shared / "skills" / "alpha")

        result = self.run_assembler("doctor", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("Incorrect link target", result.stdout)

    def test_doctor_rejects_incorrect_prompt_alias_target(self) -> None:
        self.run_assembler("apply")
        (self.claude_commands / "about.md").unlink()
        (self.claude_commands / "about.md").symlink_to(self.shared / "prompts" / "about.md")

        result = self.run_assembler("doctor", check=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("Incorrect link target", result.stdout)


if __name__ == "__main__":
    unittest.main()
