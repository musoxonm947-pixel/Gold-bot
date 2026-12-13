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

# ============ HANDLERLAR ============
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
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"ok_{uid}"), InlineKeyboardButton(text="❌ Rad", callback_data=f"no_{uid}")]])
            try:
                await bot.send_message(ADMIN_ID, f"🆕 <b>So'rov:</b> {html.escape(fname)} (@{html.escape(uname)})\nID: <code>{uid}</code>", reply_markup=kb, protect_content=False)
            except Exception as e:
                logger.error(f"Adminga xabar yuborishda xato: {e}")
        return
    try:
        m_menu = await m.answer("🏠 <b>Asosiy menyu</b>\n\nQuyidagi bo'limlardan birini tanlang:", reply_markup=full_lessons_kb())
        await auto_clean_chat(uid, [m_menu.message_id], [m.message_id, m_welcome.message_id])
    except TelegramForbiddenError:
        pass

@dp.message(Command("admin"))
async def cmd_admin(m: types.Message, state: FSMContext):
    if not await is_admin(m.from_user.id):
        await m.answer("⛔️ Siz admin emassiz.")
        return
    await state.clear()
    msg = await m.answer("👑 <b>Admin panel</b>\n\nQuyidagi bo'limlardan birini tanlang:", reply_markup=admin_kb())
    await auto_clean_chat(m.from_user.id, [msg.message_id], [m.message_id])

@dp.message(F.text == "🔙 Orqaga")
async def admin_back(m: types.Message, state: FSMContext):
    await state.clear()
    msg = await m.answer("🏠 <b>Asosiy menyu</b>\n\nQuyidagi bo'limlardan birini tanlang:", reply_markup=full_lessons_kb())
    await auto_clean_chat(m.from_user.id, [msg.message_id], [m.message_id])

@dp.message(F.text == "👥 Foydalanuvchilar")
async def admin_users(m: types.Message):
    if not await is_admin(m.from_user.id):
        return
    users = await db_exec("SELECT user_id, full_name, approved, is_admin FROM users ORDER BY user_id", fetch=True) or []
    if not users:
        msg = await m.answer("Foydalanuvchilar topilmadi.", reply_markup=admin_kb())
        await auto_clean_chat(m.from_user.id, [msg.message_id], [m.message_id])
        return
    msg = await m.answer(f"👥 <b>Foydalanuvchilar ro'yxati</b> (Jami: {len(users)})", reply_markup=users_inline_kb(users, 0))
    await auto_clean_chat(m.from_user.id, [msg.message_id], [m.message_id])

@dp.message(F.text == "📊 Statistika")
async def admin_stats(m: types.Message):
    if not await is_admin(m.from_user.id):
        return
    total = await db_exec("SELECT COUNT(*) FROM users", fetch=True) or [[0]]
    approved = await db_exec("SELECT COUNT(*) FROM users WHERE approved=1", fetch=True) or [[0]]
    pending = await db_exec("SELECT COUNT(*) FROM users WHERE approved=0", fetch=True) or [[0]]
    msg = await m.answer(f"📊 <b>Statistika</b>\n\n"
                   f"👥 Jami: {total[0][0]}\n"
                   f"✅ Tasdiqlangan: {approved[0][0]}\n"
                   f"⏳ Kutilayotgan: {pending[0][0]}", reply_markup=admin_kb())
    await auto_clean_chat(m.from_user.id, [msg.message_id], [m.message_id])

@dp.message(F.text == "📢 Barchaga xabar")
async def admin_broadcast_start(m: types.Message, state: FSMContext):
    if not await is_admin(m.from_user.id):
        return
    await state.set_state(AdminStates.waiting_for_broadcast)
    msg = await m.answer("📢 <b>Barchaga yuboriladigan xabarni kiriting:</b>\n\nBekor qilish uchun /cancel yuboring.", reply_markup=ReplyKeyboardRemove())
    await auto_clean_chat(m.from_user.id, [msg.message_id], [m.message_id])

@dp.message(Command("cancel"))
async def cmd_cancel(m: types.Message, state: FSMContext):
    await state.clear()
    msg = await m.answer("Bekor qilindi.", reply_markup=admin_kb() if await is_admin(m.from_user.id) else full_lessons_kb())
    await auto_clean_chat(m.from_user.id, [msg.message_id], [m.message_id])

