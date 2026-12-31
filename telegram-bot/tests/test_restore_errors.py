import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import helpers as H  # noqa: E402

COOKIE = ".youtube.com\tTRUE\t/\tTRUE\t2000000000\tSID\tsecret-value\n"
GOOD = ("# Netscape HTTP Cookie File\n" + COOKIE).encode()
BAD = [
    b"",
    b"  \n",
    b"not cookies",
    COOKIE.encode(),
    b"# Netscape HTTP Cookie File\n",
    b"# Netscape HTTP Cookie File\n\tx\n",
    b'[{"name": "SID", "value": "x"}]',
    b"# Netscape HTTP Cookie File\n.youtube.com TRUE / TRUE 0 SID x\n",
    b"# Netscape HTTP Cookie File\nyoutube.com\tTRUE\t/\tTRUE\t0\tSID\tx\n",
    b"# Netscape HTTP Cookie File\n\xff",
]


@pytest.mark.parametrize("error,expected", [
    ("ERROR: '/tmp/cookies.txt' does not look like a Netscape format cookies file", "повреждён или пустой"),
    ("ERROR: failed to load cookies", "повреждён или пустой"),
    ("ERROR: Cookies file must be Netscape formatted, not JSON.", "повреждён или пустой"),
    ("ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies for the authentication.", "YouTube требует подтвердить"),
    ("ERROR: [youtube] abc: Sign in to confirm you're not a bot.", "YouTube требует подтвердить"),
    ("ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video.", "приватный"),
    ("ERROR: Please log in to view this video", "приватный"),
    ("ERROR: [youtube] abc: Sign in to confirm your age", "приватный"),
    ("ERROR: This video is DRM protected", "DRM"),
    ("ERROR: Unsupported URL: https://example.com/private/login", "не поддерживается"),
    ("ERROR: Video unavailable. Use --cookies-from-browser or --cookies for the authentication.", "недоступно"),
    ("ERROR: HTTP Error 403: Forbidden", "Не удалось обработать"),
    ("ERROR: file is too big", "слишком большой"),
    ("ERROR: not available in your country", "регионе"),
])
def test_human_error_specific(error, expected):
    result = H.human_error(error)
    assert expected in result.split("Подробности:")[0]
    assert "Подробности: " in result
    assert error[:100] in result.split("Подробности: ", 1)[1]
    if expected != "приватный":
        assert "приватный" not in result.split("Подробности:")[0]


def test_error_excerpt_short_and_redacted():
    assert len(H.human_error("x" * 5000)) < 500
    assert "нет подробностей" in H.human_error("")
    result = H.human_error("ERROR: invalid Netscape format cookies file '/tmp/cookies.txt': "
                           "'youtube.com\\tTRUE\\t/\\tTRUE\\t0\\tSID\\tsecret-value'")
    assert "повреждён" in result
    assert "secret-value" not in result
    assert "\x1b" not in H.human_error("\x1b[0;31mERROR\x1b[0m")


@pytest.mark.parametrize("data", [
    GOOD,
    GOOD.replace(b"\n", b"\r\n"),
    b"# HTTP Cookie File\n#HttpOnly_" + COOKIE.encode(),
    b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tFALSE\t\tSID\t\n",
])
def test_valid_cookies(data):
    assert H.cookies_problem(data) is None


@pytest.mark.parametrize("data", BAD)
def test_invalid_cookies(data):
    assert H.cookies_problem(data)


@pytest.fixture(scope="module")
def botmod(tmp_path_factory):
    pytest.importorskip("aiogram")
    d = tmp_path_factory.mktemp("bot")
    env = {
        "DATA_DIR": str(d / "data"),
        "DOWNLOAD_DIR": str(d / "downloads"),
        "COOKIES_FILE": str(d / "cookies.txt"),
        "ADMIN_IDS": "1",
        "BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
    }
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        import bot
        yield bot
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@pytest.fixture
def b(botmod, tmp_path, monkeypatch):
    upd = tmp_path / "update"
    upd.mkdir()
    monkeypatch.setattr(botmod, "COOKIES_FILE", str(tmp_path / "cookies.txt"))
    monkeypatch.setattr(botmod, "UPDATE_DIR", upd)
    monkeypatch.setattr(botmod, "UPDATE_REQUEST", upd / "update-bot.request")
    monkeypatch.setattr(botmod, "UPDATE_PENDING", upd / "update-bot.pending")
    monkeypatch.setattr(botmod, "UPDATE_STATUS", upd / "status.json")
    monkeypatch.setattr(botmod, "update_watcher", None)
    monkeypatch.setattr(botmod, "update_process", None)
    botmod.update_confirmations.clear()
    return botmod


