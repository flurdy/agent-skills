"""Test recipes run with a private temporary directory that is removed afterwards."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "scripts/isolated-tmp-shell.sh"
PRINT_TMPDIR = 'printf %s "$TMPDIR"'


def run(command, **env):
    inherited = {key: value for key, value in os.environ.items()
                 if key not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL")}
    return subprocess.run(command, env={**inherited, **env}, capture_output=True, text=True,
                          check=False)


class IsolatedTmpShellTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def test_line_gets_a_private_directory_under_the_runtime_dir_removed_afterwards(self):
        result = run([str(SHELL), "-c", f'touch "$TMPDIR/leak"; {PRINT_TMPDIR}'],
                     XDG_RUNTIME_DIR=str(self.base))
        directory = Path(result.stdout)
        self.assertEqual((0, self.base), (result.returncode, directory.parents[1]))
        self.assertFalse(directory.exists())

    def test_failure_keeps_its_exit_status_and_still_removes_the_directory(self):
        result = run([str(SHELL), "-c", f"{PRINT_TMPDIR}; exit 7"], XDG_RUNTIME_DIR=str(self.base))
        self.assertEqual(7, result.returncode)
        self.assertFalse(Path(result.stdout).exists())

    def test_falls_back_to_the_default_temp_dir_without_a_runtime_dir(self):
        result = run([str(SHELL), "-c", PRINT_TMPDIR], XDG_RUNTIME_DIR="", TMPDIR=str(self.base))
        self.assertEqual((0, self.base), (result.returncode, Path(result.stdout).parents[1]))

    def test_make_uses_it_for_test_recipes_only(self):
        makefile = self.base / "probe.mk"
        makefile.write_text(
            f"include {ROOT}/Makefile\n"
            f"test-probe plain-probe:\n\t@{PRINT_TMPDIR.replace('$', '$$')}\n")
        outside = self.base / "outside"
        outside.mkdir()

        def probe(target):
            result = run(["make", "-f", str(makefile), target],
                         XDG_RUNTIME_DIR=str(self.base), TMPDIR=str(outside))
            self.assertEqual(0, result.returncode, result.stderr)
            return Path(result.stdout)

        private = probe("test-probe")
        self.assertEqual(self.base, private.parents[1])
        self.assertFalse(private.exists())
        self.assertEqual(outside, probe("plain-probe"))


if __name__ == "__main__":
    unittest.main()
