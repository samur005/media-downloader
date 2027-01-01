import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_restore_errors import b, botmod  # noqa: E402,F401


@pytest.fixture
def no_system_deno(monkeypatch):
    original = os.path.isfile

    def isfile(p):
        if str(p) in ("/usr/local/bin/deno", "/usr/bin/deno"):
            return False
        return original(p)

    monkeypatch.setattr(os.path, "isfile", isfile)


def test_deno_passed_to_ytdlp(b, monkeypatch, tmp_path, no_system_deno):
    deno = tmp_path / "deno"
    deno.write_text("test")
    deno.chmod(0o755)
    monkeypatch.setattr(b.shutil, "which", lambda name: str(deno) if name == "deno" else None)
    opts = b.ydl_base()
    assert opts["js_runtimes"] == {"deno": {"path": str(deno)}}
    yt_dlp = pytest.importorskip("yt_dlp")
    with yt_dlp.YoutubeDL(opts) as y:
        assert y.params["js_runtimes"] == {"deno": {"path": str(deno)}}


def test_without_deno_keeps_defaults(b, monkeypatch, no_system_deno):
    monkeypatch.setattr(b.shutil, "which", lambda name: None)
    assert b.ydl_base() == {
        "quiet": True, "no_warnings": True, "noprogress": True, "socket_timeout": 30,
        "restrictfilenames": True,
    }