@pytest.mark.parametrize("data", BAD)
def test_bad_cookies_ignored(b, data, caplog):
    p = Path(b.COOKIES_FILE)
    p.write_bytes(data)
    with caplog.at_level("WARNING"):
        assert "cookiefile" not in b.ydl_base()
    assert "игнорируется" in caplog.text
    assert p.read_bytes() == data  # бот не удаляет файл администратора


def test_good_and_missing_cookies(b):
    assert "cookiefile" not in b.ydl_base()
    Path(b.COOKIES_FILE).write_bytes(GOOD)
    assert b.ydl_base()["cookiefile"] == b.COOKIES_FILE
    assert b.ydl_base()["quiet"] is True


def message(uid=1, text=None, document=None):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=uid), text=text, document=document,
        chat=SimpleNamespace(id=uid), answer=AsyncMock(),
        edit_text=AsyncMock(), edit_reply_markup=AsyncMock(),
    )


def callback(m, data, uid=None):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=m.from_user.id if uid is None else uid),
        data=data, message=m, answer=AsyncMock(),
    )


def state():
    return SimpleNamespace(clear=AsyncMock(), set_state=AsyncMock())


def test_cookie_upload_and_delete(b):
    async def run():
        telegram = SimpleNamespace(download=AsyncMock())
        uploaded = {"data": b"arbitrary\ttext"}

        async def download(doc, destination):
            Path(destination).write_bytes(uploaded["data"])

        telegram.download.side_effect = download
        m = message(document=SimpleNamespace(file_size=100))
        st = state()
        p = Path(b.COOKIES_FILE)
        p.write_bytes(GOOD)
        await b.cookies_got(m, st, telegram)
        assert p.read_bytes() == GOOD
        assert not Path(str(p) + ".tmp").exists()
        st.clear.assert_not_called()

        uploaded["data"] = b""
        await b.cookies_got(m, st, telegram)
        assert p.read_bytes() == GOOD

        p.unlink()
        uploaded["data"] = b"\xef\xbb\xbf" + GOOD
        await b.cookies_got(m, st, telegram)
        assert p.read_bytes() == GOOD
        assert p.stat().st_mode & 0o777 == 0o600

        await b.a_cookies(m, st)
        await b.cookies_delete(callback(m, "cookies:del", uid=999), st)
        assert p.exists()
        await b.cookies_delete(callback(m, "cookies:del"), st)
        assert not p.exists()

        uploaded["data"] = b"bad"
        nonadmin = message(uid=999, document=SimpleNamespace(file_size=3))
        telegram.download.reset_mock()
        await b.cookies_got(nonadmin, st, telegram)
        telegram.download.assert_not_called()

    asyncio.run(run())


