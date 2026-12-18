#!/usr/bin/env python3
"""Fixture tests for scripts/validate-skills.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

VALID_SKILL = """---
name: alpha
description: A valid fixture skill.
allowed-tools: "Read,Bash(~/.agents/skills/alpha/scripts/check.sh:*)"
model-tier: standard
model: sonnet
effort: medium
version: "1.0.0"
author: tester
---

# Alpha

See [reference](REFERENCE.md).
"""

VALID_README = """# Shared Skills

## Fixtures

| Skill | Description |
|-------|-------------|
| alpha | A valid fixture skill |

## Model routing

See the repository model-routing policy.
"""


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR_PATH = REPOSITORY_ROOT / "scripts" / "validate-skills.py"


def load_validator():
    spec = importlib.util.spec_from_file_location("validate_skills", VALIDATOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load {VALIDATOR_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


VALIDATOR = load_validator()


class SharedCatalogContentTest(unittest.TestCase):
    def test_shared_skills_do_not_name_private_project(self) -> None:
        private_project = b"letter" + b"box"
        matches = [
            str(path.relative_to(REPOSITORY_ROOT))
            for path in (REPOSITORY_ROOT / "skills").rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and private_project in path.read_bytes().lower()
        ]
        self.assertEqual([], matches)


class ValidateSkillsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        skill = self.root / "skills" / "alpha"
        (skill / "scripts").mkdir(parents=True)
        (skill / "SKILL.md").write_text(VALID_SKILL, encoding="utf-8")
        (skill / "REFERENCE.md").write_text("# Reference\n", encoding="utf-8")
        (skill / "scripts" / "check.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        (self.root / "skills" / "README.md").write_text(VALID_README, encoding="utf-8")

    def errors(self) -> list[str]:
        return VALIDATOR.validate(self.root)

    def add_skill(self, name: str) -> None:
        skill = self.root / "skills" / name
        skill.mkdir()
        (skill / "SKILL.md").write_text(
            VALID_SKILL.replace("name: alpha", f"name: {name}")
            .replace("skills/alpha/", f"skills/{name}/")
            .replace("See [reference](REFERENCE.md).\n", ""),
            encoding="utf-8",
        )
        (skill / "scripts").mkdir()
        (skill / "scripts" / "check.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")

    def write_catalog(self, body: str) -> None:
        (self.root / "skills" / "README.md").write_text(
            "# Shared Skills\n\n" + body + "\n## Model routing\n\nSee the policy.\n",
            encoding="utf-8",
        )

    @staticmethod
    def topic(title: str, *rows: str) -> str:
        return (
            f"## {title}\n\n| Skill | Description |\n|-------|-------------|\n"
            + "".join(f"| {row} |\n" for row in rows)
            + "\n"
        )

    def test_cross_listed_skill_with_identical_description_passes(self) -> None:
        self.add_skill("beta")
        self.write_catalog(
            self.topic("First", "alpha | A valid fixture skill", "beta | Second")
            + self.topic("Second", "alpha | A valid fixture skill")
        )
        self.assertEqual([], self.errors())

    def test_cross_listed_skill_with_different_description_fails(self) -> None:
        self.write_catalog(
            self.topic("First", "alpha | A valid fixture skill")
            + self.topic("Second", "alpha | A drifted description")
        )
        self.assert_error_contains("skill 'alpha' has differing descriptions across topics")

    def test_duplicate_row_within_topic_fails(self) -> None:
        self.write_catalog(
            self.topic("First", "alpha | A valid fixture skill", "alpha | A valid fixture skill")
        )
        self.assert_error_contains("duplicate description rows for skill 'alpha' in topic 'First'")

    def test_topic_table_must_be_alphabetical(self) -> None:
        self.add_skill("beta")
        self.write_catalog(self.topic("First", "beta | Second", "alpha | A valid fixture skill"))
        self.assert_error_contains("topic 'First' table is not alphabetical by skill name")

    def test_topics_need_not_be_globally_alphabetical(self) -> None:
        self.add_skill("beta")
        self.write_catalog(
            self.topic("First", "beta | Second") + self.topic("Second", "alpha | A valid fixture skill")
        )
        self.assertEqual([], self.errors())

    def test_catalog_table_requires_topic_heading(self) -> None:
        self.write_catalog(
            "| Skill | Description |\n|-------|-------------|\n| alpha | A valid fixture skill |\n"
        )
        self.assert_error_contains("description table has no '## ' topic heading")

    def assert_error_contains(self, expected: str) -> None:
        errors = self.errors()
        self.assertTrue(
            any(expected in error for error in errors),
            f"expected {expected!r} in errors:\n" + "\n".join(errors),
        )

    def test_overlong_description_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        long_description = "x" * (VALIDATOR.MAX_DESCRIPTION_LENGTH + 1)
        path.write_text(
            VALID_SKILL.replace(
                "description: A valid fixture skill.",
                f"description: {long_description}",
            ),
            encoding="utf-8",
        )
        self.assert_error_contains(
            f"description is {len(long_description)} chars; maximum is "
            f"{VALIDATOR.MAX_DESCRIPTION_LENGTH}"
        )

    def test_max_length_description_passes(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace(
                "description: A valid fixture skill.",
                f"description: {'x' * VALIDATOR.MAX_DESCRIPTION_LENGTH}",
            ),
            encoding="utf-8",
        )
        self.assertEqual([], self.errors())

    def test_valid_catalog_passes(self) -> None:
        self.assertEqual([], self.errors())

    def test_plain_scalar_mapping_delimiter_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        for value in (
            "Review handoffs for confirmed archiving: superseded",
            "Review handoffs:\tsuperseded",
            "Review handoffs:",
            'Review "handoffs: superseded"',
        ):
            with self.subTest(value=value):
                path.write_text(
                    VALID_SKILL.replace("A valid fixture skill.", value),
                    encoding="utf-8",
                )
                self.assert_error_contains(
                    f"{path}:3: unquoted frontmatter field 'description' contains "
                    "a YAML mapping delimiter; quote the value or use a block scalar"
                )

    def test_mapping_delimiter_check_is_not_description_only(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("author: tester", "author: Example: team"),
            encoding="utf-8",
        )
        self.assert_error_contains("unquoted frontmatter field 'author'")

    def test_valid_colon_values_pass(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        for value in (
            '"Review handoffs: superseded"',
            "'Review handoffs: superseded'",
            "https://example.com at 12:30 via tool:*",
            "A valid fixture skill. # note: comment",
            *(f"{style}\n  Review handoffs: superseded" for style in (
                ">", "|", ">-", "|-", ">+", "|+",
            )),
        ):
            with self.subTest(value=value):
                path.write_text(
                    VALID_SKILL.replace("A valid fixture skill.", value),
                    encoding="utf-8",
                )
                self.assertEqual([], self.errors())

    def test_flow_collection_mapping_delimiters_pass(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        for value in ("{scope: local}", "{scopes: [local, {name: shared}]}"):
            with self.subTest(value=value):
                path.write_text(
                    VALID_SKILL.replace("author: tester", f"author: tester\nmetadata: {value}"),
                    encoding="utf-8",
                )
                self.assertEqual([], self.errors())

    def test_cli_returns_nonzero_for_invalid_catalog(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(VALID_SKILL.replace("author: tester\n", ""), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(VALIDATOR_PATH), "--root", str(self.root)],
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertNotEqual(0, result.returncode)
        self.assertIn("missing required frontmatter field 'author'", result.stderr)

    def test_file_sync_artifacts_fail(self) -> None:
        skill = self.root / "skills" / "alpha"
        (skill / "original1.SKILL.md").write_text(VALID_SKILL, encoding="utf-8")
        (skill / "scripts" / "check (rivelino's conflicted copy 2026-08-27).sh").write_text("", encoding="utf-8")
        self.assert_error_contains("original1.SKILL.md: file-sync artifact")
        self.assert_error_contains("conflicted copy 2026-08-27).sh: file-sync artifact")

    def test_missing_required_metadata_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(VALID_SKILL.replace("author: tester\n", ""), encoding="utf-8")
        self.assert_error_contains("missing required frontmatter field 'author'")

    def test_frontmatter_name_must_match_directory(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(VALID_SKILL.replace("name: alpha", "name: beta"), encoding="utf-8")
        self.assert_error_contains("does not match directory 'alpha'")

    def test_model_tier_and_effort_are_required(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        for field in ("model-tier", "effort"):
            with self.subTest(field=field):
                path.write_text(
                    "\n".join(
                        line
                        for line in VALID_SKILL.splitlines()
                        if not line.startswith(f"{field}:")
                    )
                    + "\n",
                    encoding="utf-8",
                )
                self.assert_error_contains(
                    f"missing required frontmatter field '{field}'"
                )

    def test_missing_catalog_row_fails(self) -> None:
        readme = self.root / "skills" / "README.md"
        readme.write_text(VALID_README.replace(
            "| alpha | A valid fixture skill |\n", ""
        ), encoding="utf-8")
        self.assert_error_contains("skill 'alpha' has no description row; list it under at least one topic")

    def test_old_model_tier_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        old_tier = "standard" + "-workflow"
        path.write_text(
            VALID_SKILL.replace("model-tier: standard", f"model-tier: {old_tier}"),
            encoding="utf-8",
        )
        self.assert_error_contains(f"model-tier '{old_tier}' is invalid")

    def test_invalid_effort_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("effort: medium", "effort: extreme"), encoding="utf-8"
        )
        self.assert_error_contains("effort 'extreme' is invalid")

    def test_supported_claude_model_aliases_pass(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        for model in ("haiku", "sonnet", "opus", "fable"):
            with self.subTest(model=model):
                path.write_text(
                    VALID_SKILL.replace("model: sonnet", f"model: {model}"),
                    encoding="utf-8",
                )
                self.assertEqual([], self.errors())

    def test_invalid_claude_model_alias_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        for model in ("claude-sonnet-5", "claude-fable-5-1", "unknown"):
            with self.subTest(model=model):
                path.write_text(
                    VALID_SKILL.replace("model: sonnet", f"model: {model}"),
                    encoding="utf-8",
                )
                self.assert_error_contains(f"model alias '{model}' is invalid")

    def test_claude_model_alias_is_optional(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(VALID_SKILL.replace("model: sonnet\n", ""), encoding="utf-8")
        self.assertEqual([], self.errors())

    def test_broken_relative_markdown_reference_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "MISSING.md"), encoding="utf-8"
        )
        self.assert_error_contains("broken relative link: MISSING.md")

    def test_balanced_parentheses_in_link_destination_pass(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        (path.parent / "REFERENCE_(v2).md").write_text("# Reference\n", encoding="utf-8")
        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "REFERENCE_(v2).md"), encoding="utf-8"
        )
        self.assertEqual([], self.errors())

    def test_angle_bracket_link_with_spaces_passes(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        (path.parent / "REFERENCE FILE.md").write_text("# Reference\n", encoding="utf-8")
        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "<REFERENCE FILE.md>"),
            encoding="utf-8",
        )
        self.assertEqual([], self.errors())

    def test_broken_reference_style_markdown_link_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace(
                "See [reference](REFERENCE.md).",
                "See [missing][ref].\n\n[ref]: MISSING.md",
            ),
            encoding="utf-8",
        )
        self.assert_error_contains("broken relative link: MISSING.md")

    def test_installed_skill_link_escaping_skills_directory_fails(self) -> None:
        (self.root / "MODEL_ROUTING.md").write_text("# Routing\n", encoding="utf-8")
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "../../MODEL_ROUTING.md"),
            encoding="utf-8",
        )
        self.assert_error_contains(
            "relative link escapes installed skills directory: ../../MODEL_ROUTING.md"
        )

    def test_nested_skill_reference_escaping_skills_directory_fails(self) -> None:
        (self.root / "MODEL_ROUTING.md").write_text("# Routing\n", encoding="utf-8")
        refs = self.root / "skills" / "alpha" / "references"
        refs.mkdir()
        (refs / "doc.md").write_text(
            "See [routing](../../../MODEL_ROUTING.md).\n", encoding="utf-8"
        )
        self.assert_error_contains(
            "relative link escapes installed skills directory: ../../../MODEL_ROUTING.md"
        )

    def test_installed_skill_link_to_uninstalled_catalog_fails(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "../README.md"),
            encoding="utf-8",
        )
        self.assert_error_contains(
            "relative link escapes installed skills directory: ../README.md"
        )

    def test_installed_skill_link_climbing_above_skills_and_reentering_fails(self) -> None:
        self.add_skill("beta")
        self.write_catalog(
            self.topic("Fixtures", "alpha | A valid fixture skill", "beta | Second")
        )
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "../../skills/beta/SKILL.md"),
            encoding="utf-8",
        )
        self.assert_error_contains(
            "relative link escapes installed skills directory: ../../skills/beta/SKILL.md"
        )

    def test_installed_skill_link_to_sibling_skill_passes_and_missing_sibling_is_broken(self) -> None:
        self.add_skill("beta")
        self.write_catalog(
            self.topic("Fixtures", "alpha | A valid fixture skill", "beta | Second")
        )
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "../beta/SKILL.md"),
            encoding="utf-8",
        )
        self.assertEqual([], self.errors())

        path.write_text(
            VALID_SKILL.replace("REFERENCE.md", "../missing/SKILL.md"),
            encoding="utf-8",
        )
        self.assert_error_contains("broken relative link: ../missing/SKILL.md")

    def test_repo_only_skills_catalog_can_link_to_repo_root(self) -> None:
        (self.root / "MODEL_ROUTING.md").write_text("# Routing\n", encoding="utf-8")
        readme = self.root / "skills" / "README.md"
        readme.write_text(
            VALID_README.replace(
                "See the repository model-routing policy.",
                "See [`MODEL_ROUTING.md`](../MODEL_ROUTING.md).",
            ),
            encoding="utf-8",
        )
        self.assertEqual([], self.errors())

    def write_jira_read(self, body: str, contract: bool = True) -> None:
        if contract:
            self.add_skill("pr-status")
            (self.root / "skills" / "pr-status" / "references").mkdir()
            (self.root / "skills" / "pr-status" / "references" / "read-backends.md").write_text(
                "`mcp__jira__jira_get` on `/rest/api/3/issue/{key}/comment`\n", encoding="utf-8"
            )
            self.write_catalog(
                self.topic("Fixtures", "alpha | A valid fixture skill", "pr-status | Second")
            )
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(VALID_SKILL + body, encoding="utf-8")

    def test_jira_read_tool_without_shared_contract_fails(self) -> None:
        self.write_jira_read("\n```text\nmcp__jira__jira_get\n  path: /rest/api/3/myself\n```\n")
        self.assert_error_contains(
            "names mcp__jira__jira_get without linking the Jira read contract "
            "skills/pr-status/references/read-backends.md"
        )

    def test_jira_read_tool_without_any_path_still_needs_contract(self) -> None:
        self.write_jira_read("\nCall `mcp__jira__jira_get` with the helper's request.\n")
        self.assert_error_contains("names mcp__jira__jira_get without linking")

    def test_jira_read_tool_with_linked_contract_passes(self) -> None:
        self.write_jira_read(
            "\nRead through the [contract](../pr-status/references/read-backends.md):\n\n"
            "```text\nmcp__jira__jira_get\n  path: /rest/api/3/myself\n```\n"
        )
        self.assertEqual([], self.errors())

    def test_contract_link_inside_code_fence_does_not_count(self) -> None:
        self.write_jira_read(
            "\n```text\n[contract](../pr-status/references/read-backends.md)\n"
            "mcp__jira__jira_get path: /rest/api/3/myself\n```\n"
        )
        self.assert_error_contains("names mcp__jira__jira_get without linking")

    def test_confluence_only_reads_and_frontmatter_grants_need_no_jira_contract(self) -> None:
        self.write_jira_read(
            "\n`mcp__jira__jira_get` reads `/wiki/rest/api/content/<pageId>`.\n", contract=False
        )
        self.assertEqual([], self.errors())
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace('"Read,', '"Read,mcp__jira__jira_get,'), encoding="utf-8"
        )
        self.assertEqual([], self.errors())

    def test_missing_allowed_tools_script_fails(self) -> None:
        (self.root / "skills" / "alpha" / "scripts" / "check.sh").unlink()
        self.assert_error_contains(
            "allowed-tools references missing local file skills/alpha/scripts/check.sh"
        )

    def test_allowed_tools_glob_must_match_a_file(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("scripts/check.sh", "scripts/missing*.sh"),
            encoding="utf-8",
        )
        self.assert_error_contains(
            "allowed-tools references missing local file skills/alpha/scripts/missing*.sh"
        )

    def test_allowed_tools_glob_can_match_existing_files(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("scripts/check.sh", "scripts/*.sh"), encoding="utf-8"
        )
        self.assertEqual([], self.errors())

    def test_allowed_tools_rejects_directories(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("scripts/check.sh", "scripts"), encoding="utf-8"
        )
        self.assert_error_contains(
            "allowed-tools references missing local file skills/alpha/scripts"
        )

    def test_allowed_tools_cannot_escape_skill_directory(self) -> None:
        (self.root / "outside.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("scripts/check.sh", "../../outside.sh"),
            encoding="utf-8",
        )
        self.assert_error_contains("allowed-tools path escapes skill directory")

    def test_allowed_tools_rejects_symlinked_external_skill_directory(self) -> None:
        external = self.root / "external"
        (external / "scripts").mkdir(parents=True)
        (external / "scripts" / "check.sh").write_text(
            "#!/usr/bin/env bash\n", encoding="utf-8"
        )
        (self.root / "skills" / "linked").symlink_to(external, target_is_directory=True)
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("skills/alpha", "skills/linked"), encoding="utf-8"
        )
        self.assert_error_contains(
            "allowed-tools skill directory resolves outside repository skills/linked"
        )

    def test_headingless_table_after_blank_is_not_catalog_data(self) -> None:
        readme = self.root / "skills" / "README.md"
        unrelated = """
