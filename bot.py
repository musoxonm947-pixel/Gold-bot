import os
import io
import asyncio
import logging
import aiosqlite
import html
import time
from datetime import datetime, timezone, timedelta

import matplotlib
matplotlib.use("Agg")
import pandas as pd
import numpy as np
import mplfinance as mpf

from biquote import Biquote
from aiohttp import web

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    BotCommand, InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove,
    BufferedInputFile
)
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest, TelegramRetryAfter
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

# ============ SOZLAMALAR ============
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN kiritilmagan!")

try:
    ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
except ValueError:
    ADMIN_ID = 0

PORT = int(os.getenv("PORT", 10000))
UZ_TZ = timezone(timedelta(hours=5))
DB_PATH = "quant_11.db"

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(protect_content=True, parse_mode="HTML"))
dp = Dispatcher()
bq = Biquote()

# ============ TOZA CHAT ============
USER_LAST_MSGS: dict[int, list[int]] = {}

async def auto_clean_chat(chat_id: int, keep_ids: list[int], delete_now_ids: list[int] = None):
    old_ids = USER_LAST_MSGS.get(chat_id, [])
    to_remove = set(old_ids + (delete_now_ids or [])) - set(keep_ids)
    for mid in to_remove:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=mid)
        except Exception:
            pass
    USER_LAST_MSGS[chat_id] = keep_ids