def test_restore_preserves_all_functions_and_handlers(b):
    import ast
    source = (ROOT / "bot.py").read_text()
    compile(source, str(ROOT / "bot.py"), "exec")
    tree = ast.parse(source)
    current = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    required = {"a_set", "set_cb", "a_queue", "q_cancel", "a_logs", "a_cookies", "cookies_got",
                "a_restart", "a_update", "a_update_bot", "update_bot_confirm", "on_link",
                "on_choice", "run_job", "main"}
    assert required <= current
    try:
        old = subprocess.check_output(
            ["git", "show", "36a2141:telegram-bot/bot.py"], cwd=ROOT,
            stderr=subprocess.DEVNULL, text=True)
    except (OSError, subprocess.CalledProcessError):
        old = None
    if old:
        previous = {n.name for n in ast.walk(ast.parse(old))
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        assert previous <= current

        def filters(t):
            return [ast.dump(d) for n in t.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    for d in n.decorator_list]
        assert set(filters(ast.parse(old))) <= set(filters(tree))


def test_every_keyboard_button_has_handler(b):
    from datetime import datetime
    from aiogram.types import Message, Chat, User

    async def run():
        keyboards = [b.ADMIN_KB, b.user_kb(1), b.user_kb(999), b.CANCEL_KB]
        buttons = {button.text for k in keyboards for row in k.keyboard for button in row}
        assert b.A_UPDATE_BOT in buttons
        for text in buttons:
            m = Message(message_id=1, date=datetime.now(), chat=Chat(id=1, type="private"),
                        from_user=User(id=1, is_bot=False, first_name="Admin"), text=text)
            matched = None
            for h in b.router.message.handlers:
                ok, _ = await h.check(m, bot=SimpleNamespace(), raw_state=None)
                if ok:
                    matched = h.callback.__name__
                    break
            assert matched and matched != "on_link", (text, matched)

    asyncio.run(run())

    # Все статические префиксы inline-кнопок должны обрабатываться.
    import re
    source = (ROOT / "bot.py").read_text()
    prefixes = set(re.findall(r'callback_data=f?"([^":]+)', source))
    prefixes |= set(re.findall(r'\(\s*"[^"\n]+"\s*,\s*f?"([a-z]+):', source))
    callback_source = "\n".join(
        line for line in source.splitlines() if line.startswith("@router.callback_query"))
    defaults = {"set": "set:", "qc": "qc:", "pl": "pl:", "dl": "dl:", "bc": "bc:"}
    for prefix in defaults:
        assert defaults[prefix] in callback_source
    for prefix in prefixes:
        assert prefix in callback_source, prefix


def test_update_confirmation_and_notification(b, monkeypatch):
    async def run():
        monkeypatch.setattr(b, "update_mode", lambda: "systemd")
        st = state()
        stranger = message(uid=999, text=b.A_UPDATE_BOT)
        await b.a_update_bot(stranger, st)
        stranger.answer.assert_not_called()

        m = message(text=b.A_UPDATE_BOT)
        await b.a_update_bot(m, st)
        assert not b.UPDATE_REQUEST.exists()
        nonce = next(iter(b.update_confirmations))

        c = callback(m, f"botupd:no:{nonce}")
        await b.update_bot_confirm(c, SimpleNamespace())
        assert not b.UPDATE_REQUEST.exists()

        await b.a_update_bot(m, st)
        nonce = next(iter(b.update_confirmations))
        await b.update_bot_confirm(callback(m, f"botupd:yes:{nonce}", uid=999), SimpleNamespace())
        assert not b.UPDATE_REQUEST.exists()

        b.UPDATE_STATUS.write_text(json.dumps({"status": "success", "code": 0, "time": 1}))
        telegram = SimpleNamespace(send_message=AsyncMock())
        c = callback(m, f"botupd:yes:{nonce}")
        await b.update_bot_confirm(c, telegram)
        assert b.UPDATE_REQUEST.exists()
        assert b.UPDATE_PENDING.exists()

        # Старый результат предыдущего обновления не должен считаться новым.
        await asyncio.sleep(0)
        telegram.send_message.assert_not_called()

        b.UPDATE_REQUEST.unlink()
        b.UPDATE_STATUS.write_text(json.dumps({"status": "failed", "code": 2, "time": 2}))
        # Ускоряем ожидание
        real_sleep = asyncio.sleep
        monkeypatch.setattr(b.asyncio, "sleep", lambda _: real_sleep(0))
        await asyncio.wait_for(b.update_watcher, 5)
        sent = telegram.send_message.call_args.args[1]
        assert "ошибкой" in sent and "2" in sent
        assert not b.UPDATE_PENDING.exists()

        # Повторное нажатие той же кнопки ничего не запускает.
        await b.update_bot_confirm(c, telegram)
        assert not b.UPDATE_REQUEST.exists()

    asyncio.run(run())


def test_update_unavailable(b, monkeypatch):
    async def run():
        monkeypatch.setattr(b, "update_mode", lambda: None)
        m = message()
        await b.a_update_bot(m, state())
        nonce = next(iter(b.update_confirmations))
        await b.update_bot_confirm(callback(m, f"botupd:yes:{nonce}"), SimpleNamespace())
        assert "не настроено" in m.edit_text.call_args.args[0]
        assert not b.UPDATE_PENDING.exists()

    asyncio.run(run())


def test_direct_update_runs_installer(b, monkeypatch, tmp_path):
    async def run():
        installer = tmp_path / "install.sh"
        output = tmp_path / "args"
        installer.write_text(f'#!/bin/bash\nprintf "%s\\n" "$FORCE_DOWNLOAD" "$@" > "{output}"\n')
        monkeypatch.setenv("MEDIA_DL_INSTALLER", str(installer))
        monkeypatch.setattr(b, "update_mode", lambda: "direct")
        m = message()
        await b.a_update_bot(m, state())
        nonce = next(iter(b.update_confirmations))
        telegram = SimpleNamespace(send_message=AsyncMock())
        await b.update_bot_confirm(callback(m, f"botupd:yes:{nonce}"), telegram)
        await asyncio.wait_for(b.update_watcher, 10)
        args = output.read_text().splitlines()
        assert args[:3] == ["1", "update", "--yes"]
        assert "обновлён" in telegram.send_message.call_args.args[0 + 1]

    asyncio.run(run())


def test_extraction_error_is_escaped(b, monkeypatch):
    async def run():
        def fail(url):
            raise RuntimeError("ERROR: <bad> & broken")
        monkeypatch.setattr(b, "extract", fail)
        wait = SimpleNamespace(edit_text=AsyncMock())
        m = message(text="https://example.com/video")
        m.answer = AsyncMock(return_value=wait)
        await b.on_link(m, SimpleNamespace())
        sent = wait.edit_text.call_args.args[0]
        assert "&lt;bad&gt; &amp; broken" in sent

    asyncio.run(run())
