import os, asyncio, logging, sqlite3
from datetime import datetime, timezone, timedelta
from biquote import Biquote
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.types import BotCommand, InlineKeyboardMarkup, InlineKeyboardButton

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", 10000))
UZ_TZ = timezone(timedelta(hours=5))

logging.basicConfig(level=logging.INFO)
bot, dp = Bot(token=BOT_TOKEN), Dispatcher()
bq = Biquote()

# ============ BAZA ============
def db_exec(q, p=(), fetch=False):
    try:
        with sqlite3.connect("quant_11.db", timeout=10.0) as c:
            cur = c.execute(q, p)
            return cur.fetchall() if fetch else None
    except Exception as e:
        logging.error(f"Baza: {e}")
        return [] if fetch else None

def check_user(uid):
    if ADMIN_ID != 0 and uid == ADMIN_ID:
        db_exec("INSERT OR REPLACE INTO users VALUES (?, 1, 1)", (uid,))
        return 1
    r = db_exec("SELECT approved FROM users WHERE user_id=?", (uid,), True)
    if r and len(r) > 0: return r[0][0]
    has_adm = db_exec("SELECT 1 FROM users WHERE is_admin=1", (), True)
    is_adm = 1 if (ADMIN_ID == 0 and not has_adm) else 0
    db_exec("INSERT INTO users VALUES (?, ?, ?)", (uid, is_adm, is_adm))
    return is_adm

# ============ NARX OLISH ============
def get_price():
    try:
        tick = bq.tick("XAUUSD")
        return round(float(tick["mid"]), 2)
    except Exception as e:
        logging.error(f"Narx xatosi: {e}")
        return None

# ============ ANALIZ (Barcha darslar) ============
def analyze():
    price = get_price()
    if not price:
        return None
    
    try:
        ohlc_data = bq.ohlc("XAUUSD", interval="1h", limit=1)
        if ohlc_data:
            bar = ohlc_data[0]
            O, H, L, S = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
        else:
            O = H = L = S = price
    except Exception:
        O = H = L = S = price
    
    impuls = S - O
    umumiy = H - L if (H - L) != 0 else 1
    kuch = impuls / umumiy
    harakat_buy = impuls * 1.65
    harakat_sell = harakat_buy * kuch
    
    talab = S + harakat_buy
    taklif = S - harakat_sell
    
    return {
        "price": price, "O": O, "H": H, "L": L, "S": S,
        "talab": round(talab, 2), "taklif": round(taklif, 2),
        "sell_zona": (round(talab + 3, 2), round(talab + 8, 2)),
        "buy_zona": (round(taklif - 2, 2), round(taklif - 7, 2))
    }

# ============ KLAVIATURA ============
def lessons_kb():
    buttons = []
    row = []
    for i in range(2, 15):
        row.append(InlineKeyboardButton(text=f"{i}-dars", callback_data=f"dars:{i}"))
        if len(row) == 3:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    
    # Umumiy signal tugmasini qo'shish
    buttons.append([InlineKeyboardButton(text="🌟 UMUMIY SIGNAL", callback_data="dars:umumiy")])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ============ HANDLERLAR ============
@dp.message(CommandStart())
async def cmd_start(m: types.Message):
    uid = m.from_user.id
    await m.answer("👋 <b>Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!</b>", parse_mode="HTML")
    if not check_user(uid):
        await m.answer("🔒 <b>Bu yopiq bot.</b> Kirish uchun admin ruxsati kutilmoqda...", parse_mode="HTML")
        return
    await m.answer("Kerakli darsni tanlang:", reply_markup=lessons_kb())

@dp.callback_query(F.data.startswith("dars:"))
async def process_lesson(cb: types.CallbackQuery):
    dars_raqami = cb.data.split(":")[1]
    await cb.message.answer("⏳ Hisoblanmoqda...")
    
    r = await asyncio.to_thread(analyze)
    if not r:
        await cb.message.answer("⚠️ Narx olinmadi. Keyinroq urinib ko'ring.")
        return
        
    if dars_raqami == "umumiy":
        # 🌟 UMUMIY SIGNAL MANTIQI
        orta = (r['H'] + r['L']) / 2
        yonalish = "BUY" if r['price'] > orta else "SELL"
        emoji = "🟢" if yonalish == "BUY" else "🔴"
        
        matn = (
            f"🌟 <b>UMUMIY SIGNAL (Barcha darslar asosida)</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>Hozirgi narx:</b> <code>{r['price']}</code>\n"
            f"📐 <b>O'rta qiymat:</b> <code>{round(orta, 2)}</code>\n"
            f"🎯 <b>Asosiy yo'nalish:</b> {emoji} <b>{yonalish}</b>\n\n"
            f"🟢 <b>BUY Kirish Zonasi:</b>\n"
            f"   Kirish: <code>{r['buy_zona'][0]}</code>\n"
            f"   Stop Loss: <code>{r['buy_zona'][1]}</code>\n\n"
            f"🔴 <b>SELL Kirish Zonasi:</b>\n"
            f"   Kirish: <code>{r['sell_zona'][0]}</code>\n"
            f"   Stop Loss: <code>{r['sell_zona'][1]}</code>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ <i>Faqat demoda sinang! Barcha darslar mantiqi birlashtirildi.</i>"
        )
        await cb.message.answer(matn, parse_mode="HTML")
        await cb.answer()
        return

    # Alohida darslar uchun
    if dars_raqami == "13":
        matn = f"📈 Kutilayotgan Talab: <code>{r['talab']}</code>\n📉 Kutilayotgan Taklif: <code>{r['taklif']}</code>"
    elif dars_raqami == "14":
        orta = (r['H'] + r['L']) / 2
        yonalish = "BUY" if r['price'] > orta else "SELL"
        matn = f"📐 O'rta: <code>{round(orta,2)}</code>\n🎯 Yo'nalish: <b>{yonalish}</b>"
    else:
        matn = f"📊 Hozirgi narx: <code>{r['price']}</code>\n📈 Talab: <code>{r['talab']}</code>\n📉 Taklif: <code>{r['taklif']}</code>"
        
    await cb.message.answer(
        f"<b>{dars_raqami}-DARS SIGNALI</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>XAU/USD:</b> <code>{r['price']}</code>\n\n{matn}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n⚠️ <i>Faqat demoda sinang!</i>",
        parse_mode="HTML"
    )
    await cb.answer()

# ============ VEB-SERVER VA MAIN ============
async def main():
    db_exec("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, approved INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0)")
    if ADMIN_ID != 0: db_exec("INSERT OR REPLACE INTO users VALUES (?, 1, 1)", (ADMIN_ID,))
    await bot.set_my_commands([BotCommand(command="start", description="Bozor tahlilini boshlash")])
    
    app = web.Application()
    app.router.add_get("/", lambda req: web.Response(text="OK"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