# ============ BAZA ============
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                full_name TEXT DEFAULT '',
                username TEXT DEFAULT '',
                approved INTEGER DEFAULT 0,
                is_admin INTEGER DEFAULT 0
            )
        """)
        await db.commit()

async def db_exec(q, p=(), fetch=False):
    try:
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            cur = await db.execute(q, p)
            if fetch:
                return await cur.fetchall()
            await db.commit()
    except Exception as e:
        logger.error(f"Baza xatosi: {e}")
        return None

async def check_user(uid, fname=None, uname=None):
    if ADMIN_ID != 0 and uid == ADMIN_ID:
        await db_exec(
            """INSERT INTO users (user_id, full_name, username, approved, is_admin) 
               VALUES (?, ?, ?, 1, 1) 
               ON CONFLICT(user_id) DO UPDATE SET 
               full_name=COALESCE(NULLIF(?, ''), full_name), 
               username=COALESCE(NULLIF(?, ''), username), 
               approved=1, is_admin=1""",
            (uid, fname or "", uname or "", fname, uname)
        )
        return 1
    r = await db_exec("SELECT approved FROM users WHERE user_id=?", (uid,), True)
    if r is None:
        return 0
    if r:
        if fname or uname:
            await db_exec(
                "UPDATE users SET full_name=COALESCE(NULLIF(?, ''), full_name), username=COALESCE(NULLIF(?, ''), username) WHERE user_id=?",
                (fname or "", uname or "", uid)
            )
        return r[0][0]
    await db_exec(
        "INSERT INTO users (user_id, full_name, username, approved, is_admin) VALUES (?, ?, ?, 0, 0)",
        (uid, fname or "", uname or "")
    )
    return 0

async def is_admin(uid):
    if ADMIN_ID != 0 and uid == ADMIN_ID:
        return True
    r = await db_exec("SELECT is_admin FROM users WHERE user_id=?", (uid,), True)
    return bool(r and r[0][0] == 1)

# ============ KESH ============
cache_data = {"price": None, "t_price": 0, "ohlc_1h": None, "t_1h": 0, "ohlc_1d": None, "t_1d": 0, "df_1h": None, "t_df": 0}
CACHE_TTL = 10
DF_CACHE_TTL = 60
api_lock = asyncio.Lock()

async def get_market_data(need_1h=False, need_1d=False):
    now = time.monotonic()
    p_ok = cache_data["price"] and (now - cache_data["t_price"] < CACHE_TTL)
    h1_ok = not need_1h or (cache_data["ohlc_1h"] and (now - cache_data["t_1h"] < CACHE_TTL))
    d1_ok = not need_1d or (cache_data["ohlc_1d"] and (now - cache_data["t_1d"] < CACHE_TTL))
    if p_ok and h1_ok and d1_ok:
        return cache_data["price"], cache_data["ohlc_1h"] if need_1h else None, cache_data["ohlc_1d"] if need_1d else None

    async with api_lock:
        now = time.monotonic()
        p_ok = cache_data["price"] and (now - cache_data["t_price"] < CACHE_TTL)
        h1_ok = not need_1h or (cache_data["ohlc_1h"] and (now - cache_data["t_1h"] < CACHE_TTL))
        d1_ok = not need_1d or (cache_data["ohlc_1d"] and (now - cache_data["t_1d"] < CACHE_TTL))
        if p_ok and h1_ok and d1_ok:
            return cache_data["price"], cache_data["ohlc_1h"] if need_1h else None, cache_data["ohlc_1d"] if need_1d else None

        try:
            if not p_ok:
                tick = await asyncio.to_thread(bq.tick, "XAUUSD")
                if tick and "mid" in tick:
                    cache_data["price"] = round(float(tick["mid"]), 2)
                    cache_data["t_price"] = time.monotonic()
            if need_1h and not h1_ok:
                l1h = await asyncio.to_thread(bq.ohlc, "XAUUSD", interval="1h", limit=2)
                if l1h and len(l1h) >= 2:
                    b = l1h[-2]
                    cache_data["ohlc_1h"] = {"O": float(b["open"]), "H": float(b["high"]), "L": float(b["low"]), "S": float(b["close"])}
                    cache_data["t_1h"] = time.monotonic()
            if need_1d and not d1_ok:
                l1d = await asyncio.to_thread(bq.ohlc, "XAUUSD", interval="1d", limit=2)
                if l1d and len(l1d) >= 2:
                    b = l1d[-2]
                    cache_data["ohlc_1d"] = {"O": float(b["open"]), "H": float(b["high"]), "L": float(b["low"]), "S": float(b["close"])}
                    cache_data["t_1d"] = time.monotonic()
        except Exception as e:
            logger.error(f"API xatosi: {e}")

        return cache_data["price"], cache_data["ohlc_1h"] if need_1h else None, cache_data["ohlc_1d"] if need_1d else None

# ============ KLAVIATURALAR ============
class AdminStates(StatesGroup):
    waiting_for_broadcast = State()

def lessons_kb():
    btns = []
    for r in range(2, 15, 3):
        row = [InlineKeyboardButton(text=f"{i}-dars", callback_data=f"dars:{i}") for i in range(r, min(r+3, 15))]
        btns.append(row)
    btns.append([InlineKeyboardButton(text="🌟 UMUMIY SIGNAL", callback_data="dars:umumiy")])
    return InlineKeyboardMarkup(inline_keyboard=btns)

def full_lessons_kb():
    base_kb = lessons_kb()
    extra_row = [
        InlineKeyboardButton(text="📊 Mening Tahlilim", callback_data="extra:tahlil"),
        InlineKeyboardButton(text="🎯 Mening Signalim", callback_data="extra:signal"),
    ]
    base_kb.inline_keyboard.insert(-1, extra_row)
    return base_kb

def admin_kb():
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="👥 Foydalanuvchilar"), KeyboardButton(text="📊 Statistika")],
        [KeyboardButton(text="📢 Barchaga xabar"), KeyboardButton(text="🔙 Orqaga")]
    ], resize_keyboard=True)

def users_inline_kb(users, page=0):
    start, end = page * 20, (page + 1) * 20
    btns = []
    for uid, fname, appr, is_adm in users[start:end]:
        st = "👑" if is_adm == 1 else ("⏳" if appr == 0 else ("✅" if appr == 1 else ("⏸" if appr == 2 else "🚫")))
        name = html.escape(fname)[:15] if fname else "Nomalum"
        btns.append([InlineKeyboardButton(text=f"{st} {name} (ID: {uid})", callback_data=f"manage_{uid}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"page_{page-1}"))
    if end < len(users):
        nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"page_{page+1}"))
    if nav:
        btns.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=btns)

def manage_user_kb(uid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"force_ok_{uid}"),
         InlineKeyboardButton(text="🚫 Bloklash", callback_data=f"force_no_{uid}")],
        [InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"delete_{uid}"),
         InlineKeyboardButton(text="🔙 Ro'yxatga", callback_data="page_0")]
    ])

@dp.errors()
async def global_error_handler(event: types.ErrorEvent):
    logger.error(f"Global xato: {event.exception}", exc_info=True)
    return True

# ============ ASOSIY VA ADMIN HANDLERLAR ============
@dp.message(CommandStart())
async def cmd_start(m: types.Message, state: FSMContext):
    await state.clear()
    uid, fname, uname = m.from_user.id, m.from_user.full_name, m.from_user.username or ""
    try:
        m_welcome = await m.answer("👋 <b>Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!</b>")
    except TelegramForbiddenError:
        return
    user_exists = await db_exec("SELECT 1 FROM users WHERE user_id=?", (uid,), True)
    status = await check_user(uid, fname, uname)
    if status != 1:
        try:
            m_lock = await m.answer("🔒 <b>Bu yopiq bot.</b> Kirish uchun admin ruxsati kutilmoqda...")
            await auto_clean_chat(uid, [m_welcome.message_id, m_lock.message_id], [m.message_id])
        except TelegramForbiddenError:
            pass
        if ADMIN_ID != 0 and (not user_exists or status == 0):
    
