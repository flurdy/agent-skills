#!/usr/bin/env python3
"""Validate shared skill metadata, catalog parity, and local references."""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

REQUIRED_FIELDS = (
    "name",
    "description",
    "model-tier",
    "effort",
    "version",
    "author",
)
ALLOWED_MODEL_TIERS = ("economy", "standard", "premium")
ALLOWED_EFFORTS = ("low", "medium", "high", "xhigh")
ALLOWED_CLAUDE_MODELS = ("haiku", "sonnet", "opus", "fable")
# Descriptions load into every session's skill listing across all clients;
# keep the per-session token cost bounded.
MAX_DESCRIPTION_LENGTH = 250
ARCHIVED_STATUSES = {"archived", "deprecated", "disabled"}
PLACEHOLDER_LINK_PARTS = ("{", "}", "…", "<", ">", "${")
LOCAL_SKILL_PATH = re.compile(
    r"(?:~/(?:\.agents/skills|\.claude/skills|\.codex/skills|\.pi/agent/skills)|\*)/"
    r"(?P<skill>[a-z0-9][a-z0-9-]*)/(?P<path>[^,:)\s]+)"
)
MARKDOWN_LINK_START = re.compile(r"!?\[[^\]]*\]\(")
REFERENCE_LINK = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]+>|\S+)")
TOP_LEVEL_FIELD = re.compile(r"^([A-Za-z0-9_-]+):(?:\s*(.*))?$")
# File-sync leftovers (Dropbox, Nextcloud, Syncthing) that land beside real
# files after a restore: `original1.SKILL.md`, `x (conflicted copy 2026-01-23).md`,
# `.sync-conflict-…`, `~$x`. They ship as skill payload if left in place.
SYNC_ARTIFACT = re.compile(
    r"^original\d+\.|conflicted copy|\.sync-conflict-|^~\$|^\.~lock\."
)
# Jira reads go through one transport-neutral contract, so a session without the MCP adapter
# reports the read unavailable or uses the CLI helper instead of failing or improvising.
JIRA_READ_TOOL = "mcp__jira__jira_get"
JIRA_READ_CONTRACT = Path("skills/pr-status/references/read-backends.md")
REST_PATH = re.compile(r"(?P<wiki>/wiki)?/rest/(?:api|agile)/")


def scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        if value[0] == '"':
            value = value[1:-1].replace(r'\"', '"').replace(r"\\", "\\")
        else:
            value = value[1:-1].replace("''", "'")
    return value.strip()


def parse_frontmatter(path: Path) -> tuple[dict[str, str], list[str], int]:
    lines = path.read_text(encoding="utf-8").splitlines()
    errors: list[str] = []
    if not lines or lines[0] != "---":
        return {}, [f"{path}: frontmatter must start on line 1"], 0

    try:
        closing = lines.index("---", 1)
    except ValueError:
        return {}, [f"{path}: frontmatter has no closing delimiter"], 0

    fields: dict[str, str] = {}
    index = 1
    while index < closing:
        line = lines[index]
        if not line.strip() or line.lstrip().startswith("#"):
            index += 1
            continue
        match = TOP_LEVEL_FIELD.match(line)
        if not match:
            errors.append(f"{path}:{index + 1}: unsupported frontmatter line")
            index += 1
            continue

        key, raw_value = match.group(1), (match.group(2) or "").strip()
        if key in fields:
            errors.append(f"{path}:{index + 1}: duplicate frontmatter field '{key}'")
        if raw_value in {">", "|", ">-", "|-", ">+", "|+"}:
            block: list[str] = []
            index += 1
            while index < closing and (lines[index].startswith((" ", "\t")) or not lines[index]):
                if lines[index].strip():
                    block.append(lines[index].strip())
                index += 1
            fields[key] = " ".join(block)
            continue

        if not raw_value.startswith(('"', "'", "[", "{")):
            plain_value = re.split(r"(?:^|[ \t]+)#", raw_value, maxsplit=1)[0]
            if re.search(r":(?:[ \t]|$)", plain_value):
                errors.append(
                    f"{path}:{index + 1}: unquoted frontmatter field '{key}' contains "
                    "a YAML mapping delimiter; quote the value or use a block scalar"
                )

        fields[key] = scalar(raw_value)
        index += 1

    return fields, errors, closing + 1


