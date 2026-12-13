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
        await db.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, full_name TEXT DEFAULT '', username TEXT DEFAULT '', approved INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0)")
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
        await db_exec("INSERT INTO users (user_id, full_name, username, approved, is_admin) VALUES (?, ?, ?, 1, 1) ON CONFLICT(user_id) DO UPDATE SET full_name=COALESCE(NULLIF(?, ''), full_name), username=COALESCE(NULLIF(?, ''), username), approved=1, is_admin=1", (uid, fname or "", uname or "", fname, uname))
        return 1
    r = await db_exec("SELECT approved FROM users WHERE user_id=?", (uid,), True)
    if r is None:
        return 0
    if r:
        if fname or uname:
            await db_exec("UPDATE users SET full_name=COALESCE(NULLIF(?, ''), full_name), username=COALESCE(NULLIF(?, ''), username) WHERE user_id=?", (fname or "", uname or "", uid))
        return r[0][0]
    await db_exec("INSERT INTO users (user_id, full_name, username, approved, is_admin) VALUES (?, ?, ?, 0, 0)", (uid, fname or "", uname or ""))
    return 0

async def is_admin(uid):
    if ADMIN_ID != 0 and uid == ADMIN_ID:
        return True
    r = await db_exec("SELECT is_admin FROM users WHERE user_id=?", (uid,), True)
    return bool(r and r[0][0] == 1)

# ============ KESH ============
cache_data = {"price": None, "t_price": 0, "ohlc_1h": None, "t_1h": 0, "ohlc_1d": None, "t_1d": 0}
CACHE_TTL = 10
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
            logging.error(f"API xatosi: {e}")

        return cache_data["price"], cache_data["ohlc_1h"] if need_1h else None, cache_data["ohlc_1d"] if need_1d else None

# ============ KLAVIATURALAR ============
class AdminStates(StatesGroup):
    waiting_for_broadcast = State()

def lessons_kb():
    btns = [[InlineKeyboardButton(text=f"{i}-dars", callback_data=f"dars:{i}") for i in range(r, min(r+3, 15))] for r in range(2, 15, 3)]
    btns.append([InlineKeyboardButton(text="🌟 UMUMIY SIGNAL", callback_data="dars:umumiy")])
    return InlineKeyboardMarkup(inline_keyboard=btns)

def admin_kb():
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="👥 Foydalanuvchilar"), KeyboardButton(text="📊 Statistika")], [KeyboardButton(text="📢 Barchaga xabar"), KeyboardButton(text="🔙 Orqaga")]], resize_keyboard=True)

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
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"force_ok_{uid}"), InlineKeyboardButton(text="🚫 Bloklash", callback_data=f"force_no_{uid}")], [InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"delete_{uid}"), InlineKeyboardButton(text="🔙 Ro'yxatga", callback_data="page_0")]])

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
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"ok_{uid}"), InlineKeyboardButton(text="❌ Rad", callback_data=f"no_{uid}")]])
            try:
                await bot.send_message(ADMIN_ID, f"🆕 <b>So'rov:</b> {html.escape(fname)} (@{html.escape(uname)})\nID: <code>{uid}</code>", reply_markup=kb, protect_content=False)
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
    if not await is_admin(m.from_user.id):
        return
    users = await db_exec("SELECT user_id, full_name, approved, is_admin FROM users ORDER BY is_admin DESC, CASE WHEN approved = 0 THEN 1 WHEN approved = 1 THEN 2 WHEN approved = 2 THEN 3 ELSE 4 END ASC", (), True)
    if not users:
        return await m.answer("Bazada foydalanuvchilar yo'q.")
    await m.answer(f"👥 <b>Jami: {len(users)}</b>", reply_markup=users_inline_kb(users, 0), protect_content=False)
