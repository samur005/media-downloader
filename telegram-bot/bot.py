"""Telegram-бот для скачивания медиа (aiogram 3 + yt-dlp)."""
from __future__ import annotations

import asyncio
import html
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections import defaultdict, deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv

import helpers as H
from db import DB

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_IDS = H.parse_allowed(os.getenv("ADMIN_IDS"))
ENV_ALLOWED = H.parse_allowed(os.getenv("ALLOWED_USERS"))
ENV_MAX_MB = int(os.getenv("MAX_FILE_MB") or 50)
LOCAL_API_URL = os.getenv("LOCAL_API_URL", "").strip()
COOKIES_FILE = os.getenv("COOKIES_FILE", "").strip() or str(BASE / "cookies.txt")
MAX_CONCURRENT = int(os.getenv("MAX_CONCURRENT") or 2)
PLAYLIST_LIMIT = int(os.getenv("PLAYLIST_LIMIT") or 5)
DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR") or tempfile.gettempdir() + "/media-dl-bot")
DATA_DIR = Path(os.getenv("DATA_DIR") or BASE / "data")
LOG_FILE = DATA_DIR / "bot.log"
HARD_MAX_MB = 2000 if LOCAL_API_URL else 50

DATA_DIR.mkdir(parents=True, exist_ok=True)
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    handlers=[logging.StreamHandler(),
                              RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=2)])
log = logging.getLogger("bot")

from aiogram import Bot, Dispatcher, F, Router  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.client.session.aiohttp import AiohttpSession  # noqa: E402
from aiogram.client.telegram import TelegramAPIServer  # noqa: E402
from aiogram.filters import Command, CommandStart, StateFilter  # noqa: E402
from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.state import State, StatesGroup  # noqa: E402
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton,  # noqa: E402
                           InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup)
import yt_dlp  # noqa: E402

db = DB(str(DATA_DIR / "bot.db"))
db.seed_owners(OWNER_IDS)
for _u in ENV_ALLOWED:
    db.set_flag(_u, "allowed", True)
if db.get("access_mode") is None:
    db.set("access_mode", "allowlist" if ENV_ALLOWED else "all")
if db.get("max_mb") is None:
    db.set("max_mb", min(ENV_MAX_MB, HARD_MAX_MB))
if db.get("daily_limit") is None:
    db.set("daily_limit", 0)

router = Router()
sem = asyncio.Semaphore(MAX_CONCURRENT)
user_queues: dict[int, deque] = defaultdict(deque)
user_workers: dict[int, asyncio.Task] = {}
jobs: dict[str, dict] = {}       # job_id -> {uid,url,code,status,task}
pending: dict[str, dict] = {}    # token -> {url, info}

# ------------------------------------------------------------------ keyboards
CANCEL = "❌ Отмена"
BACK = "⬅️ Назад"
U_DL, U_HIST, U_HELP, U_ID = "📥 Скачать", "📜 История", "ℹ️ Помощь", "🆔 Мой ID"
A_STATS, A_USERS, A_ADMINS, A_BCAST = "📊 Статистика", "👥 Пользователи", "🛡 Админы", "📢 Рассылка"
A_SET, A_QUEUE, A_LOGS, A_UPD = "⚙️ Настройки", "📋 Очередь", "📜 Логи", "🔄 Обновить yt-dlp"
A_COOK, A_RESTART, A_PANEL = "🍪 Cookies", "♻️ Перезапуск", "🛠 Админ-панель"


def kb(rows) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=t) for t in r] for r in rows],
                               resize_keyboard=True, is_persistent=True)


def user_kb(uid: int) -> ReplyKeyboardMarkup:
    rows = [[U_DL, U_HIST], [U_HELP, U_ID]]
    if db.is_admin(uid):
        rows.append([A_PANEL])
    return kb(rows)


ADMIN_KB = kb([[A_STATS, A_USERS, A_ADMINS], [A_BCAST, A_SET, A_QUEUE],
               [A_LOGS, A_UPD, A_COOK], [A_RESTART, BACK]])
CANCEL_KB = kb([[CANCEL]])


def ikb(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d)
                                                  for t, d in r] for r in rows])


class St(StatesGroup):
    bcast = State()
    bcast_confirm = State()
    add_admin = State()
    add_user = State()
    ban_user = State()
    set_max = State()
    set_limit = State()
    cookies = State()


