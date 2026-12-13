import os, asyncio, logging, sqlite3
from datetime import datetime, timezone, timedelta
import yfinance as yf
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.types import BotCommand, InlineKeyboardMarkup, InlineKeyboardButton

# ============ SOZLAMALAR ============
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", 10000))
UZ_TZ = timezone(timedelta(hours=5))

logging.basicConfig(level=logging.INFO)
bot, dp = Bot(token=BOT_TOKEN), Dispatcher()

# ============ BAZA (Xavfsiz) ============
def db_exec(q, p=(), fetch=False):
    try:
        # timeout=10 - baza qulflanib qolmasligi uchun
        with sqlite3.connect("quant_11.db", timeout=10.0) as c:
            cur = c.execute(q, p)
            return cur.fetchall() if fetch else None
    except Exception as e:
        logging.error(f"Baza xatosi: {e}")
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

# ============ HISOBlASH ============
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
        try:
            ds = yf.Ticker("XAUUSD=X").history(period="5d", interval="1h")
            xau = float(ds["Close"].iloc[-1]) if not ds.empty else gc - 22.4
        except Exception: 
            xau = gc - 22.4
            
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
        logging.error(f"Tahlil xatosi: {e}")
        return None

# ============ XABAR FORMATI (HTML) ============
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

async def send_tahlil(uid):
    try:
        w = await bot.send_message(uid, "⏳ SPOT va FUTURES tahlil qilinmoqda...")
        r = await asyncio.to_thread(analyze)
        await w.delete()
    except Exception:
        pass
    
    if r:
        await bot.send_message(uid, make_msg(r, "✅ 1–11 DARSLAR: SPOT & FUTURES"), parse_mode="HTML")
    else:
        await bot.send_message(uid, "⚠️ Ma'lumot yuklanmoqda yoki bozor yopiq. Keyinroq urinib ko'ring.")

# ============ HANDLERLAR ============
@dp.message(CommandStart())
async def cmd_start(m: types.Message):
    uid = m.from_user.id
    await m.answer("👋 <b>Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!</b>", parse_mode="HTML")
    
    if not check_user(uid):
        await m.answer("🔒 <b>Bu yopiq bot.</b> Kirish uchun admin ruxsati kutilmoqda...", parse_mode="HTML")
        adm_rows = db_exec("SELECT user_id FROM users WHERE is_admin=1", (), True)
        adm = ADMIN_ID if ADMIN_ID != 0 else (adm_rows[0][0] if adm_rows else None)
        if adm:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"ok_{uid}"), 
                InlineKeyboardButton(text="❌ Rad", callback_data=f"no_{uid}")
            ]])
            try: 
                await bot.send_message(adm, f"🆕 <b>So'rov:</b> {m.from_user.full_name} | ID: <code>{uid}</code>", reply_markup=kb, parse_mode="HTML")
            except Exception as e: 
                logging.error(f"Admin msg: {e}")
        return
    await send_tahlil(uid)

@dp.callback_query(F.data.startswith(("ok_", "no_")))
async def handle_cb(cb: types.CallbackQuery):
    is_adm_db = db_exec("SELECT is_admin FROM users WHERE user_id=?", (cb.from_user.id,), True)
    if not ((ADMIN_ID != 0 and cb.from_user.id == ADMIN_ID) or (is_adm_db and is_adm_db[0][0] == 1)):
        return await cb.answer("Ruxsat yo'q!", show_alert=True)
    
    act, tid = cb.data.split("_")
    tid = int(tid)
    db_exec("UPDATE users SET approved=? WHERE user_id=?", (1 if act=="ok" else 0, tid))
    
    await cb.message.edit_text(f"{cb.message.text}\n\n{'✅ RUXSAT BERILDI!' if act=='ok' else '❌ RAD ETILDI!'}", parse_mode="HTML")
    await cb.answer()
    
    if act == "ok":
        try:
            await bot.send_message(tid, "🎉 <b>Admin sizga ruxsat berdi!</b> Ma'lumotlar yuborilmoqda...", parse_mode="HTML")
            await send_tahlil(tid)
        except Exception: pass
    else:
        try: await bot.send_message(tid, "❌ Kechirasiz, so'rovingiz rad etildi.")
        except Exception: pass

