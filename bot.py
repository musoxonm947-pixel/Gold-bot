import os
import asyncio
import logging
import sqlite3
from datetime import datetime, timezone, timedelta
import yfinance as yf
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.types import BotCommand, InlineKeyboardMarkup, InlineKeyboardButton

BOT_TOKEN = os.getenv("BOT_TOKEN", "YANGI_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", 10000))
UZ_TZ = timezone(timedelta(hours=5))

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

def db_exec(q, p=(), fetch=False):
    with sqlite3.connect("quant_11.db") as c:
        cur = c.execute(q, p)
        return cur.fetchall() if fetch else None

def check_user(uid):
    if ADMIN_ID != 0 and uid == ADMIN_ID:
        db_exec("INSERT OR REPLACE INTO users VALUES (?, 1, 1)", (uid,))
        return 1
    r = db_exec("SELECT approved FROM users WHERE user_id=?", (uid,), True)
    if r:
        return r[0][0]
    has_adm = db_exec("SELECT 1 FROM users WHERE is_admin=1", (), True)
    is_adm = 1 if (ADMIN_ID == 0 and not has_adm) else 0
    db_exec("INSERT INTO users VALUES (?, ?, ?)", (uid, is_adm, is_adm))
    return is_adm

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
        if m5.empty or m15.empty or m30.empty or h1.empty:
            return None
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
        hi14, lo14 = s14["High"].sort_values(ascending=False), s14["Low"].sort_values(ascending=True)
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
            "xd9b": round(d9b-d,2), "xd9s": round(d9s-d,2), "xm15b": round(sum(m15_l)/2.98-d,2), "xm15s": round(sum(m15_h)/3.0-d,2),
            "xz": [round((d10tk+q11*k)-d,2) for k in range(1,5)], "xzdn": round(d10tk-q11-d,2),
            "gb": round(be,2), "gbs": round(be-5,2), "gbt1": round(be+10,2), "gbt2": round(be+20,2), "gbbe": round(be+5,2),
            "gs": round(se,2), "gss": round(se+6,2), "gst1": round(se-10,2), "gst2": round(se-20,2), "gsbe": round(se-6,2),
            "gd9b": round(d9b,2), "gd9s": round(d9s,2), "gm15b": round(sum(m15_l)/2.98,2), "gm15s": round(sum(m15_h)/3.0,2),
            "gz": [round(d10tk+q11*k,2) for k in range(1,5)], "gzdn": round(d10tk-q11,2)
        }
    except Exception as e:
        logging.error(f"Tahlil xatosi: {e}")
        return None

def make_msg(r, title):
    xz = " -> ".join([f"`{x}`" for x in r["xz"]])
    gz = " -> ".join([f"`{x}`" for x in r["gz"]])
    return (
        f"{title}\n"
        f"🟡 **SPOT (XAU/USD):** `${r['xau']}` | 🟠 **FUTURES (GC=F):** `${r['gc']}` *(Farq: ${r['d']})*\n"
        f"📊 **Trend:** `{r['td']}` | **15m Troyka:** `{r['tr']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 **BUY:** Spot `{r['xb']}` *(Strax `{r['xd9b']}`)* SL `{r['xbs']}` BE `{r['xbbe']}` TP1 `{r['xbt1']}` TP2 `{r['xbt2']}`\n"
        f"• Fut `{r['gb']}` *(Strax `{r['gd9b']}`)* SL `{r['gbs']}` BE `{r['gbbe']}` TP1 `{r['gbt1']}` TP2 `{r['gbt2']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔴 **SELL:** Spot `{r['xs']}` *(Strax `{r['xd9s']}`)* SL `{r['xss']}` BE `{r['xsbe']}` TP1 `{r['xst1']}` TP2 `{r['xst2']}`\n"
        f"• Fut `{r['gs']}` *(Strax `{r['gd9s']}`)* SL `{r['gss']}` BE `{r['gsbe']}` TP1 `{r['gst1']}` TP2 `{r['gst2']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔄 **M15 Revers:** Spot `{r['xm15b']}`⇄`{r['xm15s']}` | Fut `{r['gm15b']}`⇄`{r['gm15s']}`\n"
        f"🪜 **Zinapoya (`/11`={r['q11']}):** Spot {xz} (`{r['xzdn']}`) | Fut {gz} (`{r['gzdn']}`)"
    )

async def send_analysis_to_user(chat_id: int):
    wait_msg = await bot.send_message(chat_id, "⏳ SPOT va FUTURES tahlil qilinmoqda...")
    r = await asyncio.to_thread(analyze)
    try:
        await wait_msg.delete()
    except Exception:
        pass
    if r:
        await bot.send_message(chat_id, make_msg(r, "✅ **1–11 DARSLAR: SPOT & FUTURES**"), parse_mode="Markdown")
    else:
        await bot.send_message(chat_id, "⚠️ Hozircha bozor ma'lumotlarini yuklab bo'lmadi.")
        @dp.message(CommandStart())