@dp.message(AdminStates.waiting_for_broadcast)
async def admin_broadcast_send(m: types.Message, state: FSMContext):
    await state.clear()
    if not await is_admin(m.from_user.id):
        return
    users = await db_exec("SELECT user_id FROM users WHERE approved=1", fetch=True) or []
    sent, failed = 0, 0
    msg = await m.answer("⏳ Xabar yuborilmoqda...")
    for (uid,) in users:
        try:
            await m.copy_to(chat_id=uid)
            sent += 1
            await asyncio.sleep(0.05)
        except TelegramForbiddenError:
            failed += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except Exception:
            failed += 1
    await msg.edit_text(f"✅ Yuborildi: {sent}\n❌ Xato: {failed}", reply_markup=admin_kb())

@dp.callback_query(F.data.startswith("ok_"))
async def cb_approve_user(c: types.CallbackQuery):
    if not await is_admin(c.from_user.id):
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return
    uid = int(c.data.split("_")[1])
    await db_exec("UPDATE users SET approved=1 WHERE user_id=?", (uid,))
    await c.message.edit_text(f"✅ Foydalanuvchi {uid} tasdiqlandi.")
    await c.answer("Tasdiqlandi")
    try:
        menu_msg = await bot.send_message(uid, "🎉 <b>Tabriklaymiz! Admin sizga ruxsat berdi.</b>\n\n🏠 Asosiy menyu:", reply_markup=full_lessons_kb())
        USER_LAST_MSGS[uid] = [menu_msg.message_id]
    except Exception as e:
        logger.error(f"Ruxsat berilganda xabar yuborishda xato: {e}")

@dp.callback_query(F.data.startswith("no_"))
async def cb_reject_user(c: types.CallbackQuery):
    if not await is_admin(c.from_user.id):
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return
    uid = int(c.data.split("_")[1])
    await db_exec("UPDATE users SET approved=2 WHERE user_id=?", (uid,))
    await c.message.edit_text(f"🚫 Foydalanuvchi {uid} rad etildi.")
    await c.answer("Rad etildi")

@dp.callback_query(F.data.startswith("force_ok_"))
async def cb_force_ok(c: types.CallbackQuery):
    if not await is_admin(c.from_user.id):
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return
    uid = int(c.data.split("_")[2])
    await db_exec("UPDATE users SET approved=1 WHERE user_id=?", (uid,))
    await c.answer("✅ Tasdiqlandi")
    await c.message.edit_reply_markup(reply_markup=manage_user_kb(uid))
    try:
        menu_msg = await bot.send_message(uid, "🎉 <b>Admin sizga ruxsat berdi.</b>\n\n🏠 Asosiy menyu:", reply_markup=full_lessons_kb())
        USER_LAST_MSGS[uid] = [menu_msg.message_id]
    except Exception:
        pass

@dp.callback_query(F.data.startswith("force_no_"))
async def cb_force_no(c: types.CallbackQuery):
    if not await is_admin(c.from_user.id):
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return
    uid = int(c.data.split("_")[2])
    await db_exec("UPDATE users SET approved=2 WHERE user_id=?", (uid,))
    await c.answer("🚫 Bloklandi")
    await c.message.edit_reply_markup(reply_markup=manage_user_kb(uid))

@dp.callback_query(F.data.startswith("delete_"))
async def cb_delete_user(c: types.CallbackQuery):
    if not await is_admin(c.from_user.id):
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return
    uid = int(c.data.split("_")[1])
    await db_exec("DELETE FROM users WHERE user_id=?", (uid,))
    await c.answer("🗑 O'chirildi")
    users = await db_exec("SELECT user_id, full_name, approved, is_admin FROM users ORDER BY user_id", fetch=True) or []
    await c.message.edit_text(f"👥 <b>Foydalanuvchilar</b> (Jami: {len(users)})", reply_markup=users_inline_kb(users, 0))

@dp.callback_query(F.data.startswith("page_"))
async def cb_page(c: types.CallbackQuery):
    if not await is_admin(c.from_user.id):
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return
    page = int(c.data.split("_")[1])
    users = await db_exec("SELECT user_id, full_name, approved, is_admin FROM users ORDER BY user_id", fetch=True) or []
    await c.message.edit_reply_markup(reply_markup=users_inline_kb(users, page))
    await c.answer()