# ------------------------------------------------------------------ access
def max_bytes() -> int:
    return int(float(db.get("max_mb", 50)) * 1024 * 1024)


def has_access(uid: int) -> bool:
    if db.is_admin(uid):
        return True
    u = db.user(uid)
    if u and u["banned"]:
        return False
    if db.get("access_mode") == "allowlist":
        return bool(u and u["allowed"])
    return True


def is_admin(obj) -> bool:
    return db.is_admin(obj.from_user.id)


@router.message.outer_middleware()
async def track(handler, event: Message, data):
    if event.from_user:
        u = event.from_user
        db.touch(u.id, u.username, u.full_name)
    return await handler(event, data)


# ------------------------------------------------------------------ user menu
HELP = ("ℹ️ <b>Как пользоваться</b>\n\nПросто пришлите ссылку на видео или аудио "
        "(YouTube, TikTok, VK, Instagram, X, SoundCloud и ещё 1000+ сайтов, "
        "а также прямые ссылки на файлы).\nЯ покажу варианты качества — выберите нужный.\n\n"
        "Лимит размера файла: <b>{mb} МБ</b>.")


@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    if not has_access(m.from_user.id):
        return await m.answer(f"⛔ Доступ закрыт. Ваш ID: <code>{m.from_user.id}</code> — "
                              "передайте его администратору.")
    await m.answer("👋 Привет! Пришлите ссылку — и я скачаю видео или аудио.",
                   reply_markup=user_kb(m.from_user.id))


@router.message(Command("id"))
@router.message(F.text == U_ID)
async def my_id(m: Message):
    await m.answer(f"🆔 Ваш ID: <code>{m.from_user.id}</code>")


@router.message(Command("help"))
@router.message(F.text == U_HELP)
async def help_(m: Message):
    await m.answer(HELP.format(mb=db.get("max_mb")), reply_markup=user_kb(m.from_user.id))


@router.message(F.text == U_DL)
async def dl_hint(m: Message):
    await m.answer("📎 Отправьте ссылку на видео, аудио или файл.")


@router.message(F.text == U_HIST)
async def history(m: Message):
    rows = db.history(m.from_user.id)
    if not rows:
        return await m.answer("История пуста.")
    lines = [f"{'✅' if r['ok'] else '❌'} {time.strftime('%d.%m %H:%M', time.localtime(r['ts']))} "
             f"{r['fmt']} {H.fmt_size(r['size'])}\n{html.escape(r['url'][:80])}" for r in rows]
    await m.answer("📜 <b>Последние загрузки</b>\n\n" + "\n".join(lines),
                   disable_web_page_preview=True)


# ------------------------------------------------------------------ admin: common
@router.message(F.text == CANCEL)
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Отменено.", reply_markup=ADMIN_KB if is_admin(m) else user_kb(m.from_user.id))


@router.message(Command("admin"))
@router.message(F.text == A_PANEL)
async def admin_panel(m: Message, state: FSMContext):
    if not is_admin(m):
        return
    await state.clear()
    await m.answer("🛠 Админ-панель", reply_markup=ADMIN_KB)


