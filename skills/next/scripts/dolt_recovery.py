"""Read-only eligibility of a stopped, bd-owned local Dolt server for attended recovery.

Checks files, environment names, loopback TCP and bd's read-only version output.
Never starts a server. Anything unrecognised or unproven makes the store ineligible.
Reasons name keys and paths, never configuration values."""

from __future__ import annotations

import json
import os
import re
import shlex
import socket
import subprocess
from pathlib import Path
from typing import Any, Mapping

START_ARGV = ["bd", "--sandbox", "dolt", "start"]
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
ROUTE_ENV_NAMES = {"BEADS_DIR", "BEADS_DB", "BD_DB"}
ROUTE_ENV_PREFIXES = ("BEADS_DOLT_", "BD_DOLT_", "BEADS_PROXIED_")
NEUTRAL_ENV_NAMES = {"BEADS_DOLT_READY_TIMEOUT"}
NEUTRAL_DOLT_SETTINGS = {"log_level", "log_format"}
GO_TRUE_VALUES = {"1", "t", "T", "true", "TRUE", "True"}
SETTING = re.compile(r"^(\s*)([A-Za-z0-9_.-]+):\s*(.*?)\s*$")
DOLT_WORD = re.compile(r"\bdolt\b", re.IGNORECASE)


def start_command(directory: str) -> str:
    return f"cd {shlex.quote(directory)} && {shlex.join(START_ARGV)}"


def bd_version() -> str | None:
    try:
        result = subprocess.run(["bd", "version", "--json", "--readonly"], capture_output=True,
                                text=True, timeout=5, check=True)
        version = json.loads(result.stdout).get("version")
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return None
    if isinstance(version, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        return version
    return None


def assess(directory: Path | str, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    environ = os.environ if environ is None else environ
    home = Path(environ.get("HOME") or Path.home())
    root = Path(directory).resolve()
    reasons: list[str] = []
    port = check_store(root, reasons)
    check_environment(environ, reasons)
    check_bd_config(root, environ, home, reasons)
    if not reasons and port is not None:
        check_stopped(root / ".beads", port, reasons)
    version = None
    if not reasons:
        version = bd_version()
        if not version or not (version.startswith("1.3.") or version == "1.4.1"):
            reasons.append(f"bd {version or 'version unknown'} has uncharacterized `dolt start` "
                           "semantics (expected 1.3.x or 1.4.1)")
    return {"eligible": not reasons, "reasons": reasons, "directory": str(root), "port": port,
            "bd_version": version}


def check_store(root: Path, reasons: list[str]) -> int | None:
    beads = root / ".beads"
    if not (root / ".git").is_dir():
        reasons.append("not a primary Git checkout")
    if beads.is_symlink() or not beads.is_dir():
        reasons.append(".beads is not a regular directory")
        return None
    for name in ("redirect", ".env"):
        if os.path.lexists(beads / name):
            reasons.append(f".beads/{name} overrides store routing")
    check_metadata(beads / "metadata.json", reasons)
    dolt = beads / "dolt"
    if dolt.is_symlink() or not (dolt / ".dolt").is_dir():
        reasons.append("no existing repo-local .beads/dolt storage")
    if not (beads / "dolt-server.pid").is_file():
        reasons.append("no bd PID record; server ownership unproven")
    port = read_integer(beads / "dolt-server.port")
    if port is None:
        reasons.append("no bd port record (.beads/dolt-server.port)")
    listener = dolt_listener(dolt / "config.yaml", reasons)
    if listener is not None:
        host, pinned = listener
        if host is not None and host not in LOOPBACK_HOSTS:
            reasons.append("Dolt listener host is not loopback")
        if pinned is not None and pinned != port:
            reasons.append("Dolt listener port differs from bd's port record")
    return port


def check_metadata(path: Path, reasons: list[str]) -> None:
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reasons.append("unreadable .beads/metadata.json")
        return
    if not isinstance(metadata, dict):
        reasons.append("unreadable .beads/metadata.json")
        return
    if metadata.get("backend", "dolt") != "dolt":
        reasons.append("not a Dolt backend")
    if metadata.get("dolt_mode") != "server":
        reasons.append("not a dolt_mode: server store")
    pinned = sorted(key for key, value in metadata.items()
                    if value and (key.startswith("dolt_server_") or key == "dolt_data_dir"))
    if pinned:
        reasons.append(f"metadata.json pins {', '.join(pinned)}")


def dolt_listener(path: Path, reasons: list[str]) -> tuple[str | None, int | None] | None:
    """Accept only listener host/port plus scalar log settings in a Dolt server config."""
    if not path.exists():
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        reasons.append("unreadable .beads/dolt/config.yaml")
        return None
    host = port = section = None
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = SETTING.match(line.split(" #", 1)[0])
        if match is None:
            reasons.append(f"unparsed line {number} in .beads/dolt/config.yaml")
            return None
        indent, key, value = match.groups()
        value = value.strip("'\"")
        if not indent:
            section = key
            if key in NEUTRAL_DOLT_SETTINGS and value:
                continue
            if key != "listener" or value:
                reasons.append(f"unrecognised Dolt server setting: {key}")
                return None
        elif section == "listener" and key == "host":
            host = value
        elif section == "listener" and key == "port" and value.isdigit():
            port = int(value)
        else:
            reasons.append(f"unrecognised Dolt listener setting: {key}")
            return None
    return host, port


def check_environment(environ: Mapping[str, str], reasons: list[str]) -> None:
    overrides = []
    for name, value in environ.items():
        if not value or name in NEUTRAL_ENV_NAMES:
            continue
        if name == "BEADS_DOLT_AUTO_START":
            if value.strip() not in GO_TRUE_VALUES:
                reasons.append("BEADS_DOLT_AUTO_START is not explicitly true")
        elif name in ROUTE_ENV_NAMES or name.startswith(ROUTE_ENV_PREFIXES):
            overrides.append(name)
    if overrides:
        reasons.append(f"environment overrides store routing: {', '.join(sorted(overrides))}")


def check_bd_config(root: Path, environ: Mapping[str, str], home: Path, reasons: list[str]) -> None:
    """bd YAML is not parsed: any active `dolt` mention in a bd config file refuses recovery."""
    config_home = Path(environ.get("XDG_CONFIG_HOME") or home / ".config")
    candidates = (root / ".beads/config.yaml", root / ".beads/config.local.yaml",
                  config_home / "bd/config.yaml", home / ".config/bd/config.yaml",
                  home / ".beads/config.yaml")
    for path in dict.fromkeys(candidates):
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except OSError:
            reasons.append(f"unreadable bd config {path}")
            continue
        if any(DOLT_WORD.search(line) for line in text.splitlines() if not line.lstrip().startswith("#")):
            reasons.append(f"{path} sets dolt options; review them by hand")


def check_stopped(beads: Path, port: int, reasons: list[str]) -> None:
    pid = read_integer(beads / "dolt-server.pid")
    if pid is not None and dolt_process_running(pid):
        reasons.append(f"bd's recorded Dolt process {pid} is still running")
        return
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            reasons.append(f"port {port} is accepting connections; not a stopped server")
    except ConnectionRefusedError:
        pass
    except OSError as error:
        reasons.append(f"loopback probe of port {port} inconclusive: {error.strerror or error}")


def dolt_process_running(pid: int) -> bool:
    proc = Path("/proc")
    if proc.is_dir():
        try:
            return b"dolt" in (proc / str(pid) / "cmdline").read_bytes()
        except FileNotFoundError:
            return False
        except OSError:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def read_integer(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.isdigit() and int(text) > 0 else None
