import os, asyncio, logging, sqlite3
from datetime import datetime, timezone, timedelta
from biquote import Biquote
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.types import BotCommand, InlineKeyboardMarkup, InlineKeyboardButton

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN kiritilmagan!")

ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", 10000))
UZ_TZ = timezone(timedelta(hours=5))

logging.basicConfig(level=logging.INFO)
bot, dp = Bot(token=BOT_TOKEN), Dispatcher()
bq = Biquote()

# ============ BAZA ============
def init_db():
    with sqlite3.connect("quant_11.db", timeout=10.0) as c:
        c.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, approved INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0)")

def db_exec(q, p=(), fetch=False):
    try:
        with sqlite3.connect("quant_11.db", timeout=10.0) as c:
            cur = c.execute(q, p)
            return cur.fetchall() if fetch else None
    except Exception as e:
        logging.error(f"Baza: {e}")
        return [] if fetch else None

init_db()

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

# ============ NARX VA GRAFIK ============
def get_price():
    try:
        tick = bq.tick("XAUUSD")
        return round(float(tick["mid"]), 2)
    except Exception: return None

def get_ohlc():
    try:
        ohlc_data = bq.ohlc("XAUUSD", interval="1h", limit=1)
        if ohlc_data:
            bar = ohlc_data[0]
            return {"O": float(bar["open"]), "H": float(bar["high"]),
                    "L": float(bar["low"]), "S": float(bar["close"])}
    except Exception: pass
    return None

# ============ KLAVIATURA ============
def lessons_kb():
    buttons = []
    row = []
    for i in range(2, 15):
        row.append(InlineKeyboardButton(text=f"{i}-dars", callback_data=f"dars:{i}"))
        if len(row) == 3:
            buttons.append(row)
            row = []
    if row: buttons.append(row)
    buttons.append([InlineKeyboardButton(text="🌟 UMUMIY SIGNAL", callback_data="dars:umumiy")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ============ HANDLERLAR ============
@dp.message(CommandStart())
async def cmd_start(m: types.Message):
    uid = m.from_user.id
    await m.answer("👋 <b>Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!</b>", parse_mode="HTML")
    
    # 1-XATO TO'G'IRLANDI: Tekshiruv check_user dan OLDIN bajariladi
    user_exists = db_exec("SELECT 1 FROM users WHERE user_id=?", (uid,), True)
    
    if not check_user(uid):
        await m.answer("🔒 <b>Bu yopiq bot.</b> Kirish uchun admin ruxsati kutilmoqda...", parse_mode="HTML")
        
        if ADMIN_ID != 0 and not user_exists:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"ok_{uid}"),
                InlineKeyboardButton(text="❌ Rad", callback_data=f"no_{uid}")
            ]])
            try:
                await bot.send_message(ADMIN_ID, f"🆕 <b>So'rov:</b> {m.from_user.full_name} | ID: <code>{uid}</code>", reply_markup=kb, parse_mode="HTML")
            except Exception: pass
        return
    await m.answer("Kerakli darsni tanlang:", reply_markup=lessons_kb())

@dp.callback_query(F.data.startswith(("ok_", "no_")))
async def handle_cb(cb: types.CallbackQuery):
    if cb.from_user.id != ADMIN_ID: return await cb.answer("Ruxsat yo'q!", show_alert=True)
    act, tid = cb.data.split("_")
    tid = int(tid)
    
    if act == "ok":
        db_exec("UPDATE users SET approved=1 WHERE user_id=?", (tid,))
        await cb.message.edit_text(f"{cb.message.text}\n\n✅ RUXSAT BERILDI!")
        try:
            await bot.send_message(tid, "🎉 <b>Admin sizga ruxsat berdi!</b>\nKerakli darsni tanlang:", reply_markup=lessons_kb(), parse_mode="HTML")
        except Exception: pass
    else:
        db_exec("UPDATE users SET approved=0 WHERE user_id=?", (tid,))
        await cb.message.edit_text(f"{cb.message.text}\n\n❌ RAD ETILDI!")
        try:
            await bot.send_message(tid, "❌ Kechirasiz, so'rovingiz admin tomonidan rad etildi.")
        except Exception: pass
    await cb.answer()

