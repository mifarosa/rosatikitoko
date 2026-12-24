"""Runs the tests of the browser modules, which need Node but no packages."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")
def test_browser_modules():
    done = subprocess.run(["node", "--test", "tests/web/edits.test.mjs"], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8")
    assert done.returncode == 0, done.stdout
