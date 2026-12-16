"""Offline instruction contracts, not runtime approval enforcement or live sync tests."""

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[1]


class WorkspaceSyncContractTests(unittest.TestCase):
    def text(self):
        path = SKILL / "SKILL.md"
        self.assertTrue(path.is_file(), "missing workspace-sync skill")
        return path.read_text()

    def section(self, heading, next_heading):
        text = self.text()
        self.assertIn(heading, text)
        self.assertIn(next_heading, text)
        return text.split(heading, 1)[1].split(next_heading, 1)[0]

    def assert_phrases(self, content, *phrases):
        flat = " ".join(content.split())
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertTrue(phrase in flat, f"missing: {phrase}")

    def test_explicit_entry_and_no_automatic_mutation_grants(self):
        text = self.text()
        front = text.split("---", 2)[1]
        self.assertIn("name: workspace-sync", front)
        self.assertIn("disable-model-invocation: true", front)
        self.assertIn("model-tier: standard", front)
        self.assertIn("effort: high", front)
        grants = re.search(r'^allowed-tools: "(.*)"$', front, re.M).group(1).split(",")
        self.assertIn("AskUserQuestion", grants)
        self.assertIn("Skill(beads)", grants)
        for grant in grants:
            self.assertNotRegex(grant, r"^(Write|Edit|Bash\((make|git|bd|project-workspace))")
        self.assert_phrases(
            text, "explicit invocation only", "default: preview",
            "preview | git | beads | both | refresh", "Loading this file", "never activates",
            "no synchronization now", "Reject `all` before running anything",
            "`both` for sync only", "`refresh` for sync followed by apply",
        )

    def test_root_validation_and_recipe_inspection_precede_execution(self):
        text = self.text()
        self.assert_phrases(
            text, "current working directory", "physical parent", "not a workspace root",
            "workspace.json", "installed `project-workspace`", "Makefile", "workspace.mk",
            "Before running even a preview", "`make -n` is not a sandbox",
            "project-workspace doctor --workspace .", "no installation or repair",
            "stricter member", "guard", "actual push destination", "alternate worktrees",
            "infrastructure",
        )
        self.assertLess(text.index("## 1. Establish"), text.index("## 2. Preview"))

    def test_previews_disclose_different_effects(self):
        body = self.section("## 2. Preview", "## 3. Confirm Git")
        self.assert_phrases(
            body, "make sync-check", "fetches", "remote-tracking refs", "not offline",
            "fresh confirmation", "make beads-sync-check", "does not contact remotes",
            "does not prove remote freshness", "root and registered checkout paths",
            "unique stores", "workspace-owned",
            "No synchronization in preview mode",
        )

    def test_git_approval_is_separate_exact_and_noninteractive(self):
        body = self.section("## 3. Confirm Git", "## 4. Confirm Beads")
        self.assert_phrases(
            body, "explicit grouped Git exception", "per-action policy", "AskUserQuestion",
            "Run make sync", "Skip Git", "Stop", "next tool call", "make sync",
            "fetches again", "not an atomic", "non-interactively", "diverged branches",
            "never add `--yes`", "no Beads approval",
        )
        self.assertLess(body.index("AskUserQuestion"), body.index("```bash\nmake sync\n```"))

    def test_diverged_checkouts_get_a_separately_approved_local_rebase(self):
        text = self.text()
        front = text.split("---", 2)[1]
        self.assertIn("Bash(python3 ~/.agents/skills/rebase/scripts/upstream.py:*)", front)
        self.assertIn("Skill(rebase)", front)
        self.assertTrue((ROOT / "skills/rebase/references/upstream.md").is_file())
        body = self.section("### Diverged checkouts: optional local rebase", "### Grouped Git sync")
        self.assert_phrases(
            body, "../rebase/references/upstream.md", "do not restate or weaken them",
            "Never use `--yes`", "Before `make sync-check`", "helper's `inspect`",
            "is then the observed fetch", "forbids rebase or history rewriting", "name the rule",
            "classifies the checkout as `replay`", "never take a late inspection",
            "never take a lease or change mode", "helper's `check`", "AskUserQuestion",
            "Rebase locally", "Leave skipped", "Stop", "One question per checkout",
            "no blanket rebase approval", "confirms the listed range is unshared",
            "not sync approval", "next tool call", "helper's `verify`",
            "repository-native tests", "unavailable tests count as failed",
            "no automatic abort, continue, skip or reset", "Otherwise stop before `make sync`",
            "rebased locally and unpublished", "contacts no remote",
        )
        self.assertLess(body.index("helper's `check`"), body.index("Rebase locally"))
        self.assertLess(body.index("Rebase locally"), body.index("helper's `verify`"))
        git = self.section("## 3. Confirm Git", "## 4. Confirm Beads")
        self.assertLess(git.index("### Diverged checkouts"), git.index("### Grouped Git sync"))
        self.assertLess(git.index("```bash\nmake sync-status\n```"), git.index("```bash\nmake sync\n```"))
        self.assert_phrases(text, "`preview` never offers that")

    def test_beads_approval_reuses_owner_without_authorizing_git(self):
        body = self.section("## 4. Confirm Beads", "## 5. Apply")
        self.assert_phrases(
            body, "../beads/SKILL.md#remote-and-destructive-safety", "AskUserQuestion",
            "Run make beads-sync", "Skip Beads", "Stop", "next tool call",
            "make beads-sync", "pull then non-force push", "origin", "unique store",
            "no Git approval", "changed preview",
        )
        self.assertLess(body.index("AskUserQuestion"), body.index("```bash\nmake beads-sync\n```"))

    def test_deny_and_changed_state_never_dispatch(self):
        self.assert_phrases(
            self.text(), "Denied, skipped, abandoned or ambiguous approval means no dispatch",
            "not permission for the other action", "changed preview invalidates approval",
            "no blanket approval for both", "recheck", "before asking",
            "No automatic retries or raw-command fallback",
        )

    def test_session_support_is_checked_before_the_first_confirmation(self):
        body = self.section("## 1. Establish", "## 2. Preview")
        self.assert_phrases(
            body, "Before the first confirmation", "every selected stage",
            "native `make beads-sync` confirmation", "writable lazy or implement session",
            "Never acquire a lease",
        )

    def test_pi_native_dialog_replaces_the_chat_beads_question(self):
        body = self.section("## 4. Confirm Beads", "## 5. Apply")
        self.assert_phrases(
            body, "In Pi, the guard's native dialog", "is that confirmation",
            "without a separate chat question", "Skip Beads or Stop",
            "an older guard blocks the exact call",
        )

    def test_refresh_checks_apply_support_before_any_network_contact(self):
        body = self.section("## 1. Establish", "## 2. Preview")
        self.assert_phrases(
            body, "`refresh` only", "before any network contact", "make apply-all-check",
            "make apply-all", "explicit attended-apply policy", "do not fall back to `both`",
        )

    def test_pi_refresh_checks_effective_apply_folders_before_network(self):
        body = self.section("## 1. Establish", "## 2. Preview")
        self.assert_phrases(
            body, "Before asking for any network approval", "`make apply-all-check`", "make apply-all-plan",
            "an older guard must stop before sync", 'workspacePlan: "preview"', "every actual destination folder",
            "canonical paths", "including ignored or untracked directories", "ambiguous Git administration",
            "Never drop or relocate a destination", "does not reserve anything", "Discard its fingerprint",
        )

    def test_apply_is_separately_previewed_and_confirmed_after_sync(self):
        body = self.section("## 5. Apply", "## 6. Outcomes")
        self.assert_phrases(
            body, "`refresh` only", "at least one sync must complete", "explicit stage skip",
            "Stop before apply on any failed, partial or unknown sync outcome",
            "re-inspect", "Verify the actual host", "Excluded", "variables",
            'workspacePlan: "preview"', "post-sync fingerprint", "native dialog", "gitChanges",
            "changed member set, recipe or variable", "fresh confirmation", "clean workspace root",
            "All destination leases and a fresh recheck", "no shell fallback, `run_admin`",
            "applied, failed and not-run", "no retry, rollback, reload or restart",
        )
        self.assertLess(body.index("```bash\nmake apply-all-check\n```"), body.index('workspacePlan: "preview"'))
        self.assertLess(body.index('workspacePlan: "preview"'), body.index("post-sync fingerprint"))

    def test_partial_outcomes_do_not_claim_atomicity_or_success(self):
        body = self.section("## 6. Outcomes", "## Maintainer evidence")
        self.assert_phrases(
            body, "continue other targets after a failure", "non-zero", "skipped",
            "not synchronized", "possible merge/rebase state", "abort succeeded",
            "stop before the other sync path", "Do not resume", "No automatic retries",
            "production", "remote configuration", "migration", "backup publication",
        )

    def test_code_blocks_never_hide_mutations_or_raw_fallback(self):
        blocks = re.findall(r"```bash\n(.*?)```", self.text(), re.S)
        commands = [line for block in blocks for line in block.splitlines() if line.strip()]
        self.assertEqual(commands, [
            "project-workspace doctor --workspace .",
            "make sync-check",
            "make beads-sync-check",
            "make sync-status",
            "make sync",
            "make beads-sync",
            "make apply-all-check",
            "make apply-all",
        ])
        for command in commands:
            self.assertNotRegex(command, r"&&|;|\||--yes|--force|git (push|pull|rebase)|bd dolt")

    def test_test_guide_covers_manual_decision_scenarios(self):
        guide = (SKILL / "tests/README.md").read_text()
        self.assertIn("authored expectations, not observed model behavior", guide)
        cases = set(re.findall(r"^\| `([^`]+)` \|", guide, re.M))
        self.assertEqual(cases, {
            "preview-only", "deny-fetch", "deny-git", "deny-beads", "abandoned",
            "changed-preview", "unsafe-recipe", "wrong-root", "strict-member",
            "unclear-push", "diverged", "diverged-rebase", "rebase-declined", "rebase-forbidden",
            "rebase-conflict", "rebase-unverified", "partial-git", "partial-beads", "separate-approvals",
            "old-all", "unsupported-refresh", "refresh-success", "skip-both-syncs",
            "deny-apply", "changed-apply", "partial-apply", "pi-native-beads", "blocked-stage",
            "git-owned-apply-destination", "late-git-overlap",
        })

    def test_catalog_and_full_gate_include_skill(self):
        catalog = (ROOT / "skills/README.md").read_text()
        self.assertEqual(len(re.findall(r"^\| workspace-sync \|", catalog, re.M)), 1)
        makefile = (ROOT / "Makefile").read_text()
        self.assertIn("test-workspace-sync", makefile.split("TEST_TARGETS :=", 1)[1].split("test:", 1)[0])
        self.assertIn("-s skills/workspace-sync/tests", makefile)
        self.assert_phrases(self.text(), "not runtime enforcement", "not live remote evidence")


if __name__ == "__main__":
    unittest.main()