@dp.callback_query(F.data.startswith("dars:"))
async def process_lesson(cb: types.CallbackQuery):
    if not check_user(cb.from_user.id):
        return await cb.answer("⛔ Ruxsat yo'q! /start ni bosing.", show_alert=True)

    wait_msg = await cb.message.answer("⏳ Hisoblanmoqda...")
    dars_raqami = cb.data.split(":")[1]
    
    price = await asyncio.to_thread(get_price)
    if not price:
        return await wait_msg.edit_text("⚠️ Narx olinmadi. Keyinroq urinib ko'ring.")

    ohlc = await asyncio.to_thread(get_ohlc)
    
    if not ohlc and dars_raqami in ["4", "13", "14", "umumiy"]:
        return await wait_msg.edit_text("⚠️ Grafik ma'lumotlar olinmadi. Bu dars uchun O,H,L,S kerak.")

    matn, emoji = "", "⚖️"
    time_str = datetime.now(UZ_TZ).strftime("%H:%M")

    if dars_raqami in ["2", "3"]:
        matn = f"📉 <b>SELL Zona:</b> <code>{round(price - 30.22, 2)}</code>\n📈 <b>BUY Zona:</b> <code>{round(price + 30.22, 2)}</code>"
    elif dars_raqami == "4":
        buy_entry = (ohlc["H"] + ohlc["L"] + ohlc["S"]) / 2.98
        sell_entry = (ohlc["H"] + ohlc["L"] + ohlc["S"]) / 3
        matn = f"🟢 <b>BUY Entry:</b> <code>{round(buy_entry, 2)}</code> (SL: <code>{round(buy_entry-5, 2)}</code>)\n🔴 <b>SELL Entry:</b> <code>{round(sell_entry, 2)}</code> (SL: <code>{round(sell_entry+5, 2)}</code>)"
    elif dars_raqami == "5":
        matn = "📚 <b>5-dars fundamental.</b>\nBot signal chiqarmaydi. Yangiliklarni o'zingiz tahlil qiling."
        emoji = "📚"
    elif dars_raqami == "6":
        matn = f"🟢 <b>BUY Zona:</b> <code>{round(price - 26.06, 2)}</code>\n🔴 <b>SELL Zona:</b> <code>{round(price + 26.06, 2)}</code>"
    elif dars_raqami == "7":
        matn = f"🔴 <b>SELL Zona:</b> <code>{round(price + 30.22, 2)}</code>\n🟢 <b>BUY Zona:</b> <code>{round(price - 10.22, 2)}</code>"
    elif dars_raqami == "8":
        matn = f"🟢 <b>BUY Zona:</b> <code>{round(price - 18.42, 2)}</code>\n🔴 <b>SELL Zona:</b> <code>{round(price + 18.42, 2)}</code>"
    elif dars_raqami == "9":
        matn = f"🟢 <b>BUY Entry:</b> <code>{round(price - 11.74, 2)}</code>\n🔴 <b>SELL Entry:</b> <code>{round(price + 11.74, 2)}</code>"
    elif dars_raqami in ["10", "11"]:
        matn = f"🟢 <b>BUY Kirish:</b> <code>{round(price - 2, 2)}</code> (SL: <code>{round(price - 7, 2)}</code>)\n🔴 <b>SELL Kirish:</b> <code>{round(price + 3, 2)}</code> (SL: <code>{round(price + 8, 2)}</code>)"
    elif dars_raqami == "12":
        matn = "🛡️ <b>12-dars Risk Menejment.</b>\n1000$ depozit uchun kunlik limit: <code>41.66$</code>\nMaksimal lot: <code>0.03</code>"
        emoji = "🛡️"
    elif dars_raqami in ["13", "14", "umumiy"]:
        # 2-XATO TO'G'IRLANDI: impuls har doim abs() bilan olinadi
        impuls = abs(ohlc["S"] - ohlc["O"])
        umumiy = ohlc["H"] - ohlc["L"] if (ohlc["H"] - ohlc["L"]) != 0 else 1
        kuch = impuls / umumiy
        
        harakat_buy = impuls * 1.65
        harakat_sell = harakat_buy * kuch
            
        talab = ohlc["S"] + harakat_buy
        taklif = ohlc["S"] - harakat_sell
        orta = (ohlc["H"] + ohlc["L"]) / 2
        yonalish = "BUY" if price > orta else "SELL"
        emoji = "🟢" if yonalish == "BUY" else "🔴"

        if dars_raqami == "13":
            matn = f"📈 <b>Kutilayotgan Talab:</b> <code>{round(talab, 2)}</code>\n📉 <b>Kutilayotgan Taklif:</b> <code>{round(taklif, 2)}</code>"
        elif dars_raqami == "14":
            matn = f"📐 <b>O'rta Qiymat:</b> <code>{round(orta, 2)}</code>\n🎯 <b>Yo'nalish:</b> <b>{yonalish}</b>"
        else:
            matn = (
                f"📐 <b>O'rta:</b> <code>{round(orta, 2)}</code> | <b>Trend:</b> <b>{yonalish}</b>\n\n"
                f"🟢 <b>BUY:</b> <code>{round(taklif - 2, 2)}</code> (SL: <code>{round(taklif - 7, 2)}</code>)\n"
                f"🔴 <b>SELL:</b> <code>{round(talab + 3, 2)}</code> (SL: <code>{round(talab + 8, 2)}</code>)"
            )

    title = "🌟 UMUMIY SIGNAL" if dars_raqami == "umumiy" else f"{dars_raqami}-DARS SIGNALI"
    
    await wait_msg.edit_text(
        f"{emoji} <b>{title} (XAU/USD)</b> | ⏰ {time_str}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>Hozirgi narx:</b> <code>{price}</code>\n\n"
        f"{matn}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ <i>Faqat demoda sinang!</i>",
        parse_mode="HTML"
    )
    await cb.answer()

# ============ VEB-SERVER VA MAIN ============
async def main():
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