@dp.callback_query(F.data.startswith("manage_"))
async def cb_manage(c: types.CallbackQuery):
    if not await is_admin(c.from_user.id):
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return
    uid = int(c.data.split("_")[1])
    r = await db_exec("SELECT full_name, approved FROM users WHERE user_id=?", (uid,), True)
    if not r:
        await c.answer("Foydalanuvchi topilmadi", show_alert=True)
        return
    fname, appr = r[0]
    status_text = "✅ Tasdiqlangan" if appr == 1 else ("⏳ Kutilmoqda" if appr == 0 else ("⏸ To'xtatilgan" if appr == 2 else "🚫 Bloklangan"))
    await c.message.edit_text(f"👤 <b>{html.escape(fname or 'Nomalum')}</b>\nID: <code>{uid}</code>\nHolat: {status_text}", reply_markup=manage_user_kb(uid))
    await c.answer()

# ============ DARSLAR VA TAHLIL ============
LESSON_NAMES = {
    2: "Trend tushunchasi",
    3: "Qo'llab-quvvatlash va Qarshilik",
    4: "Shamlar (Candlestick) tahlili",
    5: "Indikatorlar",
    6: "Risk menejmenti",
    7: "Stop-Loss va Take-Profit",
    8: "Savdo psixologiyasi",
    9: "Order turlari",
    10: "Treyder kun tartibi",
    11: "XAUUSD (Oltin) spetsifikasi",
    12: "Yangiliklar ta'siri",
    13: "Savdo jurnali",
    14: "Xulosa va amaliyot",
}

async def build_signal_text(price, h1, d1, lesson_title=None):
    if h1['S'] > h1['O']:
        signal, emoji = "BUY (Sotib olish)", "🟢"
        sl = round(price - 5, 2)
        tp = round(price + 10, 2)
        zone = f"🟢 BUY zonasi: {round(price - 2, 2)} — {price}"
    else:
        signal, emoji = "SELL (Sotish)", "🔴"
        sl = round(price + 5, 2)
        tp = round(price - 10, 2)
        zone = f"🔴 SELL zonasi: {price} — {round(price + 2, 2)}"

    head = f"📘 <b>{lesson_title}</b>\n\n" if lesson_title else ""
    return (
        f"{head}"
        f"💰 Joriy narx: <b>{price}</b>\n"
        f"{emoji} Signal: <b>{signal}</b>\n"
        f"{zone}\n"
        f"🛑 Stop-Loss: {sl}\n"
        f"✅ Take-Profit: {tp}\n"
        f"🕐 1H: O={h1['O']} H={h1['H']} L={h1['L']} C={h1['S']}\n"
        f"📅 1D: O={d1['O']} H={d1['H']} L={d1['L']} C={d1['S']}\n\n"
        f"⏰ {datetime.now(UZ_TZ).strftime('%Y-%m-%d %H:%M:%S')} (UZT)"
    )

@dp.callback_query(F.data.startswith("dars:"))
async def cb_lesson(c: types.CallbackQuery):
    uid = c.from_user.id
    if await check_user(uid) != 1:
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True) 
        return

    key = c.data.split(":")[1]

    if key == "umumiy":
        price, h1, d1 = await get_market_data(need_1h=True, need_1d=True)
        if price is None or not h1 or not d1:
            msg = await c.message.answer("⚠️ Bozor ma'lumotlarini olishda xato.", reply_markup=full_lessons_kb())
            await auto_clean_chat(uid, [msg.message_id], [c.message.message_id])
            await c.answer()
            return

        text = "🌟 <b>UMUMIY SIGNAL (XAUUSD)</b>\n\n" + await build_signal_text(price, h1, d1)
        msg = await c.message.answer(text, reply_markup=full_lessons_kb())
        await auto_clean_chat(uid, [msg.message_id], [c.message.message_id])

    else:
        try:
            num = int(key)
        except ValueError:
            await c.answer("Noto'g'ri dars raqami", show_alert=True)
            return

        title = LESSON_NAMES.get(num, f"{num}-dars")
        price, h1, d1 = await get_market_data(need_1h=True, need_1d=True)
        if price is None or not h1 or not d1:
            msg = await c.message.answer("⚠️ Bozor ma'lumotlarini olishda xato.", reply_markup=full_lessons_kb())
            await auto_clean_chat(uid, [msg.message_id], [c.message.message_id])
            await c.answer()
            return

        text = await build_signal_text(price, h1, d1, lesson_title=f"{num}-dars: {title}")
        msg = await c.message.answer(text, reply_markup=full_lessons_kb())
        await auto_clean_chat(uid, [msg.message_id], [c.message.message_id])

    await c.answer()