def split_table_row(line: str) -> list[str]:
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for char in line.strip().strip("|"):
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            current.append(char)
            escaped = True
        elif char == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    cells.append("".join(current).strip())
    return cells


def normalized_header(cells: list[str]) -> list[str]:
    return [re.sub(r"\s*[¹²³⁴⁵⁶⁷⁸⁹⁰]+$", "", cell) for cell in cells]


def catalog_tables(readme: Path) -> list[tuple[str | None, list[list[str]]]]:
    """Return each Skill/Description table with its nearest '## ' topic heading."""
    if not readme.is_file():
        return []
    tables: list[tuple[str | None, list[list[str]]]] = []
    topic: str | None = None
    in_description_table = False
    for line in readme.read_text(encoding="utf-8").splitlines():
        heading = re.match(r"^(#{1,2})\s+(.+?)\s*$", line)
        if heading:
            topic = heading.group(2) if len(heading.group(1)) == 2 else None
        if not line.startswith("|"):
            in_description_table = False
            continue
        cells = split_table_row(line)
        if normalized_header(cells) == ["Skill", "Description"]:
            in_description_table = True
            tables.append((topic, []))
            continue
        if not cells or set(cells[0]) <= {"-", ":"}:
            continue
        if in_description_table and len(cells) >= 2:
            tables[-1][1].append(cells)
    return tables


def catalog_name(cell: str) -> str:
    return cell.replace("`", "").split()[0].strip()


def link_destination(target: str) -> str:
    target = target.strip()
    if target.startswith("<") and ">" in target:
        return target[1 : target.index(">")]
    return target.split(maxsplit=1)[0]


def relative_link_path(target: str) -> str:
    """The local path a link destination names, or "" for anchors, URLs and placeholders."""
    if (
        not target
        or target.startswith(("#", "/"))
        or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target)
        or any(part in target for part in PLACEHOLDER_LINK_PARTS)
        or target.lower() in {"url", "path", "link"}
    ):
        return ""
    return unquote(target.split("#", 1)[0].split("?", 1)[0])


def climbs_above_skills_root(markdown_rel_to_skills: Path, relative: str) -> bool:
    """True when lexical traversal climbs above skills/ (breaks through symlink installs)."""
    depth = len(markdown_rel_to_skills.parent.parts)
    for part in PurePosixPath(relative).parts:
        if part in ("", "."):
            continue
        if part == "..":
            depth -= 1
            if depth < 0:
                return True
        else:
            depth += 1
    return False


def validate_link_target(target: str, markdown: Path, root: Path, line_number: int) -> str:
    target = link_destination(target)
    relative = relative_link_path(target)
    if not relative:
        return ""
    resolved_root = root.resolve()
    resolved = (markdown.parent / relative).resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError:
        return f"{markdown}:{line_number}: relative link escapes repository: {target}"

    skills_root = (resolved_root / "skills").resolve()
    try:
        markdown_rel_to_skills = markdown.resolve().relative_to(skills_root)
    except ValueError:
        markdown_rel_to_skills = None

    if markdown_rel_to_skills is not None and len(markdown_rel_to_skills.parts) >= 2:
        if climbs_above_skills_root(markdown_rel_to_skills, relative):
            return (
                f"{markdown}:{line_number}: relative link escapes installed skills directory: "
                f"{target}"
            )
        try:
            target_parts = resolved.relative_to(skills_root).parts
        except ValueError:
            return (
                f"{markdown}:{line_number}: relative link escapes installed skills directory: "
                f"{target}"
            )
        if not target_parts or (
            len(target_parts) == 1 and not (skills_root / target_parts[0]).is_dir()
        ):
            return (
                f"{markdown}:{line_number}: relative link escapes installed skills directory: "
                f"{target}"
            )

    if not resolved.exists():
        return f"{markdown}:{line_number}: broken relative link: {target}"
    return ""


def inline_link_targets(line: str) -> list[str]:
    targets: list[str] = []
    for match in MARKDOWN_LINK_START.finditer(line):
        start = match.end()
        depth = 1
        escaped = False
        for index in range(start, len(line)):
            character = line[index]
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0:
                    targets.append(line[start:index])
                    break
    return targets


