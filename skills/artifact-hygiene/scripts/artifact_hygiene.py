#!/usr/bin/env python3
"""Read-only local artifact-hygiene proof of concept."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import secrets
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from time import monotonic
from typing import Any, Iterable, Iterator
from urllib.parse import urlsplit

SCHEMA_VERSION = "artifact-hygiene/v2"
HELPER_VERSION = "0.8.0-poc"
SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
GITLEAKS_CONFIG = SKILL_ROOT / "references" / "gitleaks.toml"
DEFAULT_TIMEOUT_SECONDS = 600.0
MAX_COMMAND_OUTPUT_BYTES = 4_000_000
MAX_REPORT_OUTPUT_BYTES = 4_000_000
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 50_000_000
MAX_RECORDS = 100_000
MAX_FINDINGS = 2_000
MAX_CUSTOM_FINDINGS_PER_RECORD = 1_000

OBJECT_ID = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
RULE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SECRET_ALLOW_ID = re.compile(r"^ah1:[0-9a-f]{32}$")
SAFE_REF = re.compile(r"^refs/[A-Za-z0-9._/-]+$")
ORIGIN_REFS = "refs/remotes/origin/"
SAFE_REMOTE_PART = re.compile(r"^[A-Za-z0-9._-]+$")
SUPPRESSION_FILES = {".gitleaks.toml", ".gitleaksignore"}
DEPENDENCY_LOCKFILES = {
    "Cargo.lock",
    "Gemfile.lock",
    "Pipfile.lock",
    "bun.lock",
    "bun.lockb",
    "composer.lock",
    "deno.lock",
    "go.sum",
    "npm-shrinkwrap.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "pnpm-lock.yml",
    "poetry.lock",
    "uv.lock",
    "yarn.lock",
}
EXPECTED_IDENTITY_TRAILER = re.compile(
    rb"(?i)^[ \t]*(?:author|committer|co-authored-by|signed-off-by|"
    rb"reviewed-by|tested-by)[ \t]*:"
)
BEADS_ATTRIBUTION_FIELDS = frozenset({"owner", "created_by", "assignee"})
TRUE_VALUES = {"1", "true", "yes", "on"}
HISTORY_ONLY_CATEGORIES = {"ai-attribution", "bead-reference", "personal-data"}
PLACEHOLDER_EMAIL_DOMAINS = {
    b"example.com",
    b"example.net",
    b"example.org",
    b"localhost",
}
PLACEHOLDER_EMAIL_SUFFIXES = (b".example", b".invalid", b".localhost", b".test")
NPM_CODE_TOKEN = re.compile(rb"(?<!`)`([^`\s]{1,512})`(?!`)")
NPM_PATH_CONTEXT_BOUNDARY = re.compile(rb"[\s\"'`<>()\[\]{}]")
NPM_PATH_END = re.compile(rb"[/\s\"'`<>()\[\]{}]")
NPM_NAME = rb"[a-z0-9~-][a-z0-9._~-]*"
SEMVER_NUMBER = rb"(?:0|[1-9][0-9]*)"
SEMVER_PRERELEASE = rb"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
NPM_EXACT_VERSION = re.compile(
    rb"(?:@" + NPM_NAME + rb"/)?" + NPM_NAME + rb"@"
    + SEMVER_NUMBER + rb"\." + SEMVER_NUMBER + rb"\." + SEMVER_NUMBER
    + rb"(?:-" + SEMVER_PRERELEASE + rb"(?:\." + SEMVER_PRERELEASE + rb")*)?"
    + rb"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
WORKFLOW_ACTION_LINE = re.compile(rb"^ *(?:-[ ]+)?uses:[ ]+(?P<value>.+)$")
WORKFLOW_ACTION_SEGMENT = rb"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}"
WORKFLOW_ACTION_REFERENCE = re.compile(
    rb"(?:" + WORKFLOW_ACTION_SEGMENT + rb"/){1,}"
    + WORKFLOW_ACTION_SEGMENT + rb"@v?"
    + SEMVER_NUMBER + rb"\." + SEMVER_NUMBER + rb"\." + SEMVER_NUMBER
    + rb"(?:-" + SEMVER_PRERELEASE + rb"(?:\." + SEMVER_PRERELEASE + rb")*)?"
    + rb"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
BEAD_PREFIX = re.compile(r"[a-z][a-z0-9-]{0,31}")
BEAD_SUFFIX = rb"[a-z0-9]{3,8}"
BEAD_CHILD = rb"(?:\.[0-9]+)*"
BEAD_GENERIC = (
    rb"[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-(?=[a-z]*[0-9])(?=[0-9]*[a-z])" + BEAD_SUFFIX
)
GENERIC_BEAD_REMEDIATION = (
    "Confirm this is not a private tracker reference. Declare real prefixes with "
    "git config --local --add artifactHygiene.beadPrefixes <prefix> so they block."
)
HUNK_HEADER = re.compile(rb"@@ -[0-9]+(?:,[0-9]+)? \+([0-9]+)(?:,[0-9]+)? @@(?:[ \n]|$)")
SEALED_OVERRIDE = "sealed-secret-ciphertext"
SEALED_RSA_KEY_BYTES = {256, 384, 512, 1024}
SEALED_GCM_TAG_BYTES = 16
# Bytes YAML forbids or that some parsers treat as extra line breaks.
YAML_AMBIGUOUS_TEXT = re.compile(
    "\r(?!\n)|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]"
)
YAML_DOCUMENT_MARKER = re.compile(rb"(?:---|\.\.\.)(?=[ \t]|$)")
YAML_BARE_MARKER = re.compile(rb"(?:---|\.\.\.)(?: +#.*)? *")
YAML_ENTRY = re.compile(
    rb" *(?P<quote>[\"']?)(?P<key>[A-Za-z0-9_./][A-Za-z0-9_./-]*)(?P=quote):"
    rb"(?: +(?P<value>[|>][+-]?"
    rb"|\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|\{\}|\[\]"
    rb"|[^\s?:,\[\]{}#&*!|>'\"%@`-](?:[^\s:]|:(?=\S)| +(?=[^\s#]))*))?"
    rb"(?: +#.*)? *"
)
BEAD_CONFIG_PREFIX = re.compile(
    rb"^[ \t]*issue-prefix[ \t]*:[ \t]*\"?([a-z][a-z0-9-]{0,31})\"?[ \t]*$", re.MULTILINE
)
BEAD_JSONL_ID = re.compile(
    rb"\"id\"[ \t]*:[ \t]*\"([a-z][a-z0-9-]{0,31}?)-" + BEAD_SUFFIX + BEAD_CHILD + rb"\""
)
MAX_BEAD_PREFIXES = 32
MAX_BEAD_DISCOVERY_BYTES = 262_144
AUDIT_SELF_PATH = "/artifact-hygiene/"


@dataclass(frozen=True)
class CustomDetector:
    category: str
    detector: str
    severity: str
    pattern: re.Pattern[bytes]
    canary: bytes
    confidence: str = "high"


# Common nouns that follow a contact verb in headings and UI labels, such as
# "Contact Support" or "Call Stack". They are never read as a personal name, so keep
# out words that are also plausible surnames.
NON_NAME_WORDS = (
    b"account", b"accounts", b"address", b"admin", b"administration", b"administrator",
    b"body", b"broker", b"bus", b"center", b"centre", b"chain", b"customer", b"desk",
    b"details", b"feedback", b"form", b"format", b"graph", b"help", b"history", b"info",
    b"information", b"list", b"log", b"logs", b"notes", b"preferences", b"queue",
    b"request", b"requests", b"sales", b"server", b"service", b"services", b"settings",
    b"site", b"stack", b"status", b"subject", b"support", b"team", b"template",
    b"templates", b"trace", b"type", b"updates",
)
NAME_WORD = (
    rb"(?!(?i:" + b"|".join(NON_NAME_WORDS) + rb")(?![A-Za-z]))"
    rb"[A-Z][a-z]{2,63}(?:[-'][A-Z][a-z]{2,63})?"
)

CUSTOM_DETECTORS = (
    CustomDetector(
        category="session-link",
        detector="session.share-link",
        severity="high",
        pattern=re.compile(
            rb"https?://(?:chatgpt\.com/share|claude\.ai/share)/[^\s<>\"']+",
            re.IGNORECASE,
        ),
        canary=b"https://chatgpt.com/" + b"share/canary",
    ),
    CustomDetector(
        category="suppression-attempt",
        detector="scanner.inline-allow",
        severity="info",
        pattern=re.compile(rb"gitleaks\s*:\s*allow", re.IGNORECASE),
        canary=b"gitleaks" + b":allow",
    ),
    CustomDetector(
        category="personal-data",
        detector="pii.email",
        severity="high",
        pattern=re.compile(
            rb"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
            rb"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            rb"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
            rb"\.(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
        ),
        canary=b"canary" + b"@example.invalid",
    ),
    CustomDetector(
        category="personal-data",
        detector="pii.name",
        severity="high",
        pattern=re.compile(
            rb"(?i:\b(?:ask|contact|email|message|ping|call|tell|"
            rb"check[ \t]+with|follow[ \t]+up[ \t]+with|talk[ \t]+to)[ \t]+)"
            rb"(?:@[A-Za-z0-9_][A-Za-z0-9_.-]{1,63}|"
            + NAME_WORD
            + rb"(?:[ \t]+"
            + NAME_WORD
            + rb")?)(?![A-Za-z0-9_])"
        ),
        canary=b"ask " + b"Canary Person",
    ),
    CustomDetector(
        category="ai-attribution",
        detector="ai.attribution",
        severity="medium",
        pattern=re.compile(
            rb"(?im)^[ \t]*(?:co-authored-by[ \t]*:[ \t]*"
            rb"(?:claude(?:[ \t]+code)?|codex|openai|anthropic|"
            rb"github[ \t]+copilot|chatgpt|gemini)\b|"
            rb"generated[ \t]+(?:with|by)[ \t]+(?:claude(?:[ \t]+code)?|"
            rb"codex|openai|anthropic|github[ \t]+copilot|chatgpt|gemini)\b)"
        ),
        canary=b"Generated with " + b"Claude Code",
    ),
)
CUSTOM_DETECTOR_IDS = frozenset(
    {
        "session.share-link",
        "scanner.inline-allow",
        "beads.reference",
        "beads.generic-shape",
        "pii.email",
        "pii.name",
        "ai.attribution",
    }
)
OPTIONAL_DETECTOR_IDS = frozenset({"beads.reference"})


def bead_pattern(shape: bytes) -> re.Pattern[bytes]:
    return re.compile(
        rb"(?<![A-Za-z0-9-])(?:" + shape + rb")" + BEAD_CHILD + rb"(?![A-Za-z0-9-])"
    )


def build_bead_detectors(prefixes: tuple[str, ...]) -> tuple[CustomDetector, ...]:
    """Known prefixes block with any base36 suffix. The generic mixed letter-and-digit
    shape is a separate advisory detector that never re-reports a known prefix, so a
    repository file can only widen detection."""
    detectors: list[CustomDetector] = []
    exclusion = b""
    if prefixes:
        alternation = b"|".join(
            re.escape(prefix.encode()) for prefix in sorted(prefixes, key=len, reverse=True)
        )
        detectors.append(
            CustomDetector(
                category="bead-reference",
                detector="beads.reference",
                severity="high",
                pattern=bead_pattern(
                    b"(?:" + alternation + b")-(?!beads(?![A-Za-z0-9-]))" + BEAD_SUFFIX
                ),
                canary=prefixes[0].encode() + b"-shy",
            )
        )
        exclusion = b"(?!(?:" + alternation + b")-)"
    detectors.append(
        CustomDetector(
            category="bead-reference",
            detector="beads.generic-shape",
            severity="medium",
            pattern=bead_pattern(exclusion + BEAD_GENERIC),
            canary=b"canary" + b"-9yx",
            confidence="low",
        )
    )
    return tuple(detectors)


def active_detectors(bead_detectors: tuple[CustomDetector, ...]) -> tuple[CustomDetector, ...]:
    return CUSTOM_DETECTORS[:2] + bead_detectors + CUSTOM_DETECTORS[2:]


DEFAULT_DETECTORS = active_detectors(build_bead_detectors(()))


class AuditError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def deadline_error(error: AuditError, fallback: str) -> str:
    return "deadline-exceeded" if error.code == "command-timeout" else fallback


@dataclass(frozen=True)
class CommandResult:
    stdout: bytes
    returncode: int


@dataclass(frozen=True)
class Candidate:
    path: str
    data: bytes
    object_id: str


@dataclass
class Coverage:
    source: str
    status: str = "complete"
    records: int = 0
    bytes: int = 0
    base: str | None = None
    excludes: str | None = None
    limits: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def partial(self, code: str) -> None:
        self.status = "partial"
        if code not in self.errors:
            self.errors.append(code)

    def limited(self, code: str) -> None:
        self.partial(code)
        if code not in self.limits:
            self.limits.append(code)

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "source": self.source,
            "status": self.status,
            "records": self.records,
            "bytes": self.bytes,
            "limits": self.limits,
            "errors": self.errors,
        }
        if self.base is not None:
            result["base"] = self.base
        if self.excludes is not None:
            result["excludes"] = self.excludes
        return result


@dataclass(frozen=True)
class LargeBlob:
    object_id: str
    size: int


@dataclass
class SizePolicy:
    runner: BoundedRunner
    repository: Path
    object_format: str
    allowed: frozenset[str]
    base: str | None
    proofs: dict[str, bool | str] = field(default_factory=dict)
    tip_blobs: set[str] | str | None = None
    decisions: list[dict[str, Any]] = field(default_factory=list)
    seen: set[tuple[str, str, str | None, str]] = field(default_factory=set)

    def is_published(self, object_id: str) -> bool | str:
        if object_id in self.proofs:
            return self.proofs[object_id]
        if self.base is None:
            self.proofs[object_id] = False
            return False
        expected_length = 40 if self.object_format == "sha1" else 64
        if len(object_id) != expected_length or not OBJECT_ID.fullmatch(object_id):
            self.proofs[object_id] = "publication-proof-failed"
            return "publication-proof-failed"
        if self.tip_blobs is None:
            try:
                output = git(self.runner, self.repository, "ls-tree", "-r", "-z", self.base).stdout
                records = list(filter(None, output.split(b"\0")))
                if len(records) > MAX_RECORDS:
                    raise AuditError("publication-proof-failed")
                blobs: set[str] = set()
                for record in records:
                    metadata = record.split(b"\t", 1)[0].split(b" ")
                    if len(metadata) != 3:
                        raise AuditError("publication-proof-failed")
                    _, kind, raw_oid = metadata
                    oid = raw_oid.decode("ascii", "replace")
                    if not OBJECT_ID.fullmatch(oid):
                        raise AuditError("publication-proof-failed")
                    if kind == b"blob":
                        blobs.add(oid)
                self.tip_blobs = blobs
            except AuditError as error:
                self.tip_blobs = deadline_error(error, "publication-proof-failed")
        if isinstance(self.tip_blobs, str):
            self.proofs[object_id] = self.tip_blobs
            return self.tip_blobs
        if object_id in self.tip_blobs:
            self.proofs[object_id] = True
            return True
        try:
            result = git(
                self.runner,
                self.repository,
                "-c",
                "core.commitGraph=false",
                "-c",
                "log.showRoot=true",
                "log",
                "-n",
                "1",
                "--format=%H",
                "--no-patch",
                "--no-show-signature",
                "--no-renames",
                "--no-relative",
                "--diff-merges=separate",
                f"--find-object={object_id}",
                self.base,
                "--",
            )
            lines = decode_text(result.stdout).splitlines()
            if any(not OBJECT_ID.fullmatch(line) for line in lines) or len(lines) > 1:
                raise AuditError("publication-proof-failed")
            published: bool | str = bool(lines)
        except AuditError as error:
            published = deadline_error(error, "publication-proof-failed")
        self.proofs[object_id] = published
        return published

    def record(self, blob: LargeBlob, path: str, coverage: Coverage, commit: str | None = None) -> None:
        published = self.is_published(blob.object_id)
        if isinstance(published, str):
            coverage.partial(published)
            reason = published
        elif published:
            reason = "published-base-history"
        elif blob.object_id in self.allowed:
            reason = "local-blob-allowance"
        else:
            reason = "unapproved-large-blob"
        denied = reason in {
            "deadline-exceeded", "publication-proof-failed", "unapproved-large-blob"
        }
        if reason == "unapproved-large-blob":
            coverage.partial("file-too-large")
        key = (coverage.source, path, commit, blob.object_id)
        if key in self.seen:
            return
        if len(self.decisions) >= MAX_FINDINGS:
            coverage.limited("size-decision-limit")
            return
        self.seen.add(key)
        self.decisions.append({
            "location": {"source": coverage.source, "path": path, "commit": commit},
            "blobId": blob.object_id,
            "size": blob.size,
            "decision": "deny" if denied else "skipped-by-policy",
            "reason": reason,
            "remediation": (
                "Review this unscanned blob before explicitly allowing it with: "
                "git config --local --add artifactHygiene.allowLargeBlobs " + blob.object_id
                if denied else "Size-only skip; content was not scanned."
            ),
        })


@dataclass
class LineProvenance:
    """Base-tip content per path, so an unchanged line inside an edited file can
    still be proven already published."""

    runner: BoundedRunner
    repository: Path
    base: str | None
    contents: dict[str, bytes | None] = field(default_factory=dict)

    def covers(self, path: str, segment: bytes) -> bool:
        if self.base is None or not segment.strip():
            return False
        if path not in self.contents:
            blob = self.read_blob(f"{self.base}:{path}")
            self.contents[path] = None if blob is None else b"\n" + blob + b"\n"
        content = self.contents[path]
        return content is not None and b"\n" + segment + b"\n" in content

    def read_blob(self, spec: str) -> bytes | None:
        try:
            size_result = git(
                self.runner, self.repository, "cat-file", "-s", spec, allowed_returncodes=(0, 128)
            )
            if size_result.returncode != 0:
                return None
            size = int(decode_text(size_result.stdout))
            if size > MAX_FILE_BYTES:
                return None
            blob = git(self.runner, self.repository, "cat-file", "blob", spec).stdout
        except AuditError as error:
            if error.code == "command-timeout":
                raise
            return None
        except ValueError:
            return None
        return blob if len(blob) == size else None


@dataclass
class ContentOrigin:
    """Identity of a scanned buffer: maps its lines to file lines, to
    already-published state and to SealedSecret ciphertext."""

    path: str
    data: bytes
    provenance: LineProvenance
    line_map: tuple[int, ...] | None = None
    object_id: str | None = None
    lines: list[bytes] | None = field(default=None, init=False, repr=False)
    sealed: dict[int, tuple[int, int]] | None = field(default=None, init=False, repr=False)

    def segment(self, start: int, end: int | None) -> list[bytes]:
        if self.lines is None:
            self.lines = self.data.split(b"\n")
        return self.lines[start - 1 : max(start, end or start)]

    def locate(self, start: int | None, end: int | None = None) -> tuple[int | None, bool]:
        if start is None:
            return None, False
        published = self.provenance.covers(self.path, b"\n".join(self.segment(start, end)))
        if self.line_map is None:
            return start, published
        return (self.line_map[start - 1] if start <= len(self.line_map) else None), published

    def sealed_spans(self) -> dict[int, tuple[int, int]]:
        """Sealed values by scanned line. Added history lines are only a fragment, so
        their structure comes from the whole file at that commit."""
        if self.sealed is None:
            if self.line_map is None:
                self.sealed = sealed_value_spans(self.data)
            else:
                self.sealed = {}
                blob = self.provenance.read_blob(self.object_id) if self.object_id else None
                spans = sealed_value_spans(blob) if blob is not None else {}
                file_lines = blob.split(b"\n") if spans else []
                for line, file_line in enumerate(self.line_map, 1):
                    if file_line in spans and self.segment(line, None) == [file_lines[file_line - 1]]:
                        self.sealed[line] = spans[file_line]
        return self.sealed

    def is_sealed(self, start: int | None, end: int | None, secret: Any) -> bool:
        """Whether every occurrence of the secret on its reported lines is ciphertext."""
        if start is None or not isinstance(secret, str) or not secret:
            return False
        needle = re.compile(re.escape(secret.encode("utf-8")))
        found = False
        for line, text in enumerate(self.segment(start, end), start):
            for match in needle.finditer(text):
                value_start, value_end = self.sealed_spans().get(line, (0, 0))
                if not value_start <= match.start() < match.end() <= value_end:
                    return False
                found = True
        return found


@dataclass
class FindingCollector:
    allowed_secret_fingerprints: frozenset[str] = frozenset()
    items: list[dict[str, Any]] = field(default_factory=list)
    suppressed: list[dict[str, Any]] = field(default_factory=list)
    occurrence_ids: set[str] = field(default_factory=set)
    sealed: dict[tuple[str, str, str, str], set[int]] = field(default_factory=dict)

    def add_sealed(self, location: dict[str, Any], coverage: Coverage) -> bool:
        key = (
            location["source"], location["path"], location["commit"] or "", location.get("blobId", "")
        )
        if key not in self.sealed and len(self.sealed) >= MAX_FINDINGS:
            coverage.limited("finding-limit")
            return False
        self.sealed.setdefault(key, set()).add(location["line"])
        return True

    def sealed_report(self) -> list[dict[str, Any]]:
        return [
            {
                "location": {
                    "source": source, "path": path, "commit": commit or None, "blobId": blob or None,
                },
                "values": len(lines),
            }
            for (source, path, commit, blob), lines in sorted(self.sealed.items())
        ]

    def add(self, additions: list[dict[str, Any]], coverage: Coverage) -> bool:
        for item in additions:
            if item["policy"]["override"] == SEALED_OVERRIDE:
                if not self.add_sealed(item["location"], coverage):
                    return False
                continue
            occurrence_id_value = item["occurrenceId"]
            if occurrence_id_value in self.occurrence_ids:
                continue
            if len(self.items) + len(self.suppressed) >= MAX_FINDINGS:
                coverage.limited("finding-limit")
                return False
            if item.get("allowId") in self.allowed_secret_fingerprints:
                item["policy"] = {
                    **item["policy"],
                    "override": "local-secret-fingerprint",
                }
                self.suppressed.append(item)
            else:
                self.items.append(item)
            self.occurrence_ids.add(occurrence_id_value)
        return True


def block_termination_signals() -> set[signal.Signals] | None:
    if not hasattr(signal, "pthread_sigmask"):
        return None
    try:
        return signal.pthread_sigmask(
            signal.SIG_BLOCK,
            {signal.SIGINT, signal.SIGTERM},
        )
    except (OSError, ValueError):
        return None


def restore_signal_mask(previous_mask: set[signal.Signals] | None) -> None:
    if previous_mask is None:
        return
    signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)


def cleanup_process(
    process: subprocess.Popen[bytes],
    selector: selectors.BaseSelector | None,
) -> None:
    previous_mask = block_termination_signals()
    try:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                if process.poll() is None:
                    try:
                        process.kill()
                    except OSError:
                        pass
        try:
            process.wait()
        except (ChildProcessError, OSError):
            pass
        if selector is not None:
            try:
                selector.close()
            except Exception:
                pass
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is None or stream.closed:
                continue
            try:
                stream.close()
            except (OSError, ValueError):
                pass
    finally:
        restore_signal_mask(previous_mask)


class BoundedRunner:
    def __init__(self, deadline: float) -> None:
        self.deadline = deadline

    def run(
        self,
        args: list[str],
        *,
        cwd: Path,
        input_bytes: bytes | None = None,
        allowed_returncodes: Iterable[int] = (0,),
        environment_overrides: dict[str, str] | None = None,
    ) -> CommandResult:
        if monotonic() >= self.deadline:
            raise AuditError("command-timeout")
        environment = sanitized_environment()
        if environment_overrides:
            environment.update(environment_overrides)
        spawn_signal_mask = block_termination_signals()
        try:
            process = subprocess.Popen(
                args,
                cwd=cwd,
                env=environment,
                stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as error:
            restore_signal_mask(spawn_signal_mask)
            raise AuditError("command-unavailable") from error
        except BaseException:
            restore_signal_mask(spawn_signal_mask)
            raise

        selector: selectors.BaseSelector | None = None
        setup_complete = False
        returncode: int | None = None
        try:
            restore_signal_mask(spawn_signal_mask)
            spawn_signal_mask = None
            if process.stdout is None or process.stderr is None:
                raise AuditError("command-setup-failed")
            os.set_blocking(process.stdout.fileno(), False)
            os.set_blocking(process.stderr.fileno(), False)
            if process.stdin is not None:
                os.set_blocking(process.stdin.fileno(), False)
            output = bytearray()
            error_output = bytearray()
            selector = selectors.DefaultSelector()
            selector.register(process.stdout, selectors.EVENT_READ, output)
            selector.register(process.stderr, selectors.EVENT_READ, error_output)
            input_view = memoryview(input_bytes or b"")
            input_offset = 0
            if process.stdin is not None:
                if input_view:
                    selector.register(process.stdin, selectors.EVENT_WRITE)
                else:
                    process.stdin.close()
            setup_complete = True

            while selector.get_map():
                remaining = self.deadline - monotonic()
                if remaining <= 0:
                    raise AuditError("command-timeout")
                events = selector.select(min(remaining, 0.25))
                for key, mask in events:
                    if mask & selectors.EVENT_WRITE:
                        try:
                            written = os.write(
                                key.fd,
                                input_view[input_offset : input_offset + 65_536],
                            )
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            written = len(input_view) - input_offset
                        input_offset += written
                        if input_offset >= len(input_view):
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                        continue

                    try:
                        chunk = os.read(key.fd, 65_536)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    key.data.extend(chunk)
                    if len(output) + len(error_output) > MAX_COMMAND_OUTPUT_BYTES:
                        raise AuditError("command-output-limit")
            returncode = process.wait()
        except AuditError:
            raise
        except Exception as error:
            raise AuditError(
                "command-failed" if setup_complete else "command-setup-failed"
            ) from error
        finally:
            cleanup_process(process, selector)
            restore_signal_mask(spawn_signal_mask)

        if returncode not in set(allowed_returncodes):
            raise AuditError("command-failed")
        return CommandResult(bytes(output), returncode)


def process_path() -> str:
    entries = [
        entry
        for entry in os.environ.get("PATH", os.defpath).split(os.pathsep)
        if entry and os.path.isabs(entry)
    ]
    return os.pathsep.join(dict.fromkeys(entries)) or os.defpath


def resolve_executable(value: str, repository: Path | None = None) -> str | None:
    candidate = value if os.path.isabs(value) else shutil.which(value, path=process_path())
    if not candidate:
        return None
    try:
        resolved = Path(candidate).resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        return None
    if repository is not None and resolved.is_relative_to(repository):
        raise AuditError("untrusted-executable")
    return str(resolved)


def sanitized_environment() -> dict[str, str]:
    environment = {"PATH": process_path()}
    if "SYSTEMROOT" in os.environ:
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    environment.update(
        {
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_GRAFT_FILE": os.devnull,
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
            "NO_COLOR": "1",
            "PAGER": "cat",
        }
    )
    return environment


def git(
    runner: BoundedRunner,
    repository: Path,
    *arguments: str,
    allowed_returncodes: Iterable[int] = (0,),
    input_bytes: bytes | None = None,
) -> CommandResult:
    executable = resolve_executable("git", repository)
    if executable is None:
        raise AuditError("git-unavailable")
    try:
        return runner.run(
            [
                executable,
                "--no-pager",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.untrackedCache=false",
                "-c",
                "submodule.recurse=false",
                *arguments,
            ],
            cwd=repository,
            input_bytes=input_bytes,
            allowed_returncodes=allowed_returncodes,
        )
    except AuditError as error:
        if error.code == "command-unavailable":
            raise AuditError("git-unavailable") from error
        raise


def decode_text(value: bytes) -> str:
    return value.decode("utf-8", "replace").strip()


def safe_path(value: str) -> str | None:
    normalized = value
    pure = PurePosixPath(normalized)
    if not normalized or pure.is_absolute() or ".." in pure.parts:
        return None
    sanitized = "".join(
        "?" if ord(character) < 32 or ord(character) == 127 else character
        for character in normalized
    )
    return sanitized[:500] or None


def safe_ref(value: str) -> str | None:
    return value if SAFE_REF.fullmatch(value) and ".." not in value else None


def occurrence_id(
    category: str,
    source: str,
    path: str,
    line: int | None,
    commit: str | None,
    detector: str,
    content_id: str | None = None,
) -> str:
    identity: list[Any] = [category, source, path, line, commit, detector]
    if content_id is not None:
        identity.append(content_id)
    material = json.dumps(
        identity,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "occ:" + hashlib.sha256(material.encode("ascii")).hexdigest()[:24]


def secret_allow_id(rule: str, secret: Any) -> str | None:
    if not isinstance(secret, str) or not secret or secret == "REDACTED":  # noqa: S105
        return None
    material = (
        b"artifact-hygiene/allow-secret/v1\0"
        + rule.encode("ascii")
        + b"\0"
        + secret.encode("utf-8")
    )
    return "ah1:" + hashlib.sha256(material).hexdigest()[:32]


def finding(
    *,
    category: str,
    detector: str,
    severity: str,
    confidence: str,
    source: str,
    path: str,
    line: int | None = None,
    commit: str | None = None,
    field_name: str | None = None,
    allow_id: str | None = None,
    publication: str | None = None,
) -> dict[str, Any]:
    evidence_tokens = {
        "secret": "[REDACTED:SECRET]",
        "session-link": "[REDACTED:SESSION-LINK]",
        "suppression-attempt": "[REDACTED:SUPPRESSION-CONTROL]",
        "bead-reference": "[REDACTED:BEAD-REFERENCE]",
        "personal-data": "[REDACTED:PERSONAL-DATA]",
        "ai-attribution": "[REDACTED:AI-ATTRIBUTION]",
    }
    remediation = {
        "secret": "Remove or rotate the credential before publication, then rerun the audit.",
        "session-link": "Remove the private session link or replace it with approved public context.",
        "suppression-attempt": "Review the scanner control; repository controls cannot suppress this audit.",
        "bead-reference": "Remove the private tracker reference before publication.",
        "personal-data": "Remove or replace the personal data before publication.",
        "ai-attribution": "Remove the AI attribution boilerplate before publication.",
    }
    if detector == "beads.generic-shape":
        remediation[category] = GENERIC_BEAD_REMEDIATION
    result = {
        "occurrenceId": occurrence_id(
            category, source, path, line, commit, detector, allow_id
        ),
        "familyId": "family:"
        + hashlib.sha256(
            json.dumps([category, detector, path], separators=(",", ":")).encode()
        ).hexdigest()[:20],
        "detector": detector,
        "category": category,
        "severity": severity,
        "confidence": confidence,
        "location": {
            "source": source,
            "publication": publication or source,
            "path": path,
            "commit": commit,
            "field": field_name,
            "line": line,
        },
        "evidence": {"token": evidence_tokens[category]},
        "policy": {"rule": detector, "override": None},
        "remediation": remediation[category],
    }
    if allow_id is not None:
        result["allowId"] = allow_id
    return result


def finding_grade(item: dict[str, Any]) -> str:
    category = item["category"]
    severity = item["severity"]
    publication = item["location"]["publication"]
    if (
        category not in {"secret", "session-link", "personal-data", "bead-reference",
                         "ai-attribution", "suppression-attempt"}
        or severity not in {"critical", "high", "medium", "low", "info"}
        or item["confidence"] not in {"high", "medium", "low"}
        or publication not in {"working-tree", "branch-history", "already-published"}
        or severity == "critical"
    ):
        return "block"
    if category == "suppression-attempt" and severity == "info":
        return "advisory"
    if item["detector"] == "beads.generic-shape" or publication == "already-published":
        return "advisory"
    return "block"


def graded_verdict(findings: list[dict[str, Any]], status: str) -> str:
    if status != "complete" or any(item["policy"].get("grade") != "advisory" for item in findings):
        return "block"
    return "advisory" if findings else "clean"


def blob_object_id(data: bytes, object_format: str) -> str:
    digest = hashlib.new(object_format, usedforsecurity=False)
    digest.update(f"blob {len(data)}\0".encode("ascii"))
    digest.update(data)
    return digest.hexdigest()


def add_candidate_findings(
    collector: FindingCollector, additions: list[dict[str, Any]], candidate: Candidate,
    coverage: Coverage, size_policy: SizePolicy,
) -> bool:
    if additions:
        published = size_policy.is_published(candidate.object_id)
        if isinstance(published, str):
            coverage.partial(published)
        for item in additions:
            location = item["location"]
            if isinstance(published, str):
                location["publication"] = "unknown"
            elif published:
                location["publication"] = "already-published"
            location["blobId"] = candidate.object_id
            item["occurrenceId"] = occurrence_id(
                item["category"], location["source"], location["path"], location["line"],
                location["commit"], item["detector"], candidate.object_id + ":" + item.get("allowId", ""),
            )
    return collector.add(additions, coverage)


def resolve_repository(runner: BoundedRunner, target: Path) -> tuple[Path, str | None]:
    if not target.exists() or not target.is_dir():
        raise AuditError("repository-unavailable")
    try:
        root_result = git(runner, target, "rev-parse", "--show-toplevel")
    except AuditError as error:
        if error.code == "command-timeout":
            raise
        raise AuditError("not-git-repository") from error
    root_text = decode_text(root_result.stdout)
    if not root_text:
        raise AuditError("not-git-repository")
    root = Path(root_text).resolve()
    head_result = git(
        runner,
        root,
        "rev-parse",
        "--verify",
        "HEAD",
        allowed_returncodes=(0, 1, 128),
    )
    head_text = decode_text(head_result.stdout)
    head = head_text if OBJECT_ID.fullmatch(head_text) else None
    return root, head


def repository_identity(runner: BoundedRunner, repository: Path) -> str:
    result = git(
        runner,
        repository,
        "config",
        "--get",
        "remote.origin.url",
        allowed_returncodes=(0, 1),
    )
    raw = decode_text(result.stdout)
    if not raw:
        return "local-repository"
    host = ""
    path = ""
    if raw.startswith("git@") and ":" in raw:
        host, path = raw[4:].split(":", 1)
    else:
        parsed = urlsplit(raw)
        host = parsed.hostname or ""
        path = parsed.path.lstrip("/")
    parts = path.removesuffix(".git").split("/")
    if (
        SAFE_REMOTE_PART.fullmatch(host)
        and len(parts) == 2
        and all(SAFE_REMOTE_PART.fullmatch(part) for part in parts)
    ):
        return f"{host.lower()}/{parts[0]}/{parts[1]}"
    return "local-repository"


def repository_state(
    runner: BoundedRunner, repository: Path
) -> tuple[bytes, bytes, bytes]:
    head = git(
        runner,
        repository,
        "rev-parse",
        "--verify",
        "HEAD",
        allowed_returncodes=(0, 1, 128),
    ).stdout
    status = git(
        runner,
        repository,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
    ).stdout
    refs = git(
        runner,
        repository,
        "show-ref",
        "--head",
        allowed_returncodes=(0, 1),
    ).stdout
    return head, status, refs


def read_candidate(
    repository: Path, relative: str, size_policy: SizePolicy
) -> bytes | LargeBlob | None:
    target = repository / relative
    try:
        initial = target.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise AuditError("file-read-failed") from error
    if not stat.S_ISREG(initial.st_mode):
        return None

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(target, flags)
    except OSError as error:
        raise AuditError("file-read-failed") from error
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            return None
        if (initial.st_dev, initial.st_ino) != (before.st_dev, before.st_ino):
            raise AuditError("file-changed")
        large = before.st_size > MAX_FILE_BYTES
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            if large:
                digest = hashlib.new(size_policy.object_format, usedforsecurity=False)
                digest.update(f"blob {before.st_size}\0".encode("ascii"))
                count = 0
                while chunk := handle.read(65_536):
                    if monotonic() >= size_policy.runner.deadline:
                        raise AuditError("command-timeout")
                    count += len(chunk)
                    if count > before.st_size:
                        raise AuditError("file-changed")
                    digest.update(chunk)
                if count != before.st_size:
                    raise AuditError("file-changed")
                data: bytes | LargeBlob = LargeBlob(digest.hexdigest(), count)
            else:
                data = handle.read(MAX_FILE_BYTES + 1)
                if len(data) > MAX_FILE_BYTES:
                    raise AuditError("file-changed")
        after = os.fstat(descriptor)
        if (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
            before.st_ctime_ns,
        ) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise AuditError("file-changed")
        return data
    finally:
        os.close(descriptor)


def collect_candidates(
    runner: BoundedRunner,
    repository: Path,
    coverage: Coverage,
    size_policy: SizePolicy,
) -> list[Candidate]:
    result = git(
        runner,
        repository,
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
    )
    raw_paths = sorted(set(filter(None, result.stdout.split(b"\0"))))
    if len(raw_paths) > MAX_RECORDS:
        coverage.partial("record-limit")
        raw_paths = raw_paths[:MAX_RECORDS]

    candidates: list[Candidate] = []
    total_bytes = 0
    for raw_path in raw_paths:
        decoded = os.fsdecode(raw_path)
        relative = safe_path(decoded)
        if relative is None or relative != decoded:
            coverage.partial("unsafe-path")
            continue
        try:
            data = read_candidate(repository, relative, size_policy)
        except AuditError as error:
            coverage.partial(deadline_error(error, error.code))
            if error.code == "command-timeout":
                break
            continue
        if isinstance(data, LargeBlob):
            size_policy.record(data, relative, coverage)
            continue
        if data is None or b"\0" in data:
            continue
        if total_bytes + len(data) > MAX_TOTAL_BYTES:
            coverage.partial("byte-limit")
            break
        total_bytes += len(data)
        candidates.append(Candidate(relative, data, blob_object_id(data, size_policy.object_format)))
    indexed = git(runner, repository, "ls-files", "--stage", "-z")
    index_records = list(filter(None, indexed.stdout.split(b"\0")))
    if len(index_records) > MAX_RECORDS:
        coverage.partial("record-limit")
        index_records = index_records[:MAX_RECORDS]
    seen = {
        (candidate.path, hashlib.sha256(candidate.data).digest())
        for candidate in candidates
    }
    for record in index_records:
        try:
            metadata, raw_path = record.split(b"\t", 1)
            mode, object_id, stage = metadata.split(b" ", 2)
        except ValueError:
            coverage.partial("index-invalid-output")
            continue
        if stage != b"0":
            coverage.partial("unmerged-index")
            continue
        if mode not in {b"100644", b"100755"}:
            continue
        object_text = object_id.decode("ascii", "ignore")
        if not OBJECT_ID.fullmatch(object_text):
            coverage.partial("index-invalid-output")
            continue
        decoded = os.fsdecode(raw_path)
        relative = safe_path(decoded)
        if relative is None or relative != decoded:
            coverage.partial("unsafe-path")
            continue
        try:
            size_result = git(runner, repository, "cat-file", "-s", object_text)
            size = int(decode_text(size_result.stdout))
            if size > MAX_FILE_BYTES:
                size_policy.record(LargeBlob(object_text, size), relative, coverage)
                continue
            blob = git(runner, repository, "cat-file", "blob", object_text).stdout
        except AuditError as error:
            coverage.partial(deadline_error(error, "index-read-failed"))
            if error.code == "command-timeout":
                break
            continue
        except ValueError:
            coverage.partial("index-read-failed")
            continue
        if len(blob) != size:
            coverage.partial("index-read-failed")
            continue
        if b"\0" in blob:
            continue
        key = (relative, hashlib.sha256(blob).digest())
        if key in seen:
            continue
        if total_bytes + len(blob) > MAX_TOTAL_BYTES:
            coverage.partial("byte-limit")
            break
        seen.add(key)
        total_bytes += len(blob)
        candidates.append(Candidate(relative, blob, object_text))

    coverage.records = len(candidates)
    coverage.bytes = total_bytes
    return candidates


def safe_temp_parent(repository: Path) -> Path:
    candidates = [Path(tempfile.gettempdir()), Path("/tmp"), Path("/var/tmp")]
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if (
            resolved.is_dir()
            and os.access(resolved, os.W_OK | os.X_OK)
            and not resolved.is_relative_to(repository)
        ):
            return resolved
    raise AuditError("safe-temp-unavailable")


def scanner_version(
    runner: BoundedRunner, repository: Path, executable: str
) -> str | None:
    try:
        result = runner.run([executable, "version"], cwd=repository)
    except AuditError as error:
        if error.code == "command-timeout":
            raise
        return None
    match = re.search(rb"\b([0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?)\b", result.stdout)
    return match.group(1).decode("ascii") if match else "unknown"


def scanner_arguments(
    executable: str,
    mode: str,
    ignore_path: Path,
    deadline: float,
) -> list[str]:
    timeout = max(1, math.ceil(deadline - monotonic()) + 1)
    return [
        executable,
        mode,
        "--config",
        str(GITLEAKS_CONFIG),
        "--gitleaks-ignore-path",
        str(ignore_path),
        "--ignore-gitleaks-allow",
        "--redact=0",
        "--report-format",
        "json",
        "--report-path",
        "-",
        "--no-banner",
        "--no-color",
        "--log-level",
        "error",
        "--timeout",
        str(timeout),
    ]


def normalized_rule(value: Any) -> str:
    return value if isinstance(value, str) and RULE_ID.fullmatch(value) else "unknown-rule"


def normalized_line(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def parse_scanner_findings(
    output: bytes,
    *,
    source: str,
    fallback_path: str | None,
    fallback_commit: str | None = None,
    field_name: str | None = None,
    origin: ContentOrigin | None = None,
) -> list[dict[str, Any]]:
    try:
        payload = json.loads(output.decode("utf-8", "replace") or "[]")
    except json.JSONDecodeError as error:
        raise AuditError("scanner-invalid-output") from error
    if not isinstance(payload, list):
        raise AuditError("scanner-invalid-output")

    results: list[dict[str, Any]] = []
    for record in payload:
        if not isinstance(record, dict):
            raise AuditError("scanner-invalid-output")
        path = fallback_path
        if path is None and isinstance(record.get("File"), str):
            path = safe_path(record["File"])
        if path is None:
            path = "[path-unavailable]"
        commit_value = record.get("Commit")
        commit = (
            commit_value
            if isinstance(commit_value, str) and OBJECT_ID.fullmatch(commit_value)
            else fallback_commit
        )
        rule = normalized_rule(record.get("RuleID"))
        line = normalized_line(record.get("StartLine"))
        published = sealed = False
        if origin is not None:
            end_line = normalized_line(record.get("EndLine"))
            sealed = origin.is_sealed(line, end_line, record.get("Secret"))
            line, published = origin.locate(line, end_line)
        item = finding(
            category="secret",
            detector=f"gitleaks.{rule}",
            severity="high",
            confidence="high",
            source=source,
            path=path,
            line=line,
            commit=commit,
            field_name=field_name,
            allow_id=secret_allow_id(rule, record.get("Secret")),
            publication="already-published" if published else None,
        )
        if sealed:
            item["policy"]["override"] = SEALED_OVERRIDE
        results.append(item)
    return results


def scanner_capability_probe(
    runner: BoundedRunner,
    repository: Path,
    executable: str,
    ignore_path: Path,
    deadline: float,
    environment: dict[str, str],
) -> bool:
    alphabet = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    random_bytes = secrets.token_bytes(16)
    suffix = bytes(alphabet[value % len(alphabet)] for value in random_bytes)
    canary = b"aws_access_key_id = " + b"AKIA" + suffix + b"\n"
    try:
        result = runner.run(
            scanner_arguments(executable, "stdin", ignore_path, deadline),
            cwd=repository,
            input_bytes=canary,
            allowed_returncodes=(0, 1),
            environment_overrides=environment,
        )
        findings = parse_scanner_findings(
            result.stdout,
            source="capability-probe",
            fallback_path="[capability-probe]",
        )
    except AuditError as error:
        if error.code == "command-timeout":
            raise
        return False
    return (
        result.returncode == 1
        and bool(findings)
        and all(item.get("allowId") for item in findings)
    )


def detector_policy(
    runner: BoundedRunner, repository: Path
) -> tuple[frozenset[str], frozenset[str], str]:
    environment_allows = (
        os.environ.get("ARTIFACT_HYGIENE_ALLOW_BEAD_REFERENCES", "").lower()
        in TRUE_VALUES
    )
    configured = git(
        runner,
        repository,
        "config",
        "--local",
        "--no-includes",
        "--get",
        "artifactHygiene.allowBeadReferences",
        allowed_returncodes=(0, 1),
    )
    config_allows = decode_text(configured.stdout).lower() in TRUE_VALUES
    configured_fingerprints = git(
        runner,
        repository,
        "config",
        "--local",
        "--no-includes",
        "--get-all",
        "artifactHygiene.allowSecretFingerprints",
        allowed_returncodes=(0, 1),
    )
    allowed_secret_fingerprints = frozenset(
        value
        for line in decode_text(configured_fingerprints.stdout).splitlines()
        for value in (part.strip() for part in line.split(","))
        if SECRET_ALLOW_ID.fullmatch(value)
    )
    allowed_categories = (
        frozenset({"bead-reference"})
        if environment_allows or config_allows
        else frozenset()
    )
    policy = "defaults"
    if allowed_categories:
        policy += "+allow-bead-references"
    if allowed_secret_fingerprints:
        policy += "+allow-secret-fingerprints"
    return allowed_categories, allowed_secret_fingerprints, policy


def large_blob_policy(
    runner: BoundedRunner, repository: Path, history: Coverage
) -> SizePolicy:
    object_format = decode_text(git(runner, repository, "rev-parse", "--show-object-format").stdout)
    if object_format not in {"sha1", "sha256"}:
        raise AuditError("unsupported-object-format")
    configured = git(
        runner, repository, "config", "--local", "--no-includes", "--get-all",
        "artifactHygiene.allowLargeBlobs", allowed_returncodes=(0, 1),
    )
    length = 40 if object_format == "sha1" else 64
    allowed = frozenset(
        value for line in decode_text(configured.stdout).splitlines()
        for value in (part.strip() for part in line.split(","))
        if len(value) == length and OBJECT_ID.fullmatch(value)
    )
    base = None
    if history.base and history.base.startswith(ORIGIN_REFS):
        base = decode_text(git(runner, repository, "rev-parse", "--verify", f"{history.base}^{{commit}}").stdout)
        if not OBJECT_ID.fullmatch(base):
            raise AuditError("publication-proof-failed")
    return SizePolicy(runner, repository, object_format, allowed, base)


def read_bounded(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(MAX_BEAD_DISCOVERY_BYTES)
    except OSError:
        return b""


def bead_prefixes(runner: BoundedRunner, repository: Path) -> tuple[tuple[str, ...], str]:
    """Known Beads prefixes from clone-local configuration, the environment, and
    the repository's own Beads store. Prefixes only widen the detector."""
    found: list[str] = []

    def add(value: str | bytes) -> None:
        text = value.decode(errors="replace") if isinstance(value, bytes) else value
        text = text.strip().lower()
        if BEAD_PREFIX.fullmatch(text) and text not in found and len(found) < MAX_BEAD_PREFIXES:
            found.append(text)

    configured = git(
        runner,
        repository,
        "config",
        "--local",
        "--no-includes",
        "--get-all",
        "artifactHygiene.beadPrefixes",
        allowed_returncodes=(0, 1),
    )
    for line in decode_text(configured.stdout).splitlines():
        for part in line.split(","):
            add(part)
    for part in os.environ.get("ARTIFACT_HYGIENE_BEAD_PREFIXES", "").split(","):
        add(part)
    source = "configured" if found else "generic"
    store = repository / ".beads"
    for match in BEAD_CONFIG_PREFIX.finditer(read_bounded(store / "config.yaml")):
        add(match.group(1))
    for match in BEAD_JSONL_ID.finditer(read_bounded(store / "issues.jsonl")):
        add(match.group(1))
    if found and source == "generic":
        source = "repository"
    return tuple(found), source