# ============ MENING TAHLILIM VA MENING SIGNALIM ============
def _make_chart(raw_data: list, kind: str) -> tuple[io.BytesIO, str]:
    df = pd.DataFrame(raw_data)
    col_map = {col: str(col).capitalize() for col in df.columns if str(col).lower() in ("open", "high", "low", "close")}
    df.rename(columns=col_map, inplace=True)
    for col in ["Open", "High", "Low", "Close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df.dropna(subset=["Open", "High", "Low", "Close"], inplace=True)
    df.index = pd.date_range(end=datetime.now(UZ_TZ), periods=len(df), freq="1h")

    df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()

    delta = df["Close"].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df["RSI"] = (100 - (100 / (1 + (gain / loss.replace(0, np.nan))))).fillna(50)

    tr = np.max(pd.concat([
        df["High"] - df["Low"],
        np.abs(df["High"] - df["Close"].shift()),
        np.abs(df["Low"] - df["Close"].shift())
    ], axis=1), axis=1)
    df["ATR"] = tr.rolling(14).mean().bfill()

    last = df.iloc[-1]
    price = float(last["Close"])
    ema20, ema50 = float(last["EMA20"]), float(last["EMA50"])
    rsi, atr = float(last["RSI"]), float(last["ATR"])
    res = float(df.tail(50)["High"].max())
    sup = float(df.tail(50)["Low"].min())
    time_str = datetime.now(UZ_TZ).strftime("%Y-%m-%d %H:%M:%S")

    if kind == "tahlil":
        trend = "🟢 O‘SUVCHI (Bullish)" if price > ema20 > ema50 else ("🔴 TUSHUVCHI (Bearish)" if price < ema20 < ema50 else "🟡 YONBOSH (Range)")
        plot_df = df.tail(55)
        apds = [
            mpf.make_addplot(plot_df["EMA20"], color="#2962FF", width=1.2),
            mpf.make_addplot(plot_df["EMA50"], color="#FF6D00", width=1.2),
        ]
        hlines = dict(hlines=[res, sup], colors=["#EF5350", "#26A69A"], linestyle="--", linewidths=1.2)
        buf = io.BytesIO()
        mpf.plot(plot_df, type="candle", style="charles", title="XAUUSD (1H) - Mening Tahlilim", ylabel="Narx ($)", addplot=apds, hlines=hlines, volume=False, savefig=dict(fname=buf, dpi=130, bbox_inches="tight"))
        buf.seek(0)
        caption = (
            f"📊 <b>MENING TAHLILIM (XAUUSD)</b>\n\n"
            f"💰 Joriy narx: <b>{price:.2f}</b>\n"
            f"📈 Trend: <b>{trend}</b>\n"
            f"📉 RSI (14): <b>{rsi:.1f}</b>\n"
            f"⚡ ATR: <b>{atr:.2f}</b>\n"
            f"🔺 Qarshilik (High): <b>{res:.2f}</b>\n"
            f"🔻 Qo‘llab-quvvatlash (Low): <b>{sup:.2f}</b>\n\n"
            f"⏰ {time_str} (UZT)"
        )
        return buf, caption

    sl_dist = max(atr * 1.5, 4.0)
    if price > ema20 > ema50 and 42 <= rsi <= 68:
        direction = "BUY (Sotib olish) 🟢"
        entry, sl = price, price - sl_dist
        tp1, tp2, tp3 = entry + sl_dist * 1.5, entry + sl_dist * 2.2, entry + sl_dist * 3.0
    elif price < ema20 < ema50 and 32 <= rsi <= 58:
        direction = "SELL (Sotish) 🔴"
        entry, sl = price, price + sl_dist
        tp1, tp2, tp3 = entry - sl_dist * 1.5, entry - sl_dist * 2.2, entry - sl_dist * 3.0
    else:
        buf = io.BytesIO()
        mpf.plot(df.tail(50), type="candle", style="charles", title="XAUUSD - Kutish Rejimi", ylabel="Narx ($)", volume=False, savefig=dict(fname=buf, dpi=130, bbox_inches="tight"))
        buf.seek(0)
        caption = (
            f"⏳ <b>MENING SIGNALIM — KUTISH REJIMI</b>\n\n"
            f"💰 Joriy narx: <b>{price:.2f}</b> | RSI: <b>{rsi:.1f}</b>\n"
            f"⚠️ Bozorda aniq trend tasdiqlanmadi. Depozitni asrash uchun sun'iy signal berilmadi.\n\n"
            f"⏰ {time_str} (UZT)"
        )
        return buf, caption

    buf = io.BytesIO()
    hlines = dict(hlines=[entry, sl, tp1, tp3], colors=["#2962FF", "#D50000", "#00C853", "#00E676"], linestyle=["-", "--", ":", "-."], linewidths=1.4)
    mpf.plot(df.tail(50), type="candle", style="charles", title=f"XAUUSD: {direction}", ylabel="Narx ($)", hlines=hlines, volume=False, savefig=dict(fname=buf, dpi=130, bbox_inches="tight"))
    buf.seek(0)
    caption = (
        f"🎯 <b>MENING SIGNALIM: {direction}</b>\n\n"
        f"📥 Entry: <b>{entry:.2f}</b>\n"
        f"🛑 Stop-Loss: <b>{sl:.2f}</b>\n"
        f"✅ TP 1: <b>{tp1:.2f}</b>\n"
        f"✅ TP 2: <b>{tp2:.2f}</b>\n"
        f"🏆 TP 3 (1:3 R:R): <b>{tp3:.2f}</b>\n\n"
        f"⏰ {time_str} (UZT)"
    )
    return buf, caption


@dp.callback_query(F.data.startswith("extra:"))
async def cb_extra(c: types.CallbackQuery):
    uid = c.from_user.id
    if await check_user(uid) != 1:
        await c.answer("⛔️ Ruxsat yo'q", show_alert=True)
        return

    kind = c.data.split(":")[1]
    await c.answer("⏳ Grafik va tahlil tayyorlanmoqda...")
    wait_msg = await c.message.answer("⏳ <i>Bozor ma'lumotlari yuklanmoqda...</i>")

    try:
        raw_data = await asyncio.to_thread(bq.ohlc, "XAUUSD", interval="1h", limit=80)
        if not raw_data or len(raw_data) < 30:
            await wait_msg.edit_text("⚠️ Bozor ma'lumotlarini olishda xato.", reply_markup=full_lessons_kb())
            await auto_clean_chat(uid, [wait_msg.message_id], [c.message.message_id])
            return

        chart_buf, caption = await asyncio.to_thread(_make_chart, raw_data, kind)
        photo = BufferedInputFile(chart_buf.read(), filename=f"{kind}.png")
        sent = await c.message.answer_photo(photo=photo, caption=caption, reply_markup=full_lessons_kb())
        await auto_clean_chat(uid, [sent.message_id], [wait_msg.message_id, c.message.message_id])

    except Exception as e:
        logger.error(f"Extra handler xatosi: {e}")
        await wait_msg.edit_text("⚠️ Grafik yaratishda xatolik yuz berdi.", reply_markup=full_lessons_kb())
        await auto_clean_chat(uid, [wait_msg.message_id], [c.message.message_id])


@dp.message()
async def clean_unknown(m: types.Message):
    uid = m.from_user.id
    if await check_user(uid) != 1:
        try:
            await m.delete()
        except Exception:
            pass
        return
    s = await m.answer("🏠 <b>Asosiy menyu</b>\n\nQuyidagi bo'limlardan birini tanlang:", reply_markup=full_lessons_kb())
    await auto_clean_chat(uid, [s.message_id], [m.message_id])


# ============ WEB SERVER VA ISHGA TUSHIRISH ============
async def health_check(request):
    return web.Response(text="OK")


async def main():
    await init_db()
    await bot.set_my_commands([
        BotCommand(command="start", description="Botni ishga tushirish"),
        BotCommand(command="admin", description="Admin panel"),
    ])

    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    logger.info("Bot ishga tushmoqda...")
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot to'xtatildi.")
        
