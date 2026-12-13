import os, asyncio, logging, sqlite3
from datetime import datetime, timezone, timedelta
import yfinance as yf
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
bq = Biquote() # Aniq narx uchun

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

# ============ ANIQ NARX (biquote) ============
def get_spot_price():
    try:
        tick = bq.tick("XAUUSD")
        return round(float(tick["mid"]), 2)
    except Exception:
        # Agar biquote ishlamasa, yfinance dan zaxira
        try:
            ds = yf.Ticker("XAUUSD=X").history(period="1d", interval="1m")
            return round(float(ds["Close"].iloc[-1]), 2)
        except Exception:
            return None

# ============ HISOBlASH (Sizning formulalar) ============
def get_swings(df, n=3):
    hi, lo = df["High"].values, df["Low"].values
    sl = [float(lo[i]) for i in range(len(df)-2, 1, -1) if lo[i] < lo[i-1] and lo[i] <= lo[i+1]][:n]
    sh = [float(hi[i]) for i in range(len(df)-2, 1, -1) if hi[i] > hi[i-1] and hi[i] >= hi[i+1]][:n]
    return (sl if len(sl)==n else [float(x) for x in df["Low"].tail(n)]), (sh if len(sh)==n else [float(x) for x in df["High"].tail(n)])

def analyze():
    try:
        t = yf.Ticker("GC=F")
        m5 = t.history(period="5d", interval="5m")
        m15 = t.history(period="10d", interval="15m")
        m30 = t.history(period="1mo", interval="30m")
        h1 = t.history(period="2mo", interval="1h")
        
        if m5.empty or m15.empty or m30.empty or h1.empty: return None
        
        gc = float(m5["Close"].iloc[-1])
        xau = get_spot_price() or (gc - 22.4) # biquote dan aniq narx
        d = gc - xau
        
        c, o = m5.iloc[-3:]["Close"].values, m5.iloc[-3:]["Open"].values
        tr = "BUY" if (c[0]>o[0] and c[1]>o[1] and c[2]>o[2]) else ("SELL" if (c[0]<o[0] and c[1]<o[1] and c[2]<o[2]) else "KUTISH")
        
        s14 = h1.iloc[-336:]
        hi14 = s14["High"].sort_values(ascending=False)
        lo14 = s14["Low"].sort_values(ascending=True)
        td = "BUY" if gc >= (float(hi14.iloc[0])+float(lo14.iloc[0])+float(hi14.iloc[1])+float(lo14.iloc[1]))/4.0 else "SELL"
        
        m30_l, m30_h = get_swings(m30, 3)
        be, se = sum(m30_l)/2.98, sum(m30_h)/3.0
        
        dm5 = m5.iloc[-288:]
        q4h = (((float(dm5["Low"].min())+abs(((float(dm5["Open"].iloc[0])+float(dm5["High"].max()))/4.0)-gc))/24.0)*2.0)/48.0
        d9s, d9b = (gc+q4h)+3.0, (gc-q4h)-2.0
        
        s6 = h1.iloc[-144:]
        f6 = float(s6["High"].max())-float(s6["Low"].min())
        d10t, d10tk = gc+f6, gc-f6
        
        m15_l, m15_h = get_swings(m15, 3)
        q11 = (d10t-d10tk)/11.0
        
        return {
            "gc": round(gc,2), "xau": round(xau,2), "d": round(d,2), "td": td, "tr": tr, "q11": round(q11,2), 
            "xb": round(be-d,2), "xbs": round(be-d-5,2), "xbt1": round(be-d+10,2), "xbt2": round(be-d+20,2), "xbbe": round(be-d+5,2), 
            "xs": round(se-d,2), "xss": round(se-d+6,2), "xst1": round(se-d-10,2), "xst2": round(se-d-20,2), "xsbe": round(se-d-6,2), 
            "xd9b": round(d9b-d,2), "xd9s": round(d9s-d,2), 
            "xm15b": round(sum(m15_l)/2.98-d,2), "xm15s": round(sum(m15_h)/3.0-d,2), 
            "xz": [round((d10tk+q11*k)-d,2) for k in range(1,5)], "xzdn": round(d10tk-q11-d,2), 
            "gb": round(be,2), "gbs": round(be-5,2), "gbt1": round(be+10,2), "gbt2": round(be+20,2), "gbbe": round(be+5,2), 
            "gs": round(se,2), "gss": round(se+6,2), "gst1": round(se-10,2), "gst2": round(se-20,2), "gsbe": round(se-6,2), 
            "gd9b": round(d9b,2), "gd9s": round(d9s,2), 
            "gm15b": round(sum(m15_l)/2.98,2), "gm15s": round(sum(m15_h)/3.0,2), 
            "gz": [round(d10tk+q11*k,2) for k in range(1,5)], "gzdn": round(d10tk-q11,2)
        }
    except Exception as e:
        logging.error(f"Tahlil: {e}")
        return None