@dp.callback_query(F.data.startswith("page_"))
async def paginate_users(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q!", show_alert=True)
    try:
        page = int(cb.data.split("_")[1])
        users = await db_exec("SELECT user_id, full_name, approved, is_admin FROM users ORDER BY is_admin DESC, CASE WHEN approved = 0 THEN 1 WHEN approved = 1 THEN 2 WHEN approved = 2 THEN 3 ELSE 4 END ASC", (), True)
        await cb.message.edit_text(f"👥 <b>Jami: {len(users)}</b>", reply_markup=users_inline_kb(users, page))
    except TelegramBadRequest:
        pass
    await cb.answer()

@dp.callback_query(F.data.startswith("manage_"))
async def manage_user(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q!", show_alert=True)
    try:
        uid = int(cb.data.split("_")[1])
    except (ValueError, IndexError):
        return await cb.answer("Xato format!", show_alert=True)
    if uid == cb.from_user.id:
        return await cb.answer("⛔ O'zingizni boshqara olmaysiz!", show_alert=True)
    r = await db_exec("SELECT approved, full_name, username FROM users WHERE user_id=?", (uid,), True)
    status = r[0][0] if r else 0
    name = html.escape(r[0][1]) if r and r[0][1] else "Noma'lum"
    uname = f"@{html.escape(r[0][2])}" if r and r[0][2] else "Yo'q"
    st_text = "✅ Ruxsat" if status == 1 else ("🚫 Bloklangan" if status == -1 else ("⏸ Vaqtincha" if status == 2 else "⏳ Kutilmoqda"))
    try:
        await cb.message.edit_text(f"👤 <b>{name}</b> ({uname})\nID: <code>{uid}</code>\n📊 <b>Holat:</b> {st_text}", reply_markup=manage_user_kb(uid))
    except TelegramBadRequest:
        pass
    await cb.answer()

@dp.callback_query(F.data.startswith(("force_ok_", "force_no_", "delete_")))
async def force_action(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q!", show_alert=True)
    parts = cb.data.split("_")
    try:
        uid = int(parts[-1])
    except (ValueError, IndexError):
        return await cb.answer("Xato format!", show_alert=True)
    act = "ok" if "ok" in cb.data else ("no" if "no" in cb.data else "delete")
    if uid == cb.from_user.id:
        return await cb.answer("⛔ O'zingizni o'zgartira olmaysiz!", show_alert=True)
    if act == "ok":
        await db_exec("INSERT INTO users (user_id, approved) VALUES (?, 1) ON CONFLICT(user_id) DO UPDATE SET approved=1", (uid,))
        await cb.answer("✅ Ruxsat berildi!")
        try:
            await bot.send_message(uid, "🎉 Admin sizga ruxsat berdi!", reply_markup=lessons_kb())
        except Exception:
            pass
    elif act == "no":
        await db_exec("INSERT INTO users (user_id, approved) VALUES (?, -1) ON CONFLICT(user_id) DO UPDATE SET approved=-1", (uid,))
        await cb.answer("🚫 Bloklandi!")
        try:
            await bot.send_message(uid, "🚫 Admin sizni blokladi.")
        except Exception:
            pass
    else:
        await db_exec("DELETE FROM users WHERE user_id=?", (uid,))
        await cb.answer("🗑 O'chirildi!")
    users = await db_exec("SELECT user_id, full_name, approved, is_admin FROM users ORDER BY is_admin DESC, CASE WHEN approved = 0 THEN 1 WHEN approved = 1 THEN 2 WHEN approved = 2 THEN 3 ELSE 4 END ASC", (), True)
    try:
        await cb.message.edit_text(f"👥 <b>Jami: {len(users)}</b>", reply_markup=users_inline_kb(users, 0))
    except TelegramBadRequest:
        pass

@dp.message(F.text == "📊 Statistika")
async def admin_stats(m: types.Message):
    if not await is_admin(m.from_user.id):
        return
    t = await db_exec("SELECT COUNT(*) FROM users", (), True)
    a = await db_exec("SELECT COUNT(*) FROM users WHERE approved=1", (), True)
    p = await db_exec("SELECT COUNT(*) FROM users WHERE approved=0", (), True)
    b = await db_exec("SELECT COUNT(*) FROM users WHERE approved=-1", (), True)
    await m.answer(f"📊 <b>Statistika:</b>\n👥 Jami: {t[0][0] if t else 0}\n✅ Ruxsat: {a[0][0] if a else 0}\n⏳ Kutilmoqda: {p[0][0] if p else 0}\n🚫 Bloklangan: {b[0][0] if b else 0}", protect_content=False)

@dp.message(F.text == "📢 Barchaga xabar")
async def broadcast_start(m: types.Message, state: FSMContext):
    if not await is_admin(m.from_user.id):
        return
    await m.answer("Yuboriladigan xabarni kiriting:\n(Bekor qilish: /cancel)", reply_markup=ReplyKeyboardRemove())
    await state.set_state(AdminStates.waiting_for_broadcast)

@dp.message(AdminStates.waiting_for_broadcast)
async def broadcast_send(m: types.Message, state: FSMContext):
    if not await is_admin(m.from_user.id):
        return
    await state.clear()
    await m.answer("🚀 Xabar yuborish boshlandi...", reply_markup=admin_kb(), protect_content=False)
    admin_uid, chat_id, msg_id = m.from_user.id, m.chat.id, m.message_id

    async def do_broadcast():
        users = await db_exec("SELECT user_id FROM users WHERE approved=1", (), True)
        if users is None:
            return await bot.send_message(admin_uid, "❌ Baza xatosi.")
        if not users:
            return await bot.send_message(admin_uid, "ℹ️ Foydalanuvchilar yo'q.")
        count = 0
        for (uid,) in users:
            try:
                await bot.copy_message(chat_id=uid, from_chat_id=chat_id, message_id=msg_id)
                count += 1
                await asyncio.sleep(0.05)
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                try:
                    await bot.copy_message(chat_id=uid, from_chat_id=chat_id, message_id=msg_id)
                    count += 1
                except Exception:
                    pass
            except TelegramForbiddenError:
                await db_exec("UPDATE users SET approved=-1 WHERE user_id=?", (uid,))
            except Exception:
                pass
        await bot.send_message(admin_uid, f"✅ Xabar {count} ta odamga yuborildi.")

    asyncio.create_task(do_broadcast())

@dp.message(Command("cancel"))
async def cancel_cmd(m: types.Message, state: FSMContext):
    await state.clear()
    await m.answer("Bekor qilindi.", reply_markup=admin_kb() if await is_admin(m.from_user.id) else None)

@dp.message(F.text == "🔙 Orqaga")
async def back_to_menu(m: types.Message, state: FSMContext):
    await state.clear()
    if not await is_admin(m.from_user.id):
        return
    await m.answer("Admin panel yopildi.", reply_markup=ReplyKeyboardRemove())

@dp.message(Command("admin"))
async def admin_cmd(m: types.Message):
    if not await is_admin(m.from_user.id):
        return
    await m.answer("🛠 <b>Admin panel</b>", reply_markup=admin_kb(), protect_content=False)

@dp.callback_query(F.data.startswith(("ok_", "no_")))
async def handle_cb(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q!", show_alert=True)
    parts = cb.data.split("_")
    try:
        tid = int(parts[1])
    except (ValueError, IndexError):
        return await cb.answer("Xato format!", show_alert=True)
    if parts[0] == "ok":
        await db_exec("INSERT INTO users (user_id, approved) VALUES (?, 1) ON CONFLICT(user_id) DO UPDATE SET approved=1", (tid,))
        try:
            await cb.message.edit_text("✅ RUXSAT BERILDI!")
        except TelegramBadRequest:
            pass
        try:
            await bot.send_message(tid, "🎉 <b>Admin sizga ruxsat berdi!</b>", reply_markup=lessons_kb())
        except Exception:
            pass
    else:
        await db_exec("INSERT INTO users (user_id, approved) VALUES (?, -1) ON CONFLICT(user_id) DO UPDATE SET approved=-1", (tid,))
        try:
            await cb.message.edit_text("🚫 BLOKLANDI!")
        except TelegramBadRequest:
            pass
        try:
            await bot.send_message(tid, "🚫 Siz botdan bloklandingiz.")
        except Exception:
            pass
    await cb.answer()
    # ============ DARS HANDLERI ============
@dp.callback_query(F.data.startswith("dars:"))
async def process_lesson(cb: types.CallbackQuery):
    if await check_user(cb.from_user.id) != 1:
        return await cb.answer("⛔ Ruxsat yo'q yoki bloklangansiz.", show_alert=True)
    await cb.answer("⏳ Hisoblanmoqda...")
    dars = cb.data.split(":")[1]
    if dars in ["5", "12"]:
        matn = "📚 <b>5-dars fundamental.</b>\nBot signal chiqarmaydi." if dars == "5" else "🛡️ <b>12-dars Risk.</b>\nLimit: <b>41.66$</b>\nLot: <b>0.03</b>"
        try:
            await cb.message.answer(f"{'📚' if dars == '5' else '🛡️'} <b>{dars}-DARS</b>\n━━━━━━━━━━━━━━━━━━━━\n{matn}\n━━━━━━━━━━━━━━━━━━━━\n⚠️ <i>Faqat demoda sinang!</i>", reply_markup=lessons_kb())
        except Exception:
            pass
        return

    need_1h = dars in ["4", "13", "umumiy"]
    need_1d = dars in ["14", "umumiy"]
    try:
        wait_msg = await cb.message.answer("⏳ Ma'lumotlar yuklanmoqda...")
    except TelegramForbiddenError:
        return

    price, ohlc_1h, ohlc_1d = await get_market_data(need_1h, need_1d)
    try:
        if not price:
            return await wait_msg.edit_text("⚠️ Narx olinmadi (API limit).", reply_markup=lessons_kb())
        if need_1h and not ohlc_1h:
            return await wait_msg.edit_text("⚠️ 1h grafik olinmadi.", reply_markup=lessons_kb())
        if need_1d and not ohlc_1d:
            return await wait_msg.edit_text("⚠️ 1d grafik olinmadi.", reply_markup=lessons_kb())
    except TelegramBadRequest:
        return

    matn, emoji = "", "⚖️"
    time_str = datetime.now(UZ_TZ).strftime("%H:%M")

    if dars in ["2", "3"]:
        matn = f"📉 <b>SELL Zona:</b> <b>{round(price - 30.22, 2)}</b>\n📈 <b>BUY Zona:</b> <b>{round(price + 30.22, 2)}</b>"
    elif dars == "4":
        pivot = (ohlc_1h["H"] + ohlc_1h["L"] + ohlc_1h["S"]) / 3
        matn = f"🟢 <b>BUY Entry:</b> <b>{round(pivot, 2)}</b> (SL: <b>{round(pivot-5, 2)}</b>)\n🔴 <b>SELL Entry:</b> <b>{round(pivot, 2)}</b> (SL: <b>{round(pivot+5, 2)}</b>)"
    elif dars == "6":
        matn = f"🟢 <b>BUY Zona:</b> <b>{round(price - 26.06, 2)}</b>\n🔴 <b>SELL Zona:</b> <b>{round(price + 26.06, 2)}</b>"
    elif dars == "7":
        matn = f"🔴 <b>SELL Zona:</b> <b>{round(price + 30.22, 2)}</b>\n🟢 <b>BUY Zona:</b> <b>{round(price - 10.22, 2)}</b>"
    elif dars == "8":
        matn = f"🟢 <b>BUY Zona:</b> <b>{round(price - 18.42, 2)}</b>\n🔴 <b>SELL Zona:</b> <b>{round(price + 18.42, 2)}</b>"
    elif dars == "9":
        matn = f"🟢 <b>BUY Entry:</b> <b>{round(price - 11.74, 2)}</b>\n🔴 <b>SELL Entry:</b> <b>{round(price + 11.74, 2)}</b>"
    elif dars in ["10", "11"]:
        matn = f"🟢 <b>BUY Kirish:</b> <b>{round(price - 2, 2)}</b> (SL: <b>{round(price - 7, 2)}</b>)\n🔴 <b>SELL Kirish:</b> <b>{round(price + 3, 2)}</b> (SL: <b>{round(price + 8, 2)}</b>)"
    elif dars == "13":
        O, H, L, S = ohlc_1h["O"], ohlc_1h["H"], ohlc_1h["L"], ohlc_1h["S"]
        imp = abs(S - O)
        kuch = imp / (H - L if (H - L) != 0 else 1)
        talab = S + (imp * 1.65)
        taklif = S - ((imp * 1.65) * kuch)
        matn = f"📈 <b>Talab:</b> <b>{round(talab, 2)}</b>\n📉 <b>Taklif:</b> <b>{round(taklif, 2)}</b>\n\n🔴 <b>SELL:</b> <b>{round(talab + 3, 2)}</b> (SL: <b>{round(talab + 8, 2)}</b>)\n🟢 <b>BUY:</b> <b>{round(taklif - 2, 2)}</b> (SL: <b>{round(taklif - 7, 2)}</b>)"
    elif dars == "14":
        orta = (ohlc_1d["H"] + ohlc_1d["L"]) / 2
        yonalish = "BUY" if price > orta else "SELL"
        emoji = "🟢" if yonalish == "BUY" else "🔴"
        matn = f"📐 <b>Kunlik O'rta:</b> <b>{round(orta, 2)}</b>\n🎯 <b>Yo'nalish:</b> <b>{yonalish}</b>"
    elif dars == "umumiy":
        O, H, L, S = ohlc_1h["O"], ohlc_1h["H"], ohlc_1h["L"], ohlc_1h["S"]
        imp = abs(S - O)
        kuch = imp / (H - L if (H - L) != 0 else 1)
        talab = S + (imp * 1.65)
        taklif = S - ((imp * 1.65) * kuch)
        orta = (ohlc_1d["H"] + ohlc_1d["L"]) / 2
        yonalish = "BUY 🟢" if price > orta else "SELL 🔴"
        emoji = "🌟"
        matn = f"🧭 <b>Kunlik O'rta:</b> <b>{round(orta, 2)}</b> ({yonalish})\n📈 <b>Talab:</b> <b>{round(talab, 2)}</b> | 📉 <b>Taklif:</b> <b>{round(taklif, 2)}</b>\n\n🟢 <b>BUY Kirish:</b> <b>{round(taklif - 2, 2)}</b> (SL: <b>{round(taklif - 7, 2)}</b>)\n🔴 <b>SELL Kirish:</b> <b>{round(talab + 3, 2)}</b> (SL: <b>{round(talab + 8, 2)}</b>)"

    title = "UMUMIY SIGNAL" if dars == "umumiy" else f"{dars}-DARS"
    javob = f"{emoji} <b>{title}</b> | ⏰ {time_str}\n💰 <b>XAUUSD Narx:</b> <b>{price}</b>\n━━━━━━━━━━━━━━━━━━━━\n{matn}\n━━━━━━━━━━━━━━━━━━━━\n⚠️ <i>Faqat demoda sinang!</i>"
    try:
        await wait_msg.edit_text(javob, reply_markup=lessons_kb())
    except TelegramBadRequest:
        pass

# ============ SERVER VA ISHGA TUSHIRISH ============
async def health_check(request):
    return web.Response(text="Bot ishlamoqda!")

async def main():
    await init_db()
    await bot.set_my_commands([BotCommand(command="start", description="Botni ishga tushirish"), BotCommand(command="admin", description="Admin panel"), BotCommand(command="cancel", description="Amalni bekor qilish")])
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
    