@router.message(F.text == BACK)
async def back(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Главное меню", reply_markup=user_kb(m.from_user.id))


def stats_text() -> str:
    s = db.stats()
    days = "\n".join(f"  {d}: {n}" for d, n in s["by_day"]) or "  —"
    sites = "\n".join(f"  {h}: {n}" for h, n in s["sites"]) or "  —"
    return (f"📊 <b>Статистика</b>\n👥 Пользователей: {s['users']}\n"
            f"📥 Загрузок: {s['downloads']} ({H.fmt_size(s['size'])})\n❌ Ошибок: {s['errors']}\n"
            f"⚙️ Активных задач: {len(jobs)}\n\n📅 По дням:\n{days}\n\n🌐 Топ сайтов:\n{sites}")


@router.message(F.text == A_STATS)
async def a_stats(m: Message):
    if is_admin(m):
        await m.answer(stats_text(), reply_markup=ADMIN_KB)


# ------------------------------------------------------------------ admin: users
PAGE = 8


def users_view(page: int):
    total = db.user_count()
    rows = db.users(page * PAGE, PAGE)
    lines, btns = [], []
    for u in rows:
        flag = "🚫" if u["banned"] else ("✅" if u["allowed"] else "•")
        name = html.escape(u["name"] or "?") + (f" @{u['username']}" if u["username"] else "")
        lines.append(f"{flag} <code>{u['id']}</code> {name}")
        btns.append([("🚫 Бан" if not u["banned"] else "♻️ Разбан", f"ub:{u['id']}:{page}"),
                     ("➖ Из списка" if u["allowed"] else "➕ В список", f"ua:{u['id']}:{page}")])
    nav = []
    if page > 0:
        nav.append(("◀️", f"up:{page - 1}"))
    if (page + 1) * PAGE < total:
        nav.append(("▶️", f"up:{page + 1}"))
    if nav:
        btns.append(nav)
    mode = db.get("access_mode")
    btns.append([(f"Режим: {'все' if mode == 'all' else 'список'} 🔁", f"um:{page}")])
    btns.append([("➕ Добавить ID в список", "uadd"), ("🚫 Забанить ID", "uban")])
    text = (f"👥 <b>Пользователи</b> ({total}), стр. {page + 1}\n"
            f"Режим доступа: <b>{'для всех' if mode == 'all' else 'только список'}</b>\n"
            "✅ — в списке, 🚫 — забанен\n\n" + ("\n".join(lines) or "—"))
    return text, ikb(btns)


@router.message(F.text == A_USERS)
async def a_users(m: Message):
    if is_admin(m):
        t, k = users_view(0)
        await m.answer(t, reply_markup=k)


@router.callback_query(F.data.regexp(r"^(up|ub|ua|um):"))
async def users_cb(c: CallbackQuery):
    if not is_admin(c):
        return await c.answer("Нет доступа", show_alert=True)
    parts = c.data.split(":")
    act = parts[0]
    if act == "up":
        page = int(parts[1])
    elif act == "um":
        page = int(parts[1])
        db.set("access_mode", "allowlist" if db.get("access_mode") == "all" else "all")
    else:
        uid, page = int(parts[1]), int(parts[2])
        u = db.user(uid)
        if act == "ub":
            if db.is_admin(uid):
                return await c.answer("Нельзя забанить админа", show_alert=True)
            db.set_flag(uid, "banned", not (u and u["banned"]))
        else:
            db.set_flag(uid, "allowed", not (u and u["allowed"]))
    t, k = users_view(page)
    await c.message.edit_text(t, reply_markup=k)
    await c.answer("Готово")


@router.callback_query(F.data.in_({"uadd", "uban"}))
async def users_input(c: CallbackQuery, state: FSMContext):
    if not is_admin(c):
        return await c.answer()
    await state.set_state(St.add_user if c.data == "uadd" else St.ban_user)
    await c.message.answer("Отправьте ID, @username или перешлите сообщение пользователя.",
                           reply_markup=CANCEL_KB)
    await c.answer()


def ref_from_message(m: Message) -> int | None:
    if m.forward_from:
        return m.forward_from.id
    origin = getattr(m, "forward_origin", None)
    if origin is not None and getattr(origin, "sender_user", None):
        return origin.sender_user.id
    return db.find_user(m.text or "") if m.text else None


@router.message(StateFilter(St.add_user, St.ban_user))
async def users_input_done(m: Message, state: FSMContext):
    if not is_admin(m):
        return
    uid = ref_from_message(m)
    if not uid:
        return await m.answer("Не нашёл пользователя. Пришлите числовой ID "
                              "(пересылка может быть скрыта настройками приватности).")
    st = await state.get_state()
    if st == St.add_user.state:
        db.set_flag(uid, "allowed", True)
        txt = f"✅ <code>{uid}</code> добавлен в список доступа."
    else:
        if db.is_admin(uid):
            return await m.answer("Нельзя забанить админа.")
        db.set_flag(uid, "banned", True)
        txt = f"🚫 <code>{uid}</code> забанен."
    await state.clear()
    await m.answer(txt, reply_markup=ADMIN_KB)


# ------------------------------------------------------------------ admin: admins
def admins_view(viewer: int):
    lines, btns = [], []
    for a in db.admins():
        name = html.escape(a["name"] or "") + (f" @{a['username']}" if a["username"] else "")
        lines.append(f"{'👑' if a['owner'] else '🛡'} <code>{a['id']}</code> {name}")
        if db.is_owner(viewer) and not a["owner"]:
            btns.append([(f"➖ Удалить {a['id']}", f"adr:{a['id']}")])
    if db.is_owner(viewer):
        btns.append([("➕ Добавить админа", "ada")])
    return ("🛡 <b>Админы</b>\n👑 — владелец (ADMIN_IDS), удалить нельзя\n\n" + "\n".join(lines)
            + ("" if db.is_owner(viewer) else "\n\nУправлять админами может только владелец.")), ikb(btns)


@router.message(F.text == A_ADMINS)
async def a_admins(m: Message):
    if is_admin(m):
        t, k = admins_view(m.from_user.id)
        await m.answer(t, reply_markup=k)


@router.callback_query(F.data == "ada")
async def admin_add_start(c: CallbackQuery, state: FSMContext):
    if not db.is_owner(c.from_user.id):
        return await c.answer("Только владелец", show_alert=True)
    await state.set_state(St.add_admin)
    await c.message.answer("Отправьте ID, @username (если пользователь писал боту) "
                           "или перешлите его сообщение.", reply_markup=CANCEL_KB)
    await c.answer()


@router.message(St.add_admin)
async def admin_add_done(m: Message, state: FSMContext, bot: Bot):
    uid = ref_from_message(m)
    if not uid:
        return await m.answer("Не нашёл пользователя. Пришлите числовой ID.")
    res = db.add_admin(uid, m.from_user.id)
    await state.clear()
    if res != "ok":
        return await m.answer("⚠️ " + res, reply_markup=ADMIN_KB)
    await m.answer(f"✅ <code>{uid}</code> теперь админ.", reply_markup=ADMIN_KB)
    try:
        await bot.send_message(uid, "🛡 Вам выданы права администратора.", reply_markup=user_kb(uid))
    except Exception:  # пользователь мог не запускать бота
        pass


@router.callback_query(F.data.startswith("adr:"))
async def admin_rm_ask(c: CallbackQuery):
    uid = int(c.data.split(":")[1])
    await c.message.answer(f"Удалить админа <code>{uid}</code>?",
                           reply_markup=ikb([[("✅ Да, удалить", f"adrok:{uid}"), ("Нет", "noop")]]))
    await c.answer()


@router.callback_query(F.data.startswith("adrok:"))
async def admin_rm(c: CallbackQuery, bot: Bot):
    uid = int(c.data.split(":")[1])
    res = db.remove_admin(uid, c.from_user.id)
    if res != "ok":
        return await c.answer(res, show_alert=True)
    await c.message.edit_text(f"✅ Админ <code>{uid}</code> удалён.")
    try:
        await bot.send_message(uid, "Права администратора сняты.", reply_markup=user_kb(uid))
    except Exception:
        pass
    await c.answer()


@router.callback_query(F.data == "noop")
async def noop(c: CallbackQuery):
    await c.message.delete()
    await c.answer("Отменено")


# ------------------------------------------------------------------ admin: broadcast
@router.message(F.text == A_BCAST)
async def a_bcast(m: Message, state: FSMContext):
    if is_admin(m):
        await state.set_state(St.bcast)
        await m.answer("Отправьте сообщение для рассылки (текст, фото, видео…).",
                       reply_markup=CANCEL_KB)


@router.message(St.bcast)
async def bcast_got(m: Message, state: FSMContext):
    if not is_admin(m):
        return
    await state.update_data(chat=m.chat.id, mid=m.message_id)
    await state.set_state(St.bcast_confirm)
    n = len(db.all_user_ids())
    await m.answer(f"Разослать это сообщение {n} пользователям?",
                   reply_markup=ikb([[("✅ Отправить", "bc:yes"), ("❌ Отмена", "bc:no")]]))


@router.callback_query(St.bcast_confirm, F.data.startswith("bc:"))
async def bcast_go(c: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    if c.data == "bc:no":
        await c.message.edit_text("Рассылка отменена.")
        return await c.answer()
    await c.message.edit_text("📢 Рассылка запущена…")
    ok = fail = 0
    for uid in db.all_user_ids():
        try:
            await bot.copy_message(uid, data["chat"], data["mid"])
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await c.message.answer(f"📢 Готово: доставлено {ok}, ошибок {fail}.", reply_markup=ADMIN_KB)
    await c.answer()


# ------------------------------------------------------------------ admin: settings
def settings_view():
    lim = int(db.get("daily_limit", 0))
    text = (f"⚙️ <b>Настройки</b>\n📦 Макс. размер файла: <b>{db.get('max_mb')} МБ</b> "
            f"(предел сервера {HARD_MAX_MB} МБ)\n📅 Лимит загрузок в день на пользователя: "
            f"<b>{lim or 'без лимита'}</b>\n🔐 Режим доступа: "
            f"<b>{'для всех' if db.get('access_mode') == 'all' else 'только список'}</b>")
    return text, ikb([[("📦 Изменить размер", "set:max"), ("📅 Изменить лимит", "set:lim")],
                      [("🔁 Режим доступа", "set:mode")]])


@router.message(F.text == A_SET)
async def a_set(m: Message):
    if is_admin(m):
        t, k = settings_view()
        await m.answer(t, reply_markup=k)


@router.callback_query(F.data.startswith("set:"))
async def set_cb(c: CallbackQuery, state: FSMContext):
    if not is_admin(c):
        return await c.answer()
    what = c.data[4:]
    if what == "mode":
        db.set("access_mode", "allowlist" if db.get("access_mode") == "all" else "all")
        t, k = settings_view()
        await c.message.edit_text(t, reply_markup=k)
    elif what == "max":
        await state.set_state(St.set_max)
        await c.message.answer(f"Новый лимит в МБ (1–{HARD_MAX_MB}):", reply_markup=CANCEL_KB)
    else:
        await state.set_state(St.set_limit)
        await c.message.answer("Загрузок в день на пользователя (0 = без лимита):",
                               reply_markup=CANCEL_KB)
    await c.answer()


@router.message(StateFilter(St.set_max, St.set_limit))
async def set_val(m: Message, state: FSMContext):
    if not is_admin(m):
        return
    st = await state.get_state()
    try:
        v = int((m.text or "").strip())
    except ValueError:
        return await m.answer("Нужно число.")
    if st == St.set_max.state:
        if not 1 <= v <= HARD_MAX_MB:
            return await m.answer(f"Допустимо 1–{HARD_MAX_MB}.")
        db.set("max_mb", v)
    else:
        if v < 0:
            return await m.answer("Не меньше 0.")
        db.set("daily_limit", v)
    await state.clear()
    t, _ = settings_view()
    await m.answer("✅ Сохранено\n\n" + t, reply_markup=ADMIN_KB)


# ------------------------------------------------------------------ admin: queue / logs / maintenance
def queue_view():
    if not jobs and not any(user_queues.values()):
        return "📋 Очередь пуста.", None
    lines, btns = [], []
    for jid, j in jobs.items():
        lines.append(f"▶️ {j['uid']} {j['code']} {j['status']}\n{html.escape(j['url'][:60])}")
        btns.append([(f"⛔ Отменить {j['uid']} {j['code']}", f"qc:{jid}")])
    for uid, q in user_queues.items():
        for item in q:
            lines.append(f"⏳ {uid} {item['code']} (в очереди)")
    return "📋 <b>Очередь</b>\n\n" + "\n".join(lines), ikb(btns) if btns else None


@router.message(F.text == A_QUEUE)
async def a_queue(m: Message):
    if is_admin(m):
        t, k = queue_view()
        await m.answer(t, reply_markup=k, disable_web_page_preview=True)


@router.callback_query(F.data.startswith("qc:"))
async def q_cancel(c: CallbackQuery):
    if not is_admin(c):
        return await c.answer()
    j = jobs.get(c.data[3:])
    if j and j.get("task"):
        j["task"].cancel()
        await c.answer("Отменено")
    else:
        await c.answer("Задача уже завершена")


@router.message(F.text == A_LOGS)
async def a_logs(m: Message):
    if not is_admin(m):
        return
    try:
        lines = LOG_FILE.read_text(errors="replace").splitlines()[-25:]
    except OSError:
        lines = []
    errs = db.last_errors(5)
    etext = "\n".join(f"• {time.strftime('%d.%m %H:%M', time.localtime(e['ts']))} {e['user_id']}: "
                      f"{html.escape((e['error'] or '')[:120])}" for e in errs) or "—"
    body = html.escape("\n".join(lines))[-3000:]
    await m.answer(f"📜 <b>Последние ошибки загрузок</b>\n{etext}\n\n<b>Лог</b>\n<pre>{body or '—'}</pre>",
                   reply_markup=ADMIN_KB)


async def update_ytdlp() -> str:
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pip", "install", "-U", "--quiet", "yt-dlp",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = await proc.communicate()
    ver = subprocess.run([sys.executable, "-m", "yt_dlp", "--version"],
                         capture_output=True, text=True).stdout.strip()
    return f"код {proc.returncode}, версия yt-dlp: {ver}\n{out.decode(errors='replace')[-500:]}"


@router.message(Command("update"))
@router.message(F.text == A_UPD)
async def a_update(m: Message):
    if not is_admin(m):
        return
    msg = await m.answer("🔄 Обновляю yt-dlp…")
    await msg.edit_text("✅ " + html.escape(await update_ytdlp()) +
                        "\nНовая версия применится после перезапуска (♻️).")


@router.message(F.text == A_COOK)
async def a_cookies(m: Message, state: FSMContext):
    if not is_admin(m):
        return
    exists = Path(COOKIES_FILE).exists()
    await state.set_state(St.cookies)
    await m.answer(f"🍪 Текущий файл: {'есть' if exists else 'нет'} (<code>{COOKIES_FILE}</code>)\n"
                   "Отправьте cookies.txt (формат Netscape) документом.", reply_markup=CANCEL_KB)


@router.message(St.cookies, F.document)
async def cookies_got(m: Message, state: FSMContext, bot: Bot):
    if not is_admin(m):
        return
    if m.document.file_size and m.document.file_size > 5_000_000:
        return await m.answer("Слишком большой файл.")
    tmp = COOKIES_FILE + ".tmp"
    await bot.download(m.document, destination=tmp)
    head = Path(tmp).read_text(errors="replace")[:2000]
    if "\t" not in head:
        os.remove(tmp)
        return await m.answer("Это не похоже на cookies.txt в формате Netscape.")
    os.replace(tmp, COOKIES_FILE)
    os.chmod(COOKIES_FILE, 0o600)
    await state.clear()
    await m.answer("✅ Cookies сохранены.", reply_markup=ADMIN_KB)


@router.message(F.text == A_RESTART)
async def a_restart(m: Message):
    if not is_admin(m):
        return
    await m.answer("♻️ Перезапускаюсь… (systemd поднимет бота заново)")
    log.info("restart requested by %s", m.from_user.id)
    asyncio.get_running_loop().call_later(1, lambda: os._exit(3))


# ------------------------------------------------------------------ downloading
def ydl_base() -> dict:
    o = {"quiet": True, "no_warnings": True, "noprogress": True, "socket_timeout": 30,
         "restrictfilenames": True}
    if Path(COOKIES_FILE).exists():
        o["cookiefile"] = COOKIES_FILE
    return o


def extract(url: str) -> dict:
    with yt_dlp.YoutubeDL({**ydl_base(), "extract_flat": "in_playlist"}) as y:
        return y.extract_info(url, download=False)


@router.message(F.text)
async def on_link(m: Message, bot: Bot):
    uid = m.from_user.id
    if not has_access(uid):
        return await m.answer(f"⛔ Доступ закрыт. Ваш ID: <code>{uid}</code>")
    url = H.extract_url(m.text)
    if not url:
        return await m.answer("Пришлите ссылку (http/https). Меню — внизу 👇",
                              reply_markup=user_kb(uid))
    lim = int(db.get("daily_limit", 0))
    if lim and not db.is_admin(uid) and db.today_count(uid) >= lim:
        return await m.answer(f"⏳ Дневной лимит ({lim}) исчерпан. Попробуйте завтра.")
    wait = await m.answer("🔎 Получаю информацию…")
    try:
        info = await asyncio.to_thread(extract, url)
    except Exception as e:  # noqa: BLE001
        if H.is_direct_file(url):
            info = {"title": url.rsplit("/", 1)[-1], "formats": [], "direct": True}
        else:
            return await wait.edit_text(H.human_error(str(e)))
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e][:PLAYLIST_LIMIT]
        if not entries:
            return await wait.edit_text("Плейлист пуст или недоступен.")
        tok = uuid.uuid4().hex[:10]
        pending[tok] = {"urls": [e.get("url") or e.get("webpage_url") for e in entries],
                        "title": info.get("title")}
        return await wait.edit_text(
            f"📃 Плейлист «{html.escape(info.get('title') or '')}»: "
            f"{info.get('playlist_count') or len(info.get('entries') or [])} шт.\n"
            f"Могу скачать первые {len(entries)}:",
            reply_markup=ikb([[("🎬 Видео 720p", f"pl:{tok}:v720"), ("🎵 MP3 192", f"pl:{tok}:a192")],
                              [("❌ Нет", "noop")]]))
    tok = uuid.uuid4().hex[:10]
    pending[tok] = {"url": url, "info": info}
    if info.get("direct"):
        opts = [("file", "📄 Скачать файл")]
    else:
        opts = H.build_options(info, max_bytes())
    rows, row = [], []
    for code, label in opts:
        row.append((label, f"dl:{tok}:{code}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    cap = (f"<b>{html.escape(info.get('title') or 'Без названия')}</b>\n"
           f"⏱ {H.fmt_duration(info.get('duration'))}"
           + (f" · 👤 {html.escape(info.get('uploader') or '')}" if info.get("uploader") else "")
           + "\n\nВыберите качество:")
    await wait.delete()
    thumb = info.get("thumbnail")
    if thumb:
        try:
            return await m.answer_photo(thumb, caption=cap, reply_markup=ikb(rows))
        except Exception:
            pass
    await m.answer(cap, reply_markup=ikb(rows))


@router.callback_query(F.data.startswith(("dl:", "pl:")))
async def on_choice(c: CallbackQuery, bot: Bot):
    kind, tok, code = c.data.split(":", 2)
    p = pending.pop(tok, None)
    if not p:
        return await c.answer("Ссылка устарела, пришлите заново.", show_alert=True)
    urls = p["urls"] if kind == "pl" else [p["url"]]
    uid = c.from_user.id
    for u in urls:
        user_queues[uid].append({"url": u, "code": code, "chat": c.message.chat.id})
    await c.answer(f"Добавлено в очередь: {len(urls)}")
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if uid not in user_workers or user_workers[uid].done():
        user_workers[uid] = asyncio.create_task(worker(uid, bot))


async def worker(uid: int, bot: Bot):
    q = user_queues[uid]
    while q:
        item = q.popleft()
        jid = uuid.uuid4().hex[:8]
        jobs[jid] = {"uid": uid, "url": item["url"], "code": item["code"], "status": "ожидание"}
        task = asyncio.create_task(run_job(jid, item, bot))
        jobs[jid]["task"] = task
        try:
            await task
        except asyncio.CancelledError:
            await bot.send_message(item["chat"], "⛔ Загрузка отменена администратором.")
        finally:
            jobs.pop(jid, None)


def direct_download(url: str, dest: Path, limit: int, hook) -> Path:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 (url проверен)
        total = int(r.headers.get("Content-Length") or 0)
        if total and total > limit:
            raise ValueError("file is too big")
        name = H.is_direct_file(url) and url.rsplit("/", 1)[-1].split("?")[0] or "file.bin"
        path = dest / name
        done = 0
        with open(path, "wb") as f:
            while chunk := r.read(1 << 16):
                done += len(chunk)
                if done > limit:
                    raise ValueError("file is too big")
                f.write(chunk)
                hook({"status": "downloading", "downloaded_bytes": done, "total_bytes": total})
    return path


async def run_job(jid: str, item: dict, bot: Bot):
    url, code, chat = item["url"], item["code"], item["chat"]
    uid = jobs[jid]["uid"]
    limit = max_bytes()
    status = await bot.send_message(chat, "⏳ В очереди…", disable_web_page_preview=True)
    tmp = Path(tempfile.mkdtemp(dir=DOWNLOAD_DIR))
    loop = asyncio.get_running_loop()
    state = {"last": 0.0, "text": ""}
    info: dict = {}

    def hook(d):
        if d.get("status") != "downloading":
            return
        now = time.monotonic()
        if now - state["last"] < 3:
            return
        state["last"] = now
        done = d.get("downloaded_bytes") or 0
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        if total > limit * 1.05:
            raise yt_dlp.utils.DownloadError("file is too big")
        pct = f"{done * 100 / total:.0f}%" if total else ""
        bar = ("▓" * int(done * 10 / total) + "░" * (10 - int(done * 10 / total))) if total else ""
        text = f"⬇️ Скачиваю… {bar} {pct}\n{H.fmt_size(done)} / {H.fmt_size(total)}"
        if text != state["text"]:
            state["text"] = text
            asyncio.run_coroutine_threadsafe(_safe_edit(status, text), loop)

    try:
        async with sem:
            jobs[jid]["status"] = "загрузка"
            await _safe_edit(status, "⬇️ Начинаю загрузку…")
            if code == "file":
                path = await asyncio.to_thread(direct_download, url, tmp, limit, hook)
            else:
                is_audio = code.startswith("a")
                outtmpl = H.AUDIO_OUTTMPL if is_audio else "%(title).80s.%(ext)s"
                opts = {**ydl_base(), **H.ytdlp_format(code, limit),
                        "outtmpl": str(tmp / outtmpl), "progress_hooks": [hook],
                        "noplaylist": True}

                def _dl():
                    with yt_dlp.YoutubeDL(opts) as y:
                        return y.extract_info(url, download=True)
                info = await asyncio.to_thread(_dl) or {}
                if info.get("_type") == "playlist" and info.get("entries"):
                    info = next((e for e in info["entries"] if e), {}) or {}
                files = [p for p in tmp.iterdir() if p.is_file() and not p.name.endswith(".part")
                         and p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp")]
                if not files:
                    raise RuntimeError("файл не получен")
                path = max(files, key=lambda p: p.stat().st_size)
            size = path.stat().st_size
            if size > limit:
                raise ValueError("file is too big")
            jobs[jid]["status"] = "отправка"
            await _safe_edit(status, f"📤 Отправляю ({H.fmt_size(size)})…")
            f = FSInputFile(path, filename=path.name)
            ext = path.suffix.lower()
            if code.startswith("a") or ext in (".mp3", ".m4a", ".ogg", ".opus"):
                performer = (info.get("artist") or info.get("uploader") or info.get("channel")
                             or "").strip() or None
                title = (info.get("track") or info.get("title") or path.stem).strip()
                nice = H.sanitize_name(f"{performer} - {title}" if performer else title) + ext
                thumb = next((p for p in tmp.iterdir()
                              if p.suffix.lower() in (".jpg", ".jpeg")), None)
                if thumb:  # Telegram: jpeg <=320px, <200 КБ
                    small = tmp / "_thumb320.jpg"
                    try:
                        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(thumb), "-vf",
                                        "scale=320:320:force_original_aspect_ratio=decrease",
                                        "-q:v", "5", str(small)], timeout=30, check=True)
                        thumb = small
                    except Exception:  # noqa: BLE001
                        pass
                await bot.send_audio(chat, FSInputFile(path, filename=nice), title=title[:64],
                                     performer=(performer or "")[:64] or None,
                                     duration=int(info["duration"]) if info.get("duration") else None,
                                     thumbnail=FSInputFile(thumb) if thumb else None,
                                     request_timeout=1800)
            elif ext in (".mp4", ".mov") and code != "file":
                await bot.send_video(chat, f, supports_streaming=True, request_timeout=1800)
            else:
                await bot.send_document(chat, f, request_timeout=1800)
            db.log_download(uid, url, code, size, True)
            await status.delete()
    except asyncio.CancelledError:
        db.log_download(uid, url, code, 0, False, "cancelled")
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("job %s failed: %s", url, e)
        db.log_download(uid, url, code, 0, False, str(e)[:500])
        await _safe_edit(status, H.human_error(str(e)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def _safe_edit(msg: Message, text: str):
    try:
        await msg.edit_text(text)
    except Exception:
        pass


# ------------------------------------------------------------------ main
async def main():
    if not BOT_TOKEN:
        sys.exit("BOT_TOKEN не задан в .env")
    session = None
    if LOCAL_API_URL:
        session = AiohttpSession(api=TelegramAPIServer.from_base(LOCAL_API_URL, is_local=True))
    bot = Bot(BOT_TOKEN, session=session, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    dp.include_router(router)
    log.info("Бот запущен; лимит %s МБ; local api: %s", db.get("max_mb"), LOCAL_API_URL or "нет")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
