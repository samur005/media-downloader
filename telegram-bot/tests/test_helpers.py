import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import helpers as H  # noqa: E402
from db import DB  # noqa: E402

MB = 1024 * 1024


def test_extract_url():
    assert H.extract_url("смотри https://youtu.be/abc).") == "https://youtu.be/abc"
    assert H.extract_url("нет ссылки") is None
    assert H.extract_url("ftp://x.com/a") is None
    assert H.extract_url("http://127.0.0.1/x") is None
    assert H.extract_url("http://localhost/x") is None


def test_direct_file():
    assert H.is_direct_file("https://ex.com/a/b.mp4")
    assert not H.is_direct_file("https://youtube.com/watch?v=1")


def fmts():
    f = []
    for h, tbr in ((1080, 4000), (720, 2000), (480, 1000), (360, 500)):
        f.append({"vcodec": "avc1", "acodec": "none", "height": h, "tbr": tbr})
    f.append({"vcodec": "none", "acodec": "mp4a", "abr": 128, "tbr": 128})
    return f


def test_build_options_size_limit():
    info = {"formats": fmts(), "duration": 600}
    codes = [c for c, _ in H.build_options(info, 50 * MB)]
    # 1080p ~ 300 МБ, 720 ~ 150 МБ, 480 ~ 85 МБ -> отсеяны; 360 ~ 47 МБ
    assert "v1080" not in codes and "v720" not in codes
    assert "v360" in codes and "best" in codes
    assert "a128" in codes
    big = [c for c, _ in H.build_options(info, 2000 * MB)]
    assert {"v1080", "v720", "v480", "v360", "a320", "a192", "a128", "best"} <= set(big)


def test_build_options_low_source():
    info = {"formats": [{"vcodec": "h264", "acodec": "aac", "height": 240, "tbr": 300}],
            "duration": 60}
    codes = [c for c, _ in H.build_options(info, 50 * MB)]
    assert "v1080" not in codes and "best" in codes


def test_ytdlp_format():
    assert "height<=720" in H.ytdlp_format("v720", MB)["format"]
    a = H.ytdlp_format("a192", MB)
    assert a["postprocessors"][0]["preferredquality"] == "192"
    assert H.ytdlp_format("best", MB)["merge_output_format"] == "mp4"


def test_errors_ru():
    assert "DRM" in H.human_error("ERROR: This video is DRM protected")
    assert "приват" in H.human_error("Private video. Sign in")
    assert "не поддерживается" in H.human_error("Unsupported URL: x")


def test_parse_allowed():
    assert H.parse_allowed("1, 2;x,3") == {1, 2, 3}
    assert H.parse_allowed("") == set()


def test_db_admins_and_stats(tmp_path):
    db = DB(str(tmp_path / "t.db"))
    db.seed_owners({1})
    db.touch(5, "vasya", "Вася")
    assert db.is_owner(1) and db.is_admin(1)
    assert db.find_user("@Vasya") == 5
    assert db.add_admin(5, by=5) != "ok"          # не владелец
    assert db.add_admin(5, by=1) == "ok"
    assert db.is_admin(5) and not db.is_owner(5)
    assert db.remove_admin(1, by=1) != "ok"       # владельца нельзя
    assert db.remove_admin(5, by=5) != "ok"       # только владелец
    assert db.remove_admin(5, by=1) == "ok"
    assert not db.is_admin(5)
    db.set_flag(5, "banned", True)
    assert db.user(5)["banned"] == 1
    db.log_download(5, "https://www.youtube.com/x", "v720", 10 * MB, True)
    db.log_download(5, "https://vk.com/x", "a192", 0, False, "err")
    s = db.stats()
    assert s["downloads"] == 1 and s["errors"] == 1 and s["sites"][0][0] == "youtube.com"
    assert db.today_count(5) == 1
    db.set("max_mb", 100)
    assert db.get("max_mb") == "100"
