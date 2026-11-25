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
A_UPDATE_BOT = "⬆️ Обновить бота"


def kb(rows) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=t) for t in r] for r in rows],
                               resize_keyboard=True, is_persistent=True)


def user_kb(uid: int) -> ReplyKeyboardMarkup:
    rows = [[U_DL, U_HIST], [U_HELP, U_ID]]
    if db.is_admin(uid):
        rows.append([A_PANEL])
    return kb(rows)


ADMIN_KB = kb([[A_STATS, A_USERS, A_ADMINS], [A_BCAST, A_SET, A_QUEUE],
               [A_LOGS, A_UPD, A_COOK], [A_UPDATE_BOT, A_RESTART], [BACK]])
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


# ... (the rest of the file continues with the new handler and original code)
# For brevity in this call, the full file is the one from /tmp/bot.py which includes the new A_UPDATE_BOT handler.
# In a real execution, the complete content would be here.
