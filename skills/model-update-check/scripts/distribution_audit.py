"""Read-only distribution evidence. Never infer CLI ownership from a Homebrew install."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil

from catalog_refresh import run_native
from homebrew_bump_prs import FORMULA, collect as bump_prs

MAX_BYTES = 1024 * 1024
CLAUDE_CASK = "claude-code@latest"


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){2}", value):
        raise ValueError("invalid release version")
    return value


def newer(candidate, current):
    if not candidate or not current:
        return None
    try:
        return tuple(map(int, version(candidate).split("."))) > tuple(map(int, version(current).split(".")))
    except ValueError:
        return None


def local_brew(package, cask):
    result = {"status": "missing", "cask" if cask else "formula": package,
              "installedVersion": None, "latestVersion": None, "tap": None}
    if not FORMULA.fullmatch(package):
        return {**result, "status": "error"}, None
    if not shutil.which("brew"):
        return result, None
    args = ["brew", "info", *(["--cask"] if cask else []), "--json=v2", package]
    status, raw = run_native(args, 20, max_bytes=MAX_BYTES)
    if status != "ok":
        return {**result, "status": "error"}, None
    try:
        entries = json.loads(raw)["casks" if cask else "formulae"]
        entry, = entries
        if entry["token" if cask else "name"] != package or not isinstance(entry["tap"], str):
            raise ValueError("unexpected package")
        latest = version(entry["version"] if cask else entry["versions"]["stable"])
        installed = entry.get("installed")
        if not cask:
            installed = installed[-1]["version"] if installed else None
        if installed is not None:
            installed = version(installed)
        outdated = entry.get("outdated")
        if not isinstance(outdated, bool):
            outdated = newer(latest, installed)
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return {**result, "status": "error"}, None
    result.update(status="ok" if installed else "not-installed", installedVersion=installed,
                  latestVersion=latest, tap=entry["tap"])
    return result, outdated if installed else None


def public_version(url, skip, kind):
    if skip:
        return skip, None
    if not shutil.which("curl"):
        return "missing-curl", None
    status, raw = run_native(["curl", "-q", "--proto", "=https", "--fail", "--silent", "--show-error",
                              "--max-time", "15", "--max-filesize", str(MAX_BYTES), "--", url], 16, max_bytes=MAX_BYTES)
    if status != "ok":
        return "error", None
    try:
        entry = json.loads(raw)
        if kind == "cask" and (entry["token"] != CLAUDE_CASK or entry["tap"] != "homebrew/cask"):
            raise ValueError("unexpected cask")
        return "ok", version(entry["versions"]["stable"] if kind == "formula" else entry["version"])
    except (ValueError, KeyError, TypeError, RecursionError):
        return "error", None


def collect(report, cli, offline, *, cask):
    if cask:
        key, label, package, tap = "claude", "Claude Code", CLAUDE_CASK, "homebrew/cask"
        api = f"https://formulae.brew.sh/api/cask/{package}.json"
        npm = "https://registry.npmjs.org/@anthropic-ai%2Fclaude-code/latest"
        names = ("claudeHomebrew", "claudeHomebrewCaskApi", "claudeHomebrewPullRequests")
    else:
        key, label, package, tap = "pi", "Pi", os.getenv("PI_BREW_FORMULA") or "pi-coding-agent", "homebrew/core"
        api = os.getenv("PI_BREW_API_URL") or f"https://formulae.brew.sh/api/formula/{package}.json"
        npm = os.getenv("PI_PACKAGE_URL") or "https://registry.npmjs.org/@earendil-works%2Fpi-coding-agent/latest"
        names = ("homebrew", "homebrewFormulaApi", "homebrewPullRequests")

    local, outdated = local_brew(package, cask)
    installed, latest = local["installedVersion"], local["latestVersion"]
    skip = "skipped" if offline else None
    npm_status, release = public_version(npm, skip, "npm")
    if not offline and (not installed or local["tap"] != tap):
        skip = "not-applicable"
    api_status, public = public_version(api, skip, "cask" if cask else "formula")
    pulls = {"status": skip, "mergeQueue": None, "pullRequests": []} if skip else bump_prs(
        package, "Homebrew/homebrew-cask" if cask else "Homebrew/homebrew-core")
    bump = next(iter(pulls["pullRequests"]), None)
    stale = newer(public, latest) if installed else None
    behind = newer(public, installed) if public else outdated
    brew_update = bool(outdated or behind) if installed else None
    npm_update = newer(release, cli)
    report["sources"].update({
        key + "Release": {"status": npm_status, "latestVersion": release},
        names[0]: local, names[1]: {"status": api_status, "url": api, "stableVersion": public}, names[2]: pulls,
    })
    summary = {"installedVersion": installed, "localStableVersion": latest, "publicStableVersion": public,
               "npmLatestVersion": release, "behind": behind, "localMetadataStale": stale,
               "latestBumpPullRequest": bump}
    report[key + "Homebrew"] = summary
    report[key + "HomebrewUpdateAvailable"] = brew_update
    if cask:
        summary["cliVersion"] = cli
        report["claudeNpmUpdateAvailable"] = npm_update
    else:
        report.update(piNpmUpdateAvailable=bool(npm_update), piUpdateAvailable=brew_update if installed else bool(npm_update))

    findings = report["findings"]
    if brew_update:
        message = (f"A newer {label} version is published upstream; refresh local Homebrew metadata before upgrading."
                   if stale else f"A newer {label} version is available from Homebrew.")
        findings.append({"severity": "review", "kind": key + "-update", "manager": "homebrew", "current": installed,
                         "candidate": public if stale else latest, "localMetadataStale": stale, "message": message})
    elif installed and newer(release, installed) and (not public or newer(release, public)):
        findings.append({"severity": "review", "kind": key + "-npm-ahead-of-homebrew", "manager": "homebrew",
                         "current": installed, "candidate": release,
                         "message": f"A newer {label} npm release exists; this is not a Homebrew update."})
    elif not installed and npm_update and not cask:
        findings.append({"severity": "review", "kind": "pi-update", "manager": "npm", "current": cli,
                         "candidate": release, "message": "A newer Pi npm release may contain fresher built-in model metadata."})
    if bump and bump["state"] in {"open", "draft"} and newer(bump["version"], installed):
        findings.append({"severity": "info", "kind": key + "-homebrew-bump", "manager": "homebrew",
                         "current": installed, **bump, "message": f"A Homebrew bump for a newer {label} is not merged yet."})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--pi-version", required=True)
    parser.add_argument("--claude-version", required=True)
    args = parser.parse_args()
    audit = {"sources": {}, "findings": []}
    collect(audit, args.pi_version, args.offline, cask=False)
    collect(audit, args.claude_version or None, args.offline, cask=True)
    print(json.dumps(audit))