def custom_detector_capability_probe(
    deadline: float, detectors: tuple[CustomDetector, ...] = DEFAULT_DETECTORS
) -> bool:
    identifiers = {detector.detector for detector in detectors}
    if not CUSTOM_DETECTOR_IDS - OPTIONAL_DETECTOR_IDS <= identifiers <= CUSTOM_DETECTOR_IDS:
        return False
    for detector in detectors:
        if monotonic() >= deadline or detector.pattern.search(detector.canary) is None:
            return False
    return True


def custom_detector_coverage(
    deadline: float, detectors: tuple[CustomDetector, ...] = DEFAULT_DETECTORS
) -> Coverage:
    coverage = Coverage("custom-detectors", records=len(detectors))
    if not custom_detector_capability_probe(deadline, detectors):
        coverage.partial("custom-detector-unavailable")
    return coverage


def reject_json_constant(value: str) -> Any:
    raise ValueError(f"invalid JSON constant: {value}")


def strict_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    record: dict[str, Any] = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate JSON key: {key}")
        record[key] = value
    return record


def beads_attribution_email_spans(data: bytes) -> frozenset[tuple[int, int]]:
    spans: set[tuple[int, int]] = set()
    offset = 0
    for raw_line in data.splitlines(keepends=True):
        line = raw_line.rstrip(b"\r\n")
        try:
            record = json.loads(
                line,
                object_pairs_hook=strict_json_object,
                parse_constant=reject_json_constant,
            )
        except (ValueError, UnicodeDecodeError):
            offset += len(raw_line)
            continue
        if not isinstance(record, dict):
            offset += len(raw_line)
            continue
        for attribution_field in BEADS_ATTRIBUTION_FIELDS:
            value = record.get(attribution_field)
            if not isinstance(value, str):
                continue
            value_bytes = value.encode()
            literal = b'"' + value_bytes + b'"'
            if line.count(literal) != 1:
                continue
            value_start = line.index(literal) + 1
            spans.add((offset + value_start, offset + value_start + len(value_bytes)))
        offset += len(raw_line)
    return frozenset(spans)