| Setting | Value |
|---------|-------|
| example | enabled |

"""
        readme.write_text(
            VALID_README.replace("## Model routing", unrelated + "## Model routing"),
            encoding="utf-8",
        )
        self.assertEqual([], self.errors())

    def test_lookalike_routing_header_is_not_catalog_data(self) -> None:
        readme = self.root / "skills" / "README.md"
        unrelated = """
| Skill | Tier | Cost policy | Metered policy | Extra | Notes |
|-------|------|-------------|----------------|-------|-------|
| bogus | cheap | none | none | value | note |

"""
        readme.write_text(
            VALID_README.replace("## Model routing", unrelated + "## Model routing"),
            encoding="utf-8",
        )
        self.assertEqual([], self.errors())

    def test_unrelated_markdown_table_is_not_catalog_data(self) -> None:
        readme = self.root / "skills" / "README.md"
        unrelated = """
## Settings

| Setting | Value |
|---------|-------|
| example | enabled |

"""
        readme.write_text(
            VALID_README.replace("## Model routing", unrelated + "## Model routing"),
            encoding="utf-8",
        )
        self.assertEqual([], self.errors())

    def test_archived_skill_cannot_remain_active(self) -> None:
        path = self.root / "skills" / "alpha" / "SKILL.md"
        path.write_text(
            VALID_SKILL.replace("author: tester", "author: tester\nstatus: archived"),
            encoding="utf-8",
        )
        self.assert_error_contains("archived/deprecated skill is present")


if __name__ == "__main__":
    unittest.main()