async def cmd_start(m: types.Message):
    uid = m.from_user.id
    await m.answer("👋 **Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!**", parse_mode="Markdown")
    if not check_user(uid):
        await m.answer("🔒 **Bu yopiq bot.** Kirish uchun admin (**MUSOXON MAXMUDOV**) ruxsati kutilmoqda...", parse_mode="Markdown")
        adm_rows = db_exec("SELECT user_id FROM users WHERE is_admin=1", (), True)
        adm = ADMIN_ID if ADMIN_ID != 0 else (adm_rows[0][0] if adm_rows else None)
        if adm:
            username = f"@{m.from_user.username}" if m.from_user.username else "Username yo'q"
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Ruxsat", callback_data=f"ok_{uid}"),
                InlineKeyboardButton(text="❌ Rad", callback_data=f"no_{uid}")
            ]])
            try:
                await bot.send_message(adm, f"🆕 **Yangi qo'shilish so'rovi:**\n👤 Ism: {m.from_user.full_name}\n🔗 {username}\n🆔 ID: `{uid}`", reply_markup=kb, parse_mode="Markdown")
            except Exception as e:
                logging.error(f"Adminga xabar ketmadi: {e}")
        return
    await send_analysis_to_user(uid)

@dp.callback_query(F.data.startswith(("ok_", "no_")))
async def handle_cb(cb: types.CallbackQuery):
    is_adm_db = db_exec("SELECT is_admin FROM users WHERE user_id=?", (cb.from_user.id,), True)
    is_admin = (ADMIN_ID != 0 and cb.from_user.id == ADMIN_ID) or (is_adm_db and is_adm_db[0][0] == 1)
    if not is_admin:
        return await cb.answer("Ruxsat yo'q!", show_alert=True)
    act, tid_str = cb.data.split("_")
    tid = int(tid_str)
    db_exec("UPDATE users SET approved=? WHERE user_id=?", (1 if act == "ok" else 0, tid))
    await cb.message.edit_text(f"{cb.message.text}\n\n{'✅ RUXSAT BERILDI!' if act == 'ok' else '❌ RAD ETILDI!'}")
    await cb.answer()
    if act == "ok":
        try:
            await bot.send_message(tid, "🎉 **Admin sizga ruxsat berdi!** Ma'lumotlar yuborilmoqda...", parse_mode="Markdown")
            await send_analysis_to_user(tid)
        except Exception as e:
            logging.error(f"Foydalanuvchiga tahlil yuborishda xato: {e}")
    else:
        try:
            await bot.send_message(tid, "❌ Kechirasiz, so'rovingiz admin tomonidan rad etildi.")
        except Exception:
            pass

async def scanner():
    last_sig, last_day = "", ""
    while True:
        try:
            users = [r[0] for r in db_exec("SELECT user_id FROM users WHERE approved=1", (), True)]
            if users and (r := await asyncio.to_thread(analyze)):
                now = datetime.now(UZ_TZ)
                day = now.strftime("%Y-%m-%d")
                if now.hour == 8 and last_day != day:
                    msg = make_msg(r, f"☀️ **KUNLIK AVTO-TAHLIL ({day})**")
                    for u in users:
                        try:
                            await bot.send_message(u, msg, parse_mode="Markdown")
                        except Exception:
                            pass
                    last_day = day
                gc, xau, sid, sm, fm = r["gc"], r["xau"], None, None, None
                if abs(gc - r["gb"]) <= 1.5 or abs(gc - r["gd9b"]) <= 1.5 or (r["tr"] == "BUY" and r["td"] == "BUY"):
                    sid = f"BUY_{r['xb']}"
                    sm = f"🟡 **BU SPOT SIGNAL (XAU/USD) — 🟢 BUY**\n💰 Spot: `${xau}` | Kirish: `{r['xb']}` *(Strax: `{r['xd9b']}`)*\n🛑 SL: `{r['xbs']}` | 🛡 BE: `{r['xbbe']}` | ✅ TP1: `{r['xbt1']}` | 🚀 TP2: `{r['xbt2']}`"
                    fm = f"🟠 **BU FUTURES SIGNAL (GC=F) — 🟢 BUY**\n💰 Futures: `${gc}` | Kirish: `{r['gb']}` *(Strax: `{r['gd9b']}`)*\n🛑 SL: `{r['gbs']}` | 🛡 BE: `{r['gbbe']}` | ✅ TP1: `{r['gbt1']}` | 🚀 TP2: `{r['gbt2']}`"
                elif abs(gc - r["gs"]) <= 1.5 or abs(gc - r["gd9s"]) <= 1.5 or (r["tr"] == "SELL" and r["td"] == "SELL"):
                    sid = f"SELL_{r['xs']}"
                    sm = f"🟡 **BU SPOT SIGNAL (XAU/USD) — 🔴 SELL**\n💰 Spot: `${xau}` | Kirish: `{r['xs']}` *(Strax: `{r['xd9s']}`)*\n🛑 SL: `{r['xss']}` | 🛡 BE: `{r['xsbe']}` | ✅ TP1: `{r['xst1']}` | 🚀 TP2: `{r['xst2']}`"
                    fm = f"🟠 **BU FUTURES SIGNAL (GC=F) — 🔴 SELL**\n💰 Futures: `${gc}` | Kirish: `{r['gs']}` *(Strax: `{r['gd9s']}`)*\n🛑 SL: `{r['gss']}` | 🛡 BE: `{r['gsbe']}` | ✅ TP1: `{r['gst1']}` | 🚀 TP2: `{r['gst2']}`"
                if sid and sid != last_sig:
                    for u in users:
                        try:
                            await bot.send_message(u, sm, parse_mode="Markdown")
                            await bot.send_message(u, fm, parse_mode="Markdown")
                        except Exception:
                            pass
                    last_sig = sid
        except Exception as e:
            logging.error(f"Scanner: {e}")
        await asyncio.sleep(60)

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

asyncio.run(main())