def is_sealed_envelope(value: bytes) -> bool:
    """Shape of kubeseal's hybrid format: a 2-byte key length, the RSA-wrapped session
    key, then AES-GCM ciphertext. This cannot prove that the value is encrypted."""
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        return False
    key_bytes = int.from_bytes(raw[:2], "big")
    return (
        base64.b64encode(raw) == value
        and key_bytes in SEALED_RSA_KEY_BYTES
        and len(raw) >= 2 + key_bytes + SEALED_GCM_TAG_BYTES
    )


def sealed_document_spans(lines: list[bytes], first_line: int) -> dict[int, tuple[int, int]]:
    """Sealed values of one YAML document, or nothing unless every line is understood.

    Only plain nested block mappings with single-line or block scalars are read. Anything
    else, including duplicate keys, could change what a value belongs to."""
    spans: dict[int, tuple[int, int]] = {}
    top_level: dict[bytes, bytes] = {}
    mappings: list[tuple[int, tuple[bytes, ...], set[bytes]]] = [(0, (), set())]
    parent: tuple[bytes, ...] | None = None  # last key without a value; it may open a mapping
    scalar_indent: int | None = None  # indent of the key that owns the open block scalar
    content_indent = 0
    content_started = False
    for number, line in enumerate(lines, first_line):
        text = line.lstrip(b" ")
        indent = len(line) - len(text)
        if scalar_indent is not None:
            if not text:
                if not content_started:
                    content_indent = max(content_indent, indent)
                continue
            if indent > scalar_indent:
                if indent < content_indent:
                    return {}
                if not content_started:
                    content_indent, content_started = indent, True
                continue
            scalar_indent = None
        if not text or text.startswith(b"#"):
            continue
        entry = YAML_ENTRY.fullmatch(line)
        if entry is None:
            return {}
        if indent > mappings[-1][0]:
            if parent is None:
                return {}
            mappings.append((indent, parent, set()))
        while indent < mappings[-1][0]:
            mappings.pop()
        mapping_indent, prefix, keys = mappings[-1]
        if indent != mapping_indent or entry["key"] in keys:
            return {}
        keys.add(entry["key"])
        path = (*prefix, entry["key"])
        value = entry["value"]
        parent = path if value is None else None
        if value is None:
            continue
        if value[:1] in (b"|", b">"):
            scalar_indent, content_indent, content_started = indent, 0, False
            continue
        start, end = entry.span("value")
        if value[:1] in (b'"', b"'"):
            start, end = start + 1, end - 1
        if len(path) == 1:
            top_level[path[0]] = line[start:end]
        elif path[:-1] == (b"spec", b"encryptedData") and is_sealed_envelope(line[start:end]):
            spans[number] = (start, end)
    if (top_level.get(b"apiVersion"), top_level.get(b"kind")) != (
        b"bitnami.com/v1alpha1", b"SealedSecret"
    ):
        return {}
    return spans