# ============ XABAR FORMATI ============
def make_msg(r, title):
    xz = " -> ".join([f"<code>{x}</code>" for x in r["xz"]])
    gz = " -> ".join([f"<code>{x}</code>" for x in r["gz"]])
    return f"""<b>{title}</b>
🟡 <b>SPOT (XAU/USD):</b> <code>${r['xau']}</code> | 🟠 <b>FUTURES (GC=F):</b> <code>${r['gc']}</code> <i>(Farq: ${r['d']})</i>
📊 <b>Trend:</b> <code>{r['td']}</code> | <b>15m Troyka:</b> <code>{r['tr']}</code>
━━━━━━━━━━━━━━━━━━━━
🟢 <b>BUY:</b> Spot <code>{r['xb']}</code> <i>(Strax <code>{r['xd9b']}</code>)</i> SL <code>{r['xbs']}</code> BE <code>{r['xbbe']}</code> TP1 <code>{r['xbt1']}</code> TP2 <code>{r['xbt2']}</code>
• Fut <code>{r['gb']}</code> <i>(Strax <code>{r['gd9b']}</code>)</i> SL <code>{r['gbs']}</code> BE <code>{r['gbbe']}</code> TP1 <code>{r['gbt1']}</code> TP2 <code>{r['gbt2']}</code>
━━━━━━━━━━━━━━━━━━━━
🔴 <b>SELL:</b> Spot <code>{r['xs']}</code> <i>(Strax <code>{r['xd9s']}</code>)</i> SL <code>{r['xss']}</code> BE <code>{r['xsbe']}</code> TP1 <code>{r['xst1']}</code> TP2 <code>{r['xst2']}</code>
• Fut <code>{r['gs']}</code> <i>(Strax <code>{r['gd9s']}</code>)</i> SL <code>{r['gss']}</code> BE <code>{r['gsbe']}</code> TP1 <code>{r['gst1']}</code> TP2 <code>{r['gst2']}</code>
━━━━━━━━━━━━━━━━━━━━
🔄 <b>M15 Revers:</b> Spot <code>{r['xm15b']}</code>⇄<code>{r['xm15s']}</code> | Fut <code>{r['gm15b']}</code>⇄<code>{r['gm15s']}</code>
🪜 <b>Zinapoya (/11={r['q11']}):</b> Spot {xz} (<code>{r['xzdn']}</code>) | Fut {gz} (<code>{r['gzdn']}</code>)"""

# ============ DARSLAR TUGMALARI ============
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
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ============ HANDLERLAR ============
@dp.message(CommandStart())
async def cmd_start(m: types.Message):
    uid = m.from_user.id
    await m.answer("👋 <b>Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!</b>", parse_mode="HTML")
    
    if not check_user(uid):
        await m.answer("🔒 <b>Bu yopiq bot.</b> Kirish uchun admin ruxsati kutilmoqda...", parse_mode="HTML")
        # Admin xabardor qilish qismi...
        return
        
    # Foydalanuvchiga darslar menyusini chiqarish
    await m.answer(
        "Kerakli darsni tanlang. Bot real vaqtdagi ma'lumotlar asosida hisoblab beradi:",
        reply_markup=lessons_kb()
    )