# ============ SKANER ============
async def scanner():
    last_sig, last_day = "", ""
    while True:
        try:
            users = [r[0] for r in db_exec("SELECT user_id FROM users WHERE approved=1", (), True)]
            if users:
                r = await asyncio.to_thread(analyze)
                if r:
                    now = datetime.now(UZ_TZ)
                    day = now.strftime("%Y-%m-%d")
                    
                    # Kunlik hisobot (8:00 dan 9:00 gacha bo'lgan oraliqda 1 marta)
                    if now.hour == 8 and last_day != day:
                        msg = make_msg(r, f"☀️ KUNLIK AVTO-TAHLIL ({day})")
                        for u in users:
                            try: await bot.send_message(u, msg, parse_mode="HTML")
                            except Exception: pass
                        last_day = day
                    
                    gc, xau = r["gc"], r["xau"]
                    sid, sm, fm = None, None, None
                    
                    if abs(gc-r["gb"])<=1.5 or abs(gc-r["gd9b"])<=1.5 or (r["tr"]=="BUY" and r["td"]=="BUY"):
                        sid = f"BUY_{r['xb']}"
                        sm = f"🟡 <b>BU SPOT SIGNAL (XAU/USD) — 🟢 BUY</b>\n💰 Spot: <code>${xau}</code> | Kirish: <code>{r['xb']}</code> <i>(Strax: <code>{r['xd9b']}</code>)</i>\n🛑 SL: <code>{r['xbs']}</code> | 🛡 BE: <code>{r['xbbe']}</code> | ✅ TP1: <code>{r['xbt1']}</code> | 🚀 TP2: <code>{r['xbt2']}</code>"
                        fm = f"🟠 <b>BU FUTURES SIGNAL (GC=F) — 🟢 BUY</b>\n💰 Futures: <code>${gc}</code> | Kirish: <code>{r['gb']}</code> <i>(Strax: <code>{r['gd9b']}</code>)</i>\n🛑 SL: <code>{r['gbs']}</code> | 🛡 BE: <code>{r['gbbe']}</code> | ✅ TP1: <code>{r['gbt1']}</code> | 🚀 TP2: <code>{r['gbt2']}</code>"
                    elif abs(gc-r["gs"])<=1.5 or abs(gc-r["gd9s"])<=1.5 or (r["tr"]=="SELL" and r["td"]=="SELL"):
                        sid = f"SELL_{r['xs']}"
                        sm = f"🟡 <b>BU SPOT SIGNAL (XAU/USD) — 🔴 SELL</b>\n💰 Spot: <code>${xau}</code> | Kirish: <code>{r['xs']}</code> <i>(Strax: <code>{r['xd9s']}</code>)</i>\n🛑 SL: <code>{r['xss']}</code> | 🛡 BE: <code>{r['xsbe']}</code> | ✅ TP1: <code>{r['xst1']}</code> | 🚀 TP2: <code>{r['xst2']}</code>"
                        fm = f"🟠 <b>BU FUTURES SIGNAL (GC=F) — 🔴 SELL</b>\n💰 Futures: <code>${gc}</code> | Kirish: <code>{r['gs']}</code> <i>(Strax: <code>{r['gd9s']}</code>)</i>\n🛑 SL: <code>{r['gss']}</code> | 🛡 BE: <code>{r['gsbe']}</code> | ✅ TP1: <code>{r['gst1']}</code> | 🚀 TP2: <code>{r['gst2']}</code>"
                    
                    if sid and sid != last_sig:
                        for u in users:
                            try:
                                await bot.send_message(u, sm, parse_mode="HTML")
                                await bot.send_message(u, fm, parse_mode="HTML")
                            except Exception: pass
                        last_sig = sid
                else:
                    # Agar tahlil xato bersa, skanerni uxlatib qo'ymaslik uchun
                    pass
        except Exception as e: 
            logging.error(f"Scanner xatosi: {e}")
        
        await asyncio.sleep(60)

# ============ MAIN ============
async def main():
    db_exec("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, approved INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0)")
    if ADMIN_ID != 0:
        db_exec("INSERT OR REPLACE INTO users VALUES (?, 1, 1)", (ADMIN_ID,))
    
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
