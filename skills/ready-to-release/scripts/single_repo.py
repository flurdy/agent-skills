"""Strict single-repo release declaration and evidence rendering. Python 3.10+, standard library only.

Shared by release-gates (collection, evaluation, setup check) and release-ci (checkout resolution),
so one parser decides what a declaration means.
"""
import json
import re
from pathlib import PurePosixPath


SERVICE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
COMMAND = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
MUTABLE_TAGS = {"latest"}
MAX_ITEMS = 16
DIGEST_HEADER = "service|unpushed|uncommitted|ci|ciBranch|gitBranch|head|deploy|tag|age|ciRevision|ciExpectedRevision"
CHECKOUT_HEADER = "service|root|headSha"
CI_HEADER = "service|status|ref|revision|expectedRevision|url|reason"
CI_STATUSES = {"success", "failed", "running", "error", "unknown"}


def _value(raw):
    """Split a field value from an optional trailing comment; JSON arrays are decoded exactly."""
    raw = raw.strip()
    if raw.startswith("["):
        value, end = json.JSONDecoder().raw_decode(raw)
        rest = raw[end:].strip()
        if rest and not rest.startswith("#"):
            raise ValueError("unexpected text after a single_repo list")
        return value
    plain = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
    if not plain or plain.startswith("#"):
        raise ValueError("single_repo fields need a value")
    return plain


def _strings(value, field, pattern=None):
    if (not isinstance(value, list) or not 1 <= len(value) <= MAX_ITEMS
            or any(not isinstance(item, str) or not item or re.search(r"[\x00-\x1f]", item) for item in value)):
        raise ValueError(f"single_repo.{field} must be a JSON list of 1-{MAX_ITEMS} non-empty strings")
    if pattern and any(not pattern.fullmatch(item) for item in value):
        raise ValueError(f"single_repo.{field} contains an invalid command name")
    return value


def parse_declaration(text):
    """Return None when undeclared, else {service, status_command, requires}; raise ValueError when malformed."""
    fields = {}
    found = current = False
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw.startswith((" ", "\t")):
            key, separator, rest = raw.partition(":")
            current = key.strip().strip("\"'") == "single_repo"
            if current:
                if key.strip() != "single_repo":
                    raise ValueError("single_repo key must be unquoted")
                if found:
                    raise ValueError("duplicate single_repo section")
                if not separator or re.split(r"\s+#", rest, maxsplit=1)[0].strip():
                    raise ValueError("single_repo requires a block map")
                found = True
            continue
        if not current:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if "\t" in raw[:len(raw) - len(raw.lstrip())] or indent != 2:
            raise ValueError("single_repo fields use two-space indentation and no nesting")
        key, separator, rest = raw.strip().partition(":")
        if not separator or key not in {"service", "status_command", "requires"}:
            raise ValueError(f"unsupported single_repo field {key!r}")
        if key in fields:
            raise ValueError(f"duplicate single_repo.{key}")
        fields[key] = _value(rest)
    if not found:
        return None
    service = fields.get("service")
    if not isinstance(service, str) or not SERVICE.fullmatch(service):
        raise ValueError("single_repo.service must be a plain service name")
    command = fields.get("status_command")
    if command is not None:
        command = _strings(command, "status_command")
        path = PurePosixPath(command[0])
        if path.is_absolute() or ".." in path.parts or command[0].startswith("~"):
            raise ValueError("single_repo.status_command must start with a path inside the repository")
    requires = _strings(fields["requires"], "requires", COMMAND) if "requires" in fields else []
    return {"service": service, "status_command": command, "requires": requires}


def image_tag(image):
    """Immutable version tag of an image reference; mutable, untagged or digest-only references are unknown."""
    name = image.split("@", 1)[0]
    last = name.rsplit("/", 1)[-1]
    if ":" not in last:
        return "-"
    tag = last.split(":", 1)[1]
    return tag if TOKEN.fullmatch(tag) and tag not in MUTABLE_TAGS else "-"


def status_evidence(text):
    """Map status JSON {image, desired, ready, settled[, context]} to digest (deploy, tag, context)."""
    try:
        status = json.loads(text)
    except ValueError:
        return "unknown", "-", "-"
    if not isinstance(status, dict):
        return "unknown", "-", "-"
    desired, ready, settled = status.get("desired"), status.get("ready"), status.get("settled")
    counts = all(type(value) is int and value >= 0 for value in (desired, ready))
    if not counts or type(settled) is not bool or desired == 0:
        deploy = "unknown"
    elif settled and ready == desired:
        deploy = f"{ready}/{desired}"
    elif not settled:
        deploy = "rolling"
    else:
        deploy = "unknown"
    image = status.get("image")
    tag = image_tag(image) if isinstance(image, str) else "-"
    if tag == "-" and deploy != "rolling":
        deploy = "unknown"
    context = status.get("context")
    return deploy, tag, context if isinstance(context, str) and TOKEN.fullmatch(context) else "-"


def ci_evidence(text, service):
    """Read one service's row from release-ci output; anything malformed is unavailable/unknown."""
    unknown = ("none", "unavailable", "unknown", "-", "-", "-")
    source, rows, section = {}, [], None
    for line in text.splitlines():
        if line in {"---SOURCE---", "---CI---"}:
            section = line
        elif section == "---SOURCE---" and "=" in line:
            key, _, value = line.partition("=")
            source[key] = value
        elif section == "---CI---" and line:
            rows.append(line)
    if not rows or rows[0] != CI_HEADER or source.get("availability") not in {"available", "partial", "unavailable"}:
        return unknown
    for line in rows[1:]:
        fields = line.split("|")
        if len(fields) == 7 and fields[0] == service and fields[1] in CI_STATUSES:
            provider = source.get("provider", "none")
            return (provider if TOKEN.fullmatch(provider) else "none", source["availability"],
                    fields[1], fields[2] or "-", fields[3] or "-", fields[4] or "-")
    return unknown


def _field(value):
    text = str(value)
    if not text or "|" in text or re.search(r"[\x00-\x1f]", text):
        return "-"
    return text


def render_digest(meta, row, checkout):
    """Render the standard digest plus a ---CHECKOUT--- section carrying the canonical root and full head."""
    lines = ["---META---", *(f"{key}={_field(value)}" for key, value in meta.items()), "---SERVICES---", DIGEST_HEADER,
             "|".join(_field(row[name]) for name in DIGEST_HEADER.split("|"))]
    if checkout:
        lines += ["---CHECKOUT---", CHECKOUT_HEADER, "|".join(_field(value) for value in checkout)]
    return "\n".join(lines) + "\n"


def parse_checkouts(lines):
    """Parse ---CHECKOUT--- rows: service -> (absolute root, full head SHA)."""
    if not lines:
        return {}
    if lines[0] != CHECKOUT_HEADER:
        raise ValueError("malformed checkout header")
    result = {}
    for line in lines[1:]:
        fields = line.split("|")
        if (len(fields) != 3 or not SERVICE.fullmatch(fields[0]) or fields[0] in result
                or not fields[1].startswith("/") or not SHA.fullmatch(fields[2])):
            raise ValueError("malformed checkout row")
        result[fields[0]] = {"checkout": fields[1], "headSha": fields[2]}
    return result
