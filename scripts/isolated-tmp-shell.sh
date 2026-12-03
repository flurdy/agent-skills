#!/usr/bin/env bash
# Make's shell for test-* recipes: runs one recipe line with TMPDIR set to a private
# directory and removes it afterwards, whatever the line's outcome.
#
# The directory lives under $XDG_RUNTIME_DIR when that is writable, otherwise under the
# default temporary directory. Files other programs leave in /tmp then cannot slow or
# change tests, and a test that leaks a temporary file cannot affect a later suite.
set -euo pipefail

base="${TMPDIR:-/tmp}"
[ -w "${XDG_RUNTIME_DIR:-}" ] && base="$XDG_RUNTIME_DIR"
parent="$base/agent-skills-tests-$(id -u)"
mkdir -p "$parent"
TMPDIR="$(mktemp -d "$parent/run.XXXXXX")"
export TMPDIR
trap 'rm -rf "$TMPDIR"' EXIT
bash "$@"