def sealed_value_spans(data: bytes) -> dict[int, tuple[int, int]]:
    """Byte span of each SealedSecret ciphertext value by 1-based line."""
    if b"SealedSecret" not in data:
        return {}
    try:
        if YAML_AMBIGUOUS_TEXT.search(data.decode("utf-8")):
            return {}
    except UnicodeDecodeError:
        return {}
    lines = [line.removesuffix(b"\r") for line in data.split(b"\n")]
    spans: dict[int, tuple[int, int]] = {}
    start, readable = 0, True
    for index, line in enumerate([*lines, b"---"]):
        if YAML_DOCUMENT_MARKER.match(line):
            if readable:
                spans.update(sealed_document_spans(lines[start:index], start + 1))
            start, readable = index + 1, YAML_BARE_MARKER.fullmatch(line) is not None
    return spans


def workflow_action_email_spans(
    data: bytes, path: str, deadline: float,
) -> tuple[tuple[int, int], ...] | None:
    """Return ordered reference spans, or None when recognition exceeds the deadline."""
    if not path.startswith(".github/workflows/"):
        return ()
    name = path.removeprefix(".github/workflows/")
    if not name or "/" in name or not name.endswith((".yml", ".yaml")):
        return ()

    spans: list[tuple[int, int]] = []
    offset = 0
    for raw_line in data.split(b"\n"):
        if monotonic() >= deadline:
            return None
        line = raw_line[:-1] if raw_line.endswith(b"\r") else raw_line
        match = WORKFLOW_ACTION_LINE.fullmatch(line)
        if match is None:
            offset += len(raw_line) + 1
            continue

        value = match.group("value")
        value_start = match.start("value")
        if not value:
            offset += len(raw_line) + 1
            continue
        quote = value[:1] if value[:1] in {b"'", b'"'} else b""
        if quote:
            close = value.find(quote, 1)
            if close < 0:
                offset += len(raw_line) + 1
                continue
            reference = value[1:close]
            suffix = value[close + 1 :]
            value_start += 1
        else:
            reference = value
            suffix = b""
            for index, byte in enumerate(value[:513]):
                if byte in b" \t":
                    reference = value[:index]
                    suffix = value[index:]
                    break

        if len(reference) > 512 or (suffix and re.fullmatch(rb"[ \t]+(?:#.*)?", suffix) is None):
            offset += len(raw_line) + 1
            continue
        segments = reference.split(b"/")
        if any(segment in {b".", b".."} for segment in segments):
            offset += len(raw_line) + 1
            continue
        if WORKFLOW_ACTION_REFERENCE.fullmatch(reference) is not None:
            # The email local-part pattern includes a leading single quote, not a double quote.
            start = offset + value_start - (1 if quote == b"'" else 0)
            spans.append((start, offset + value_start + len(reference)))
        offset += len(raw_line) + 1
    return tuple(spans)