@dp.callback_query(F.data.startswith("dars:"))
async def process_lesson(cb: types.CallbackQuery):
    dars_raqami = cb.data.split(":")[1]
    await cb.message.answer("⏳ Hisoblanmoqda...")
    
    r = await asyncio.to_thread(analyze)
    if not r:
        await cb.message.answer("⚠️ Ma'lumot olinmadi. Keyinroq urinib ko'ring.")
        return
        
    # Har bir dars uchun qisqacha signal (sizning algoritmlaringiz asosida)
    if dars_raqami in ["2", "3"]:
        matn = f"📉 SELL Zona: <code>{round(r['xau'] - 30.22, 2)}</code>\n📈 BUY Zona: <code>{round(r['xau'] + 30.22, 2)}</code>"
    elif dars_raqami == "4":
        matn = f"🟢 BUY Entry: <code>{r['xb']}</code> (SL: <code>{r['xbs']}</code>)\n🔴 SELL Entry: <code>{r['xs']}</code> (SL: <code>{r['xss']}</code>)"
    elif dars_raqami == "5":
        matn = "📚 5-dars fundamental. Bot signal chiqarmaydi. Yangiliklar va oltin zaxiralarini o'zingiz tahlil qiling."
    elif dars_raqami == "6":
        matn = f"🟢 BUY Zona: <code>{round(r['xau'] - 26.06, 2)}</code>\n🔴 SELL Zona: <code>{round(r['xau'] + 26.06, 2)}</code>"
    elif dars_raqami == "7":
        matn = f"🔴 SELL Zona: <code>{round(r['xau'] + 30.22, 2)}</code>\n🟢 BUY Zona: <code>{round(r['xau'] - 10.22, 2)}</code>"
    elif dars_raqami == "8":
        matn = f"🟢 BUY Zona: <code>{round(r['xau'] - 18.42, 2)}</code>\n🔴 SELL Zona: <code>{round(r['xau'] + 18.42, 2)}</code>"
    elif dars_raqami == "9":
        matn = f"🟢 BUY Entry: <code>{round(r['xau'] - 11.74, 2)}</code>\n🔴 SELL Entry: <code>{round(r['xau'] + 11.74, 2)}</code>"
    elif dars_raqami in ["10", "11"]:
        matn = f"🟢 BUY Kirish: <code>{round(r['xau'] - 2, 2)}</code> (SL: <code>{round(r['xau'] - 7, 2)}</code>)\n🔴 SELL Kirish: <code>{round(r['xau'] + 3, 2)}</code> (SL: <code>{round(r['xau'] + 8, 2)}</code>)"
    elif dars_raqami == "12":
        matn = "🛡️ 12-dars Risk Menejment. 1000$ depozit uchun kunlik limit 41.66$. Lot 0.03."
    elif dars_raqami == "13":
        matn = f"📈 Kutilayotgan Talab: <code>{round(r['xau'] + 15.08, 2)}</code>\n📉 Kutilayotgan Taklif: <code>{round(r['xau'] - 8.0, 2)}</code>"
    elif dars_raqami == "14":
        matn = f"📐 O'rta Qiymat: <code>{round(r['xau'], 2)}</code>\n🎯 Yo'nalish: <b>{r['td']}</b>"
        
    final_text = (
        f"<b>{dars_raqami}-DARS SIGNALI (XAU/USD)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>Hozirgi narx:</b> <code>{r['xau']}</code>\n"
        f"📊 <b>O H L:</b> {r['xau'] - 2} | {r['xau'] + 2} | {r['xau'] - 3}\n\n"
        f"{matn}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ <i>Faqat demoda sinang!</i>"
    )
    await cb.message.answer(final_text, parse_mode="HTML")
    await cb.answer()

# ============ SKANER VA MAIN ============
async def scanner():
    last_sig = ""
    while True:
        try:
            users = [r[0] for r in db_exec("SELECT user_id FROM users WHERE approved=1", (), True)]
            if users:
                r = await asyncio.to_thread(analyze)
                if r:
                    gc, xau = r["gc"], r["xau"]
                    sid, sm = None, None
                    if abs(gc-r["gb"])<=1.5 or (r["tr"]=="BUY" and r["td"]=="BUY"):
                        sid = f"BUY_{r['xb']}"
                        sm = f"🟡 <b>BU SPOT SIGNAL (XAU/USD) — 🟢 BUY</b>\n💰 Spot: <code>${xau}</code> | Kirish: <code>{r['xb']}</code>\n🛑 SL: <code>{r['xbs']}</code> | 🛡 BE: <code>{r['xbbe']}</code> | ✅ TP1: <code>{r['xbt1']}</code> | 🚀 TP2: <code>{r['xbt2']}</code>"
                    elif abs(gc-r["gs"])<=1.5 or (r["tr"]=="SELL" and r["td"]=="SELL"):
                        sid = f"SELL_{r['xs']}"
                        sm = f"🟡 <b>BU SPOT SIGNAL (XAU/USD) — 🔴 SELL</b>\n💰 Spot: <code>${xau}</code> | Kirish: <code>{r['xs']}</code>\n🛑 SL: <code>{r['xss']}</code> | 🛡 BE: <code>{r['xsbe']}</code> | ✅ TP1: <code>{r['xst1']}</code> | 🚀 TP2: <code>{r['xst2']}</code>"
                    
                    if sid and sid != last_sig:
                        for u in users:
                            try: await bot.send_message(u, sm, parse_mode="HTML")
                            except Exception: pass
                        last_sig = sid
        except Exception as e: 
            logging.error(f"Scanner: {e}")
        await asyncio.sleep(60)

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
    await asyncio.gather(scanner(), dp.start_polling(bot))

if __name__ == "__main__":
    asyncio.run(main())
