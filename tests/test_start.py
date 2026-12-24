import importlib.util
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.fixture
def start(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("start", ROOT / "tools" / "start.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.calls = []

    def fake_uv(*args, **options):
        module.calls.append(args[0])
        return module.failing

    module.failing = 0
    monkeypatch.setattr(module, "uv", fake_uv)
    monkeypatch.setattr(module, "PYTHON", Path(__file__))  # Any file that exists.
    return module


def test_installs_once_and_checks_the_sites_daily(start):
    stamp = start.update_ytdlp(start.install({}))
    assert start.calls == ["sync", "pip"]
    assert start.update_ytdlp(start.install(stamp)) == stamp and len(start.calls) == 2
    start.update_ytdlp({**stamp, "checked": time.time() - 2 * start.DAY})
    assert start.calls[2:] == ["pip"]


def test_a_failed_check_never_blocks_the_app(start):
    stamp = start.install({})
    start.failing = 1
    assert start.update_ytdlp(stamp) == stamp  # Tried again next time.
    with pytest.raises(SystemExit):
        start.install({"lock": "older"})