def npm_url_path_spec(data: bytes, match: re.Match[bytes]) -> bool:
    at = data.rfind(b"@", match.start(), match.end())
    if match.start() > 0 and data[match.start() - 1:match.start()] == b"@":
        start = match.start() - 1
    else:
        slash = data.rfind(b"/", max(match.start(), at - 512), at)
        if slash < 0:
            return False
        start = slash + 1
    if start == 0 or data[start - 1:start] != b"/" or at - start >= 512:
        return False
    boundary = NPM_PATH_END.search(data, at + 1, start + 513)
    end = boundary.start() if boundary else len(data)
    if end - start > 512 or match.end() > end:
        return False
    if not NPM_EXACT_VERSION.fullmatch(data[start:end]):
        return False

    # A bounded token prefix keeps query/fragment values and malformed scopes reportable.
    window_start = max(0, start - 512)
    prefix_start = window_start
    for delimiter in NPM_PATH_CONTEXT_BOUNDARY.finditer(data, window_start, start):
        prefix_start = delimiter.end()
    if window_start > 0 and prefix_start == window_start:
        return False
    prefix = data[prefix_start:start]
    return not any(marker in prefix for marker in (b"?", b"#", b"@"))


def detect_non_secret(
    data: bytes,
    *,
    source: str,
    path: str,
    deadline: float,
    coverage: Coverage,
    commit: str | None = None,
    field_name: str | None = None,
    allowed_categories: frozenset[str] = frozenset(),
    detectors: tuple[CustomDetector, ...] = DEFAULT_DETECTORS,
    origin: ContentOrigin | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if monotonic() >= deadline:
        coverage.limited("deadline-exceeded")
        return results
    audit_self = AUDIT_SELF_PATH in "/" + path
    beads_email_spans = (
        beads_attribution_email_spans(data)
        if path == ".beads/issues.jsonl"
        else frozenset()
    )
    action_email_spans = (
        workflow_action_email_spans(data, path, deadline)
        if source == "branch-history" else ()
    )
    if action_email_spans is None:
        coverage.limited("deadline-exceeded")
        return results

    def append_matches(detector: CustomDetector) -> bool:
        if detector.category in allowed_categories or audit_self:
            return True
        if detector.category in HISTORY_ONLY_CATEGORIES and source != "branch-history":
            return True
        if (
            PurePosixPath(path).name in DEPENDENCY_LOCKFILES
            and detector.category in {"bead-reference", "personal-data"}
        ):
            return True
        npm_tokens = (
            NPM_CODE_TOKEN.finditer(data) if detector.detector == "pii.email" else iter(())
        )
        npm_token = None
        action_index = 0
        line = 1
        cursor = 0
        for match in detector.pattern.finditer(data):
            if monotonic() >= deadline:
                coverage.limited("deadline-exceeded")
                return False
            line_start = data.rfind(b"\n", 0, match.start()) + 1
            line_end = data.find(b"\n", match.end())
            if line_end < 0:
                line_end = len(data)
            if (
                detector.category == "personal-data"
                and EXPECTED_IDENTITY_TRAILER.match(data[line_start:line_end])
            ):
                continue
            if detector.detector == "pii.email":
                if match.span() in beads_email_spans:
                    continue
                if data[match.end() : match.end() + 1] == b":":
                    continue
                if match.group(0).startswith(b"//") and data[match.start() - 1 : match.start()] == b":":
                    continue
                domain = match.group(0).lower().rsplit(b"@", 1)[-1]
                # Keep ambiguous email-like prereleases, even inside scoped specs.
                if domain.rsplit(b".", 1)[-1][:1] in b"0123456789":
                    while action_index < len(action_email_spans) and action_email_spans[action_index][1] <= match.start():
                        if monotonic() >= deadline:
                            coverage.limited("deadline-exceeded")
                            return False
                        action_index += 1
                    if action_index < len(action_email_spans):
                        action_start, action_end = action_email_spans[action_index]
                        if action_start <= match.start() and match.end() <= action_end:
                            continue
                    while npm_token is None or npm_token.end() <= match.start():
                        if monotonic() >= deadline:
                            coverage.limited("deadline-exceeded")
                            return False
                        npm_token = next(npm_tokens, None)
                        if npm_token is None:
                            break
                    if (
                        npm_token is not None
                        and npm_token.start() <= match.start()
                        and match.end() < npm_token.end()
                        and NPM_EXACT_VERSION.fullmatch(npm_token.group(1))
                    ):
                        continue
                    if npm_url_path_spec(data, match):
                        continue
                if domain in PLACEHOLDER_EMAIL_DOMAINS or domain.endswith(
                    PLACEHOLDER_EMAIL_SUFFIXES
                ):
                    continue
            if len(results) >= MAX_CUSTOM_FINDINGS_PER_RECORD:
                coverage.limited("custom-finding-limit")
                return False
            line += data.count(b"\n", cursor, match.start())
            cursor = match.start()
            file_line, published = origin.locate(line) if origin is not None else (line, False)
            results.append(
                finding(
                    category=detector.category,
                    detector=detector.detector,
                    severity=detector.severity,
                    confidence=detector.confidence,
                    source=source,
                    path=path,
                    line=file_line,
                    commit=commit,
                    field_name=field_name,
                    publication="already-published" if published else None,
                )
            )
        if monotonic() >= deadline:
            coverage.limited("deadline-exceeded")
            return False
        return True

    for detector in detectors:
        if not append_matches(detector):
            return results
    if PurePosixPath(path).name in SUPPRESSION_FILES:
        if len(results) >= MAX_CUSTOM_FINDINGS_PER_RECORD:
            coverage.limited("custom-finding-limit")
            return results
        results.append(
            finding(
                category="suppression-attempt",
                detector="scanner.repository-control",
                severity="info",
                confidence="high",
                source=source,
                path=path,
                commit=commit,
                field_name=field_name,
            )
        )
    return results


def published_tips(runner: BoundedRunner, repository: Path) -> list[str]:
    """Commits named by origin remote-tracking refs. Symbolic refs are skipped: a
    remote-tracking target is listed in its own right, and a local one proves nothing."""
    output = git(
        runner,
        repository,
        "for-each-ref",
        "--format=%(objecttype) %(objectname) %(symref)",
        ORIGIN_REFS,
    ).stdout
    tips: list[str] = []
    for line in filter(None, decode_text(output).split("\n")):
        kind, _, rest = line.partition(" ")
        object_id, _, symbolic_target = rest.partition(" ")
        if not OBJECT_ID.fullmatch(object_id):
            raise AuditError("git-invalid-output")
        if kind == "commit" and not symbolic_target:
            tips.append(object_id)
    return list(dict.fromkeys(tips))


def resolve_history_range(
    runner: BoundedRunner, repository: Path, coverage: Coverage
) -> list[str] | None:
    """Revisions selecting commits not yet pushed to origin, or None without a HEAD."""
    head_result = git(
        runner,
        repository,
        "rev-parse",
        "--verify",
        "HEAD",
        allowed_returncodes=(0, 1, 128),
    )
    head = decode_text(head_result.stdout)
    if not OBJECT_ID.fullmatch(head):
        coverage.base = "unborn"
        return None

    candidates: list[str] = []
    symbolic = git(
        runner,
        repository,
        "symbolic-ref",
        "--quiet",
        ORIGIN_REFS + "HEAD",
        allowed_returncodes=(0, 1),
    )
    symbolic_ref = safe_ref(decode_text(symbolic.stdout))
    if symbolic_ref and symbolic_ref.startswith(ORIGIN_REFS):
        candidates.append(symbolic_ref)
    candidates.extend(
        [
            ORIGIN_REFS + "main",
            ORIGIN_REFS + "master",
        ]
    )

    base_ref: str | None = None
    for candidate in dict.fromkeys(candidates):
        resolved_ref = decode_text(git(
            runner, repository, "rev-parse", "--symbolic-full-name", candidate,
            allowed_returncodes=(0, 1, 128),
        ).stdout)
        if not resolved_ref.startswith(ORIGIN_REFS):
            continue
        verified = git(
            runner,
            repository,
            "rev-parse",
            "--verify",
            "--quiet",
            f"{candidate}^{{commit}}",
            allowed_returncodes=(0, 1),
        )
        candidate_oid = decode_text(verified.stdout)
        if not OBJECT_ID.fullmatch(candidate_oid):
            continue
        base_ref = candidate
        break

    proof_base = "all-reachable"
    if base_ref is not None:
        merge_base = git(
            runner,
            repository,
            "merge-base",
            base_ref,
            "HEAD",
            allowed_returncodes=(0, 1),
        )
        if OBJECT_ID.fullmatch(decode_text(merge_base.stdout)):
            proof_base = base_ref

    tips = published_tips(runner, repository)
    coverage.base = proof_base
    if tips:
        coverage.excludes = ORIGIN_REFS + "*"
    return [head, *(f"^{tip}" for tip in tips)]


def history_commits(
    runner: BoundedRunner,
    repository: Path,
    revisions: list[str],
    coverage: Coverage,
) -> list[str]:
    result = git(
        runner,
        repository,
        "rev-list",
        "--reverse",
        "--stdin",
        input_bytes="".join(f"{revision}\n" for revision in revisions).encode("ascii"),
    )
    commits = [line for line in decode_text(result.stdout).splitlines() if line]
    if any(not OBJECT_ID.fullmatch(commit) for commit in commits):
        raise AuditError("git-invalid-output")
    if len(commits) > MAX_RECORDS:
        coverage.partial("record-limit")
        commits = commits[:MAX_RECORDS]
    coverage.records = len(commits)
    return commits


def commit_message(
    runner: BoundedRunner,
    repository: Path,
    commit: str,
) -> bytes:
    size = int(decode_text(git(runner, repository, "cat-file", "-s", commit).stdout))
    if size > MAX_FILE_BYTES:
        raise AuditError("history-record-too-large")
    raw_commit = git(runner, repository, "cat-file", "commit", commit).stdout
    if len(raw_commit) != size:
        raise AuditError("history-read-failed")
    parts = raw_commit.split(b"\n\n", 1)
    return parts[1] if len(parts) == 2 else b""


def commit_changes(
    runner: BoundedRunner,
    repository: Path,
    commit: str,
    coverage: Coverage,
) -> list[tuple[str, str, str, str]]:
    output = git(
        runner,
        repository,
        "diff-tree",
        "--root",
        "--no-commit-id",
        "--raw",
        "--no-abbrev",
        "--no-renames",
        "-z",
        "-r",
        "-m",
        commit,
    ).stdout
    records = output.split(b"\0")
    if records[-1] != b"" or len(records) % 2 != 1:
        raise AuditError("history-read-failed")
    changes: list[tuple[str, str, str, str]] = []
    for index in range(0, len(records) - 1, 2):
        metadata = records[index].split()
        if len(metadata) != 5 or not metadata[0].startswith(b":"):
            raise AuditError("history-read-failed")
        _, new_mode, old_id, new_id, _ = metadata
        old, new = old_id.decode("ascii"), new_id.decode("ascii")
        if not OBJECT_ID.fullmatch(old) or not OBJECT_ID.fullmatch(new):
            raise AuditError("history-read-failed")
        decoded = os.fsdecode(records[index + 1])
        path = safe_path(decoded)
        if path is None or path != decoded:
            coverage.partial("unsafe-path")
            continue
        changes.append((path, old, new, new_mode.decode("ascii")))
        if len(changes) >= MAX_RECORDS:
            coverage.partial("record-limit")
            break
    return list(dict.fromkeys(changes))


def commit_patch(
    runner: BoundedRunner,
    repository: Path,
    commit: str,
    path: str,
) -> bytes:
    return git(
        runner,
        repository,
        "--literal-pathspecs",
        "-c",
        "log.showRoot=true",
        "show",
        "--patch",
        "--diff-merges=separate",
        "--no-color",
        "--text",
        "--format=",
        "--no-ext-diff",
        "--no-textconv",
        "--unified=0",
        "--no-renames",
        commit,
        "--",
        path,
    ).stdout


def added_patch_content(patch: bytes) -> tuple[bytes, tuple[int, ...]]:
    """Extract unified hunk additions with their file line numbers; leading pluses
    and embedded CRs are content."""
    added: list[bytes] = []
    file_lines: list[int] = []
    in_hunk = False
    next_line = 0
    for line in io.BytesIO(patch):
        if line.startswith(b"diff --git "):
            in_hunk = False
        elif line.startswith(b"@@"):
            header = HUNK_HEADER.match(line)
            if header is None:
                raise AuditError("history-read-failed")
            in_hunk = True
            next_line = int(header.group(1))
        elif line.startswith((b"diff --cc ", b"diff --combined ")):
            raise AuditError("history-read-failed")
        elif in_hunk:
            if line.startswith(b"+"):
                added.append(line[1:])
                file_lines.append(next_line)
                next_line += 1
            elif line.startswith(b" "):
                next_line += 1
            elif not line.startswith((b"-", b"\\", b"\n")):
                raise AuditError("history-read-failed")
    return b"".join(added), tuple(file_lines)


def history_content(
    runner: BoundedRunner, repository: Path, commit: str,
    changes: list[tuple[str, str, str, str]], coverage: Coverage, size_policy: SizePolicy,
) -> Iterator[tuple[str, str, bytes, tuple[int, ...] | None]]:
    # Group merge-parent changes before generating a combined per-path patch.
    by_path: dict[str, list[tuple[str, str, str]]] = {}
    for path, old, new, mode in changes:
        by_path.setdefault(path, []).append((old, new, mode))
    for path, entries in by_path.items():
        _, new, mode = entries[0]
        if mode not in {"100644", "100755", "120000"}:
            continue
        size = int(decode_text(git(runner, repository, "cat-file", "-s", new).stdout))
        if size > MAX_FILE_BYTES:
            size_policy.record(LargeBlob(new, size), path, coverage, commit)
            continue
        old_large = False
        for old, _, _ in entries:
            if set(old) != {"0"}:
                old_size = int(decode_text(git(runner, repository, "cat-file", "-s", old).stdout))
                old_large |= old_size > MAX_FILE_BYTES
        line_map: tuple[int, ...] | None = None
        if old_large:
            content = git(runner, repository, "cat-file", "blob", new).stdout
            if len(content) != size:
                raise AuditError("history-read-failed")
        else:
            content, line_map = added_patch_content(commit_patch(runner, repository, commit, path))
        if b"\0" not in content:
            yield path, new, content, line_map


def scan_history_records(
    runner: BoundedRunner,
    repository: Path,
    commits: list[str],
    executable: str,
    ignore_path: Path,
    deadline: float,
    environment: dict[str, str],
    coverage: Coverage,
    collector: FindingCollector,
    allowed_categories: frozenset[str],
    size_policy: SizePolicy,
    provenance: LineProvenance,
    detectors: tuple[CustomDetector, ...] = DEFAULT_DETECTORS,
) -> None:
    total_bytes = 0
    path_records = 0
    for commit in commits:
        try:
            message = commit_message(runner, repository, commit)
        except AuditError as error:
            coverage.partial(deadline_error(error, "history-read-failed"))
            break
        except ValueError:
            coverage.partial("history-read-failed")
            break
        if total_bytes + len(message) > MAX_TOTAL_BYTES:
            coverage.partial("byte-limit")
            break
        total_bytes += len(message)
        if not collector.add(
            detect_non_secret(
                message,
                source="branch-history",
                path="[commit-message]",
                deadline=deadline,
                coverage=coverage,
                commit=commit,
                field_name="message",
                allowed_categories=allowed_categories,
                detectors=detectors,
            ),
            coverage,
        ):
            break
        try:
            result = runner.run(
                scanner_arguments(executable, "stdin", ignore_path, deadline),
                cwd=repository,
                input_bytes=message,
                allowed_returncodes=(0, 1),
                environment_overrides=environment,
            )
            if not collector.add(
                parse_scanner_findings(
                    result.stdout,
                    source="branch-history",
                    fallback_path="[commit-message]",
                    fallback_commit=commit,
                    field_name="message",
                ),
                coverage,
            ):
                break
        except AuditError as error:
            coverage.partial(deadline_error(
                error,
                "scanner-invalid-output"
                if error.code == "scanner-invalid-output"
                else "scanner-failed",
            ))
            break

        try:
            changes = commit_changes(runner, repository, commit, coverage)
            path_records += len(changes)
            if path_records > MAX_RECORDS:
                coverage.partial("record-limit")
                break
            contents = history_content(runner, repository, commit, changes, coverage, size_policy)
        except AuditError as error:
            coverage.partial(deadline_error(error, "history-read-failed"))
            break
        while True:
            try:
                path, object_id, patch, line_map = next(contents)
            except StopIteration:
                break
            except AuditError as error:
                coverage.partial(deadline_error(error, "history-read-failed"))
                break
            except ValueError:
                coverage.partial("history-read-failed")
                break
            if total_bytes + len(patch) > MAX_TOTAL_BYTES:
                coverage.partial("byte-limit")
                break
            total_bytes += len(patch)
            origin = ContentOrigin(path, patch, provenance, line_map, object_id)
            if not collector.add(
                detect_non_secret(
                    patch,
                    source="branch-history",
                    path=path,
                    deadline=deadline,
                    coverage=coverage,
                    commit=commit,
                    allowed_categories=allowed_categories,
                    detectors=detectors,
                    origin=origin,
                ),
                coverage,
            ):
                break
            try:
                result = runner.run(
                    scanner_arguments(executable, "stdin", ignore_path, deadline),
                    cwd=repository,
                    input_bytes=patch,
                    allowed_returncodes=(0, 1),
                    environment_overrides=environment,
                )
                if not collector.add(
                    parse_scanner_findings(
                        result.stdout,
                        source="branch-history",
                        fallback_path=path,
                        fallback_commit=commit,
                        origin=origin,
                    ),
                    coverage,
                ):
                    break
            except AuditError as error:
                coverage.partial(deadline_error(
                    error,
                    "scanner-invalid-output"
                    if error.code == "scanner-invalid-output"
                    else "scanner-failed",
                ))
                break
        if any(error != "file-too-large" for error in coverage.errors):
            break
    coverage.bytes = total_bytes


def summarize_findings(
    findings: list[dict[str, Any]], suppressed_count: int = 0, *, truncated: bool = False
) -> dict[str, int | bool]:
    summary = {level: 0 for level in ("critical", "high", "medium", "low", "info")}
    for item in findings:
        summary[item["severity"]] += 1
    summary["suppressed"] = suppressed_count
    summary["truncated"] = truncated
    return summary


def scan(
    repository: Path,
    head: str | None,
    executable: str,
    deadline: float,
) -> tuple[dict[str, Any], int]:
    runner = BoundedRunner(deadline)
    identity = repository_identity(runner, repository)
    allowed_categories, allowed_secret_fingerprints, policy = detector_policy(
        runner, repository
    )
    state_before = repository_state(runner, repository)
    working = Coverage("working-tree")
    history = Coverage("branch-history")
    prefixes, bead_prefix_source = bead_prefixes(runner, repository)
    detectors = active_detectors(build_bead_detectors(prefixes))
    custom_detectors = custom_detector_coverage(deadline, detectors)
    try:
        revisions = resolve_history_range(runner, repository, history)
        commits = history_commits(runner, repository, revisions, history) if revisions else []
    except AuditError as error:
        history.partial(deadline_error(error, "history-read-failed"))
        commits = []
    size_policy = large_blob_policy(runner, repository, history)
    if size_policy.allowed:
        policy += "+allow-large-blobs"
    provenance = LineProvenance(runner, repository, size_policy.base)
    candidates = collect_candidates(runner, repository, working, size_policy)
    collector = FindingCollector(allowed_secret_fingerprints)
    for candidate in candidates:
        if not add_candidate_findings(
            collector,
            detect_non_secret(
                candidate.data,
                source="working-tree",
                path=candidate.path,
                deadline=deadline,
                coverage=working,
                allowed_categories=allowed_categories,
                detectors=detectors,
                origin=ContentOrigin(candidate.path, candidate.data, provenance),
            ),
            candidate,
            working,
            size_policy,
        ):
            break
        if "deadline-exceeded" in working.errors:
            break

    scanner_version_value = scanner_version(runner, repository, executable)
    with tempfile.TemporaryDirectory(
        prefix="artifact-hygiene-", dir=safe_temp_parent(repository)
    ) as temporary:
        temporary_root = Path(temporary)
        temporary_root.chmod(0o700)
        ignore_path = temporary_root / ".gitleaksignore"
        ignore_path.write_text("", encoding="utf-8")
        ignore_path.chmod(0o600)
        scanner_environment = {
            "TMPDIR": str(temporary_root),
            "TMP": str(temporary_root),
            "TEMP": str(temporary_root),
        }

        scanner_ready = (
            scanner_version_value is not None
            and GITLEAKS_CONFIG.is_file()
            and scanner_capability_probe(
                runner,
                repository,
                executable,
                ignore_path,
                deadline,
                scanner_environment,
            )
        )
        if not scanner_ready:
            working.partial("scanner-unavailable")
            history.partial("scanner-unavailable")
        else:
            for candidate in candidates:
                try:
                    result = runner.run(
                        scanner_arguments(
                            executable, "stdin", ignore_path, deadline
                        ),
                        cwd=repository,
                        input_bytes=candidate.data,
                        allowed_returncodes=(0, 1),
                        environment_overrides=scanner_environment,
                    )
                    if not add_candidate_findings(
                        collector,
                        parse_scanner_findings(
                            result.stdout,
                            source="working-tree",
                            fallback_path=candidate.path,
                            origin=ContentOrigin(candidate.path, candidate.data, provenance),
                        ),
                        candidate,
                        working,
                        size_policy,
                    ):
                        break
                except AuditError as error:
                    working.partial(deadline_error(
                        error,
                        "scanner-invalid-output"
                        if error.code == "scanner-invalid-output"
                        else "scanner-failed",
                    ))
                    break

            if commits:
                scan_history_records(
                    runner,
                    repository,
                    commits,
                    executable,
                    ignore_path,
                    deadline,
                    scanner_environment,
                    history,
                    collector,
                    allowed_categories,
                    size_policy,
                    provenance,
                    detectors,
                )

    try:
        if repository_state(runner, repository) != state_before:
            working.partial("repository-changed")
            history.partial("repository-changed")
    except AuditError as error:
        code = deadline_error(error, "state-recheck-failed")
        working.partial(code)
        history.partial(code)

    ordered_findings = sorted(
        collector.items,
        key=lambda item: (
            item["location"]["source"],
            item["location"]["path"],
            item["location"]["line"] or 0,
            item["detector"],
        ),
    )
    coverages = [working, history, custom_detectors]
    complete = all(item.status == "complete" for item in coverages)
    status = "complete" if complete else "partial"
    for item in ordered_findings:
        item["policy"]["grade"] = finding_grade(item)
    verdict = graded_verdict(ordered_findings, status)
    payload = {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "status": status,
        "verdict": verdict,
        "target": {
            "repository": identity,
            "head": head,
            "policy": policy,
            "beadPrefixSource": bead_prefix_source,
        },
        "provenance": {
            "helperVersion": HELPER_VERSION,
            "secretScanner": {
                "name": "gitleaks",
                "version": scanner_version_value,
                "configSha256": "sha256:"
                + hashlib.sha256(GITLEAKS_CONFIG.read_bytes()).hexdigest()
                if GITLEAKS_CONFIG.is_file()
                else None,
            },
        },
        "coverage": [item.as_dict() for item in coverages],
        "sizeDecisions": size_policy.decisions,
        "findings": ordered_findings,
        "suppressed": sorted(
            collector.suppressed,
            key=lambda item: (
                item["location"]["source"],
                item["location"]["path"],
                item["location"]["line"] or 0,
                item["detector"],
            ),
        ),
        "sealedCiphertext": collector.sealed_report(),
        "summary": summarize_findings(
            ordered_findings,
            suppressed_count=len(collector.suppressed),
            truncated=any(
                "deadline-exceeded" in coverage.errors for coverage in coverages
            ),
        ),
    }
    return payload, 0 if complete else 2


def failed_payload(code: str) -> dict[str, Any]:
    deadline = code == "deadline-exceeded"
    coverage_sources = (
        ("working-tree", "branch-history", "custom-detectors")
        if deadline else ("repository",)
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "status": "partial" if deadline else "failed",
        "verdict": "block",
        "target": {
            "repository": "unavailable", "head": None, "policy": "defaults",
        },
        "provenance": {
            "helperVersion": HELPER_VERSION,
            "secretScanner": {"name": "gitleaks", "version": None, "configSha256": None},
        },
        "coverage": [
            {
                "source": source,
                "status": "partial" if deadline else "failed",
                "records": 0,
                "bytes": 0,
                "limits": [],
                "errors": [code],
            }
            for source in coverage_sources
        ],
        "sizeDecisions": [],
        "findings": [],
        "suppressed": [],
        "sealedCiphertext": [],
        "summary": {
            "critical": 0,
            "high": 0,
            "medium": 0,
            "low": 0,
            "info": 0,
            "suppressed": 0,
            "truncated": code == "deadline-exceeded",
        },
    }


def serialize_payload(payload: dict[str, Any], pretty: bool) -> str:
    return json.dumps(
        payload,
        indent=2 if pretty else None,
        sort_keys=True,
        separators=None if pretty else (",", ":"),
    )


def render_payload(
    payload: dict[str, Any], pretty: bool
) -> tuple[str, int | None]:
    rendered = serialize_payload(payload, pretty)
    if len(rendered.encode("utf-8")) + 1 <= MAX_REPORT_OUTPUT_BYTES:
        return rendered, None

    for entry in payload["coverage"]:
        entry["status"] = "partial"
        for field_name in ("limits", "errors"):
            if "report-output-limit" not in entry[field_name]:
                entry[field_name].append("report-output-limit")
    payload["status"] = "partial"
    payload["verdict"] = "block"
    original_findings = payload["findings"]
    best_count: int | None = None
    low = 0
    high = len(original_findings)
    while low <= high:
        count = (low + high) // 2
        payload["findings"] = original_findings[:count]
        payload["summary"] = summarize_findings(
            payload["findings"], len(payload["suppressed"]), truncated=True
        )
        candidate = serialize_payload(payload, pretty)
        if len(candidate.encode("utf-8")) + 1 <= MAX_REPORT_OUTPUT_BYTES:
            best_count = count
            low = count + 1
        else:
            high = count - 1

    if best_count is None:
        failed = serialize_payload(failed_payload("report-output-limit"), pretty)
        return failed, 3
    payload["findings"] = original_findings[:best_count]
    payload["summary"] = summarize_findings(
        payload["findings"], len(payload["suppressed"]), truncated=True
    )
    return serialize_payload(payload, pretty), 2


def interrupted(_signum: int, _frame: Any) -> None:
    raise AuditError("interrupted")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the local read-only artifact-hygiene proof of concept."
    )
    parser.add_argument("repository", nargs="?", default=".")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--pretty", action="store_true")
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    if not 1 <= arguments.timeout <= 600:
        payload = failed_payload("invalid-timeout")
        exit_code = 3
    else:
        deadline = monotonic() + arguments.timeout
        initial_runner = BoundedRunner(deadline)
        handled_signals = [signal.SIGINT, signal.SIGTERM]
        previous_handlers = {
            handled_signal: signal.getsignal(handled_signal)
            for handled_signal in handled_signals
        }
        for handled_signal in handled_signals:
            signal.signal(handled_signal, interrupted)
        try:
            repository, head = resolve_repository(
                initial_runner, Path(arguments.repository).resolve()
            )
            scanner = resolve_executable("gitleaks", repository)
            payload, exit_code = scan(
                repository,
                head,
                scanner or "__artifact_hygiene_missing_gitleaks__",
                deadline,
            )
        except AuditError as error:
            code = deadline_error(error, error.code)
            payload = failed_payload(code)
            exit_code = 2 if code == "deadline-exceeded" else 3
        except Exception:
            payload = failed_payload("internal-error")
            exit_code = 3
        finally:
            for handled_signal, previous_handler in previous_handlers.items():
                signal.signal(handled_signal, previous_handler)
    rendered, output_exit_code = render_payload(payload, arguments.pretty)
    if output_exit_code is not None:
        exit_code = max(exit_code, output_exit_code)
    sys.stdout.write(rendered + "\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
