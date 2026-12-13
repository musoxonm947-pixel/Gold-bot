import os, asyncio, logging, aiosqlite, html, time
from datetime import datetime, timezone, timedelta
from biquote import Biquote
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from aiogram.types import BotCommand, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest, TelegramRetryAfter
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

# ============ SOZLAMALAR ============
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN kiritilmagan!")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", 10000))
UZ_TZ = timezone(timedelta(hours=5))
DB_PATH = "quant_11.db"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(protect_content=True, parse_mode="HTML"))
dp = Dispatcher()
bq = Biquote()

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
        logging.error(f"Baza xatosi: {e}")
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
                """UPDATE users SET
                   full_name=COALESCE(NULLIF(?, ''), full_name),
                   username=COALESCE(NULLIF(?, ''), username)
                   WHERE user_id=?""",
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
cache_data = {
    "price": None, "t_price": 0,
    "ohlc_1h": None, "t_1h": 0,
    "ohlc_1d": None, "t_1d": 0
}
CACHE_TTL = 10
api_lock = asyncio.Lock()

async def get_market_data(need_1h=False, need_1d=False):
    now = time.monotonic()
    p_valid = cache_data["price"] and (now - cache_data["t_price"] < CACHE_TTL)
    h1_valid = not need_1h or (cache_data["ohlc_1h"] and (now - cache_data["t_1h"] < CACHE_TTL))
    d1_valid = not need_1d or (cache_data["ohlc_1d"] and (now - cache_data["t_1d"] < CACHE_TTL))

    if p_valid and h1_valid and d1_valid:
        return (
            cache_data["price"],
            cache_data["ohlc_1h"] if need_1h else None,
            cache_data["ohlc_1d"] if need_1d else None
        )

    async with api_lock:
        now = time.monotonic()
        p_valid = cache_data["price"] and (now - cache_data["t_price"] < CACHE_TTL)
        h1_valid = not need_1h or (cache_data["ohlc_1h"] and (now - cache_data["t_1h"] < CACHE_TTL))
        d1_valid = not need_1d or (cache_data["ohlc_1d"] and (now - cache_data["t_1d"] < CACHE_TTL))

        if p_valid and h1_valid and d1_valid:
            return (
                cache_data["price"],
                cache_data["ohlc_1h"] if need_1h else None,
                cache_data["ohlc_1d"] if need_1d else None
            )

        try:
            if not p_valid:
                tick = await asyncio.to_thread(bq.tick, "XAUUSD")
                if tick and "mid" in tick:
                    cache_data["price"] = round(float(tick["mid"]), 2)
                    cache_data["t_price"] = time.monotonic()

            if need_1h and not h1_valid:
                l1h = await asyncio.to_thread(bq.ohlc, "XAUUSD", interval="1h", limit=2)
                if l1h and len(l1h) >= 2:
                    b = l1h[-2]
                    cache_data["ohlc_1h"] = {
                        "O": float(b["open"]), "H": float(b["high"]),
                        "L": float(b["low"]), "S": float(b["close"])
                    }
                    cache_data["t_1h"] = time.monotonic()

            if need_1d and not d1_valid:
                l1d = await asyncio.to_thread(bq.ohlc, "XAUUSD", interval="1d", limit=2)
                if l1d and len(l1d) >= 2:
                    b = l1d[-2]
                    cache_data["ohlc_1d"] = {
                        "O": float(b["open"]), "H": float(b["high"]),
                        "L": float(b["low"]), "S": float(b["close"])
                    }
                    cache_data["t_1d"] = time.monotonic()
        except Exception as e:
            logging.error(f"API xatosi: {e}")

        return (
            cache_data["price"],
            cache_data["ohlc_1h"] if need_1h else None,
            cache_data["ohlc_1d"] if need_1d else None
        )

# ============ KLAVIATURALAR ============
class AdminStates(StatesGroup):
    waiting_for_broadcast = State()

def lessons_kb():
    btns = [[InlineKeyboardButton(text=f"{i}-dars", callback_data=f"dars:{i}") for i in range(r, min(r+3, 15))] for r in range(2, 15, 3)]
    btns.append([InlineKeyboardButton(text="🌟 UMUMIY SIGNAL", callback_data="dars:umumiy")])
    return InlineKeyboardMarkup(inline_keyboard=btns)

def admin_kb():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👥 Foydalanuvchilar"), KeyboardButton(text="📊 Statistika")],
            [KeyboardButton(text="📢 Barchaga xabar"), KeyboardButton(text="🔙 Orqaga")]
        ],
        resize_keyboard=True
    )

def users_inline_kb(users, page=0):
    start, end = page * 20, (page + 1) * 20
    btns = []
    for uid, fname, appr, is_adm in users[start:end]:
        st = "👑" if is_adm == 1 else ("⏳" if appr == 0 else ("✅" if appr == 1 else ("⏸" if appr == 2 else "🚫")))
        name = html.escape(fname)[:15] if fname else "Noma'lum"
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
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"force_ok_{uid}"), InlineKeyboardButton(text="🚫 Bloklash", callback_data=f"force_no_{uid}")],
            [InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"delete_{uid}"), InlineKeyboardButton(text="🔙 Ro'yxatga", callback_data="page_0")]
        ]
    )

@dp.errors()
async def global_error_handler(event: types.ErrorEvent):
    logging.error(f"Global xato: {event.exception}")
    return True

# ============ HANDLERLAR ============
@dp.message(CommandStart())
async def cmd_start(m: types.Message, state: FSMContext):
    await state.clear()
    uid, fname, uname = m.from_user.id, m.from_user.full_name, m.from_user.username or ""
    try:
        await m.answer("👋 <b>Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!</b>")
    except TelegramForbiddenError:
        return

    user_exists = await db_exec("SELECT 1 FROM users WHERE user_id=?", (uid,), True)
    status = await check_user(uid, fname, uname)

    if status != 1:
        try:
            await m.answer("🔒 <b>Bu yopiq bot.</b> Kirish uchun admin ruxsati kutilmoqda...")
        except TelegramForbiddenError:
            pass
        if ADMIN_ID != 0 and (not user_exists or status == 0):
            kb = InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"ok_{uid}"), InlineKeyboardButton(text="❌ Rad", callback_data=f"no_{uid}")]]
            )
            try:
                await bot.send_message(
                    ADMIN_ID,
                    f"🆕 <b>So'rov:</b> {html.escape(fname)} (@{html.escape(uname)})\nID: <code>{uid}</code>",
                    reply_markup=kb,
                    protect_content=False
                )
            except Exception:
                pass
        return

    try:
        if await is_admin(uid):
            await m.answer("Kerakli darsni tanlang:", reply_markup=lessons_kb())
            await m.answer("🛠 <b>Admin panel</b>", reply_markup=admin_kb())
        else:
            await m.answer("Kerakli darsni tanlang:", reply_markup=lessons_kb())
    except TelegramForbiddenError:
        pass

@dp.message(F.text == "👥 Foydalanuvchilar")
async def admin_users(m: types.Message):
                    