def markdown_link_targets(markdown: Path) -> list[tuple[int, str]]:
    """Inline and reference link destinations outside code fences, with their line numbers."""
    targets: list[tuple[int, str]] = []
    fenced = False
    for line_number, line in enumerate(markdown.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        targets.extend((line_number, target) for target in inline_link_targets(line))
        reference = REFERENCE_LINK.match(line)
        if reference:
            targets.append((line_number, reference.group(1)))
    return targets


def validate_markdown_links(markdown: Path, root: Path) -> list[str]:
    errors: list[str] = []
    for line_number, target in markdown_link_targets(markdown):
        error = validate_link_target(target, markdown, root, line_number)
        if error:
            errors.append(error)
    return errors


def markdown_body(text: str) -> str:
    """Text after any frontmatter: allowed-tools grants are not read instructions."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        closing = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), 0)
        lines = lines[closing + 1 :]
    return "\n".join(lines)


def validate_jira_read_contract(markdown: Path, root: Path) -> list[str]:
    contract = (root / JIRA_READ_CONTRACT).resolve()
    if markdown.resolve() == contract:
        return []
    body = markdown_body(markdown.read_text(encoding="utf-8"))
    if JIRA_READ_TOOL not in body:
        return []
    paths = list(REST_PATH.finditer(body))
    if paths and all(path.group("wiki") for path in paths):
        return []  # Confluence reads follow the confluence skill's reader rules.
    for _, target in markdown_link_targets(markdown):
        relative = relative_link_path(link_destination(target))
        if relative and (markdown.parent / relative).resolve() == contract:
            return []
    return [
        f"{markdown}: names {JIRA_READ_TOOL} without linking the Jira read contract "
        f"{JIRA_READ_CONTRACT}"
    ]


def validate_allowed_tools(fields: dict[str, str], skill_file: Path, root: Path) -> list[str]:
    errors: list[str] = []
    allowed_tools = fields.get("allowed-tools", "")
    for match in LOCAL_SKILL_PATH.finditer(allowed_tools):
        referenced_skill = match.group("skill")
        relative = match.group("path")
        skills_root = (root / "skills").resolve()
        base = (skills_root / referenced_skill).resolve()
        try:
            base.relative_to(skills_root)
        except ValueError:
            errors.append(
                f"{skill_file}: allowed-tools skill directory resolves outside repository "
                f"skills/{referenced_skill}"
            )
            continue
        candidate = (base / relative).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            errors.append(
                f"{skill_file}: allowed-tools path escapes skill directory "
                f"skills/{referenced_skill}/{relative}"
            )
            continue

        if any(character in relative for character in "*?["):
            matches: list[Path] = []
            for path in base.glob(relative):
                try:
                    path.resolve().relative_to(base)
                except ValueError:
                    errors.append(
                        f"{skill_file}: allowed-tools glob resolves outside skill directory "
                        f"skills/{referenced_skill}/{relative}"
                    )
                    continue
                if path.is_file():
                    matches.append(path)
            exists = bool(matches)
        else:
            exists = candidate.is_file()
        if not exists:
            errors.append(
                f"{skill_file}: allowed-tools references missing local file "
                f"skills/{referenced_skill}/{relative}"
            )
    return errors


def validate_catalog(readme: Path, skill_names: set[str]) -> list[str]:
    """Topic tables: every skill listed, alphabetical per topic, consistent cross-listing."""
    errors: list[str] = []
    descriptions: dict[str, set[str]] = {}
    for topic, rows in catalog_tables(readme):
        if topic is None:
            errors.append(f"{readme}: description table has no '## ' topic heading")
        names = [catalog_name(row[0]) for row in rows]
        for name, count in Counter(names).items():
            if count > 1:
                errors.append(
                    f"{readme}: duplicate description rows for skill '{name}' in topic '{topic}'"
                )
        if names != sorted(names):
            errors.append(f"{readme}: topic '{topic}' table is not alphabetical by skill name")
        for row in rows:
            descriptions.setdefault(catalog_name(row[0]), set()).add(row[1])

    for name in sorted(skill_names - set(descriptions)):
        errors.append(
            f"{readme}: skill '{name}' has no description row; list it under at least one topic"
        )
    for name in sorted(set(descriptions) - skill_names):
        errors.append(f"{readme}: description row references unknown skill '{name}'")
    for name, variants in sorted(descriptions.items()):
        if len(variants) > 1:
            errors.append(f"{readme}: skill '{name}' has differing descriptions across topics")
    return errors


def validate(root: Path) -> list[str]:
    errors: list[str] = []
    skills_root = root / "skills"
    readme = skills_root / "README.md"
    if not skills_root.is_dir():
        return [f"{skills_root}: skills directory not found"]

    skill_dirs = sorted(path for path in skills_root.iterdir() if path.is_dir())
    skill_files: list[Path] = []
    resolved_skills_root = skills_root.resolve()
    for directory in skill_dirs:
        try:
            directory.resolve().relative_to(resolved_skills_root)
        except ValueError:
            errors.append(f"{directory}: skill directory resolves outside repository")
            continue
        skill_file = directory / "SKILL.md"
        if not skill_file.is_file():
            errors.append(f"{directory}: skill directory has no SKILL.md")
            continue
        skill_files.append(skill_file)
    metadata: dict[str, dict[str, str]] = {}
    names: list[str] = []

    for skill_file in skill_files:
        fields, parse_errors, body_start = parse_frontmatter(skill_file)
        errors.extend(parse_errors)
        if parse_errors and not fields:
            continue

        directory_name = skill_file.parent.name
        for required in REQUIRED_FIELDS:
            if not fields.get(required, "").strip():
                errors.append(f"{skill_file}: missing required frontmatter field '{required}'")

        name = fields.get("name", "")
        if name and name != directory_name:
            errors.append(
                f"{skill_file}: frontmatter name '{name}' does not match directory '{directory_name}'"
            )
        if name and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            errors.append(f"{skill_file}: skill name '{name}' is not lowercase kebab-case")

        description = fields.get("description", "")
        if len(description) > MAX_DESCRIPTION_LENGTH:
            errors.append(
                f"{skill_file}: description is {len(description)} chars; maximum is "
                f"{MAX_DESCRIPTION_LENGTH}"
            )

        model_tier = fields.get("model-tier", "")
        if model_tier and model_tier not in ALLOWED_MODEL_TIERS:
            errors.append(
                f"{skill_file}: model-tier '{model_tier}' is invalid; expected one of "
                f"{', '.join(ALLOWED_MODEL_TIERS)}"
            )

        effort = fields.get("effort", "")
        if effort and effort not in ALLOWED_EFFORTS:
            errors.append(
                f"{skill_file}: effort '{effort}' is invalid; expected one of "
                f"{', '.join(ALLOWED_EFFORTS)}"
            )

        if "model" in fields and fields["model"] not in ALLOWED_CLAUDE_MODELS:
            errors.append(
                f"{skill_file}: model alias '{fields['model']}' is invalid; expected one of "
                f"{', '.join(ALLOWED_CLAUDE_MODELS)}"
            )

        status = fields.get("status", "").lower()
        body_lines = skill_file.read_text(encoding="utf-8").splitlines()[body_start:]
        first_body_line = next((line.strip() for line in body_lines if line.strip()), "")
        if status in ARCHIVED_STATUSES or first_body_line.upper().startswith(("ARCHIVED", "DEPRECATED")):
            errors.append(f"{skill_file}: archived/deprecated skill is present in the active skills directory")

        if name:
            names.append(name)
            metadata[name] = fields
        errors.extend(validate_allowed_tools(fields, skill_file, root))

    for name, count in Counter(names).items():
        if count > 1:
            errors.append(f"duplicate frontmatter skill name '{name}' appears {count} times")

    if not readme.is_file():
        errors.append(f"{readme}: catalog not found")
        return errors
    errors.extend(validate_catalog(readme, set(metadata)))

    markdown_files = sorted(skills_root.glob("**/*.md"))
    for markdown in markdown_files:
        errors.extend(validate_markdown_links(markdown, root))
        errors.extend(validate_jira_read_contract(markdown, root))

    for path in sorted(skills_root.rglob("*")):
        if SYNC_ARTIFACT.search(path.name):
            errors.append(f"{path}: file-sync artifact; restore the real file from git and delete this")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root (defaults to the validator parent repository)",
    )
    args = parser.parse_args()
    root = args.root.resolve()
    errors = validate(root)
    if errors:
        print(f"Skill catalog validation failed with {len(errors)} error(s):", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    skill_count = len(list((root / "skills").glob("*/SKILL.md")))
    print(f"Skill catalog validation: PASS ({skill_count} skills)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
