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

BOT_TOKEN = os.getenv("BOT_TOKEN", "9008983491:AAFQvRVJhbKh5zRow8ZitWsgWeRW5r0-gOY")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", 8080))
UZ_TZ = timezone(timedelta(hours=5))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

def init_db():
    with sqlite3.connect("quant_11.db") as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, approved INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0)")

def check_user(uid: int):
    with sqlite3.connect("quant_11.db") as conn:
        row = conn.execute("SELECT approved, is_admin FROM users WHERE user_id=?", (uid,)).fetchone()
        if row: return row[0], row[1]
        has_admin = conn.execute("SELECT 1 FROM users WHERE is_admin=1").fetchone()
        if (ADMIN_ID != 0 and uid == ADMIN_ID) or (ADMIN_ID == 0 and not has_admin):
            conn.execute("INSERT INTO users (user_id, approved, is_admin) VALUES (?, 1, 1)", (uid,))
            return 1, 1
        conn.execute("INSERT INTO users (user_id, approved, is_admin) VALUES (?, 0, 0)", (uid,))
        return 0, 0

def set_approved(uid: int, status: int):
    with sqlite3.connect("quant_11.db") as conn:
        conn.execute("UPDATE users SET approved=? WHERE user_id=?", (status, uid))

def get_approved_users():
    with sqlite3.connect("quant_11.db") as conn:
        return [r[0] for r in conn.execute("SELECT user_id FROM users WHERE approved=1").fetchall()]

def get_admin_id():
    if ADMIN_ID != 0: return ADMIN_ID
    with sqlite3.connect("quant_11.db") as conn:
        row = conn.execute("SELECT user_id FROM users WHERE is_admin=1").fetchone()
        return row[0] if row else None

def get_swings(df, n=3):
    highs, lows = df['High'].values, df['Low'].values
    s_lows, s_highs = [], []
    for i in range(len(df) - 2, 1, -1):
        if lows[i] < lows[i - 1] and lows[i] <= lows[i + 1]:
            s_lows.append(float(lows[i]))
            if len(s_lows) == n: break
    for i in range(len(df) - 2, 1, -1):
        if highs[i] > highs[i - 1] and highs[i] >= highs[i + 1]:
            s_highs.append(float(highs[i]))
            if len(s_highs) == n: break
    if len(s_lows) < n: s_lows = [float(x) for x in df['Low'].tail(n).values]
    if len(s_highs) < n: s_highs = [float(x) for x in df['High'].tail(n).values]
    return s_lows, s_highs

class QuantEngine:
    @staticmethod
    def get_spot(gc_real: float) -> float:
        try:
            st = yf.Ticker("XAUUSD=X")
            for iv in ("1h", "1d"):
                ds = st.history(period="5d", interval=iv)
                if not ds.empty: return float(ds['Close'].iloc[-1])
        except Exception as e:
            logging.warning(f"Spot zaxira: {e}")
        return gc_real - 22.4

    @staticmethod
    def analyze():
        try:
            t = yf.Ticker("GC=F")
            m5 = t.history(period="5d", interval="5m")
            m15 = t.history(period="10d", interval="15m")
            m30 = t.history(period="1mo", interval="30m")
            h1 = t.history(period="2mo", interval="1h")
            if m5.empty or m15.empty or m30.empty or h1.empty: return None

            gc = float(m5['Close'].iloc[-1])
            xau = QuantEngine.get_spot(gc)
            diff = gc - xau

            l3 = m5.iloc[-3:]
            c, o = l3['Close'].values, l3['Open'].values
            troyka = "BUY" if (c[0]>o[0] and c[1]>o[1] and c[2]>o[2]) else ("SELL" if (c[0]<o[0] and c[1]<o[1] and c[2]<o[2]) else "KUTISH")

            s14 = h1.iloc[-336:] if len(h1) >= 336 else h1
            hi14, lo14 = s14['High'].sort_values(ascending=False), s14['Low'].sort_values(ascending=True)
            h_1, l_1 = float(hi14.iloc[0]), float(lo14.iloc[0])
            h_2 = float(hi14.iloc[1]) if len(hi14) > 1 else h_1
            l_2 = float(lo14.iloc[1]) if len(lo14) > 1 else l_1
            trend = "BUY" if gc >= (h_1 + l_1 + h_2 + l_2) / 4.0 else "SELL"

            m30_l, m30_h = get_swings(m30, 3)
            b_ent, s_ent = sum(m30_l) / 2.98, sum(m30_h) / 3.0

            dm5 = m5.iloc[-288:] if len(m5) >= 288 else m5
            dval = abs(((float(dm5['Open'].iloc[0]) + float(dm5['High'].max())) / 4.0) - gc)
            q4h = (((float(dm5['Low'].min()) + dval) / 24.0) * 2.0) / 48.0
            d9_s, d9_b = (gc + q4h) + 3.0, (gc - q4h) - 2.0

            s6 = h1.iloc[-144:] if len(h1) >= 144 else h1
            f6 = float(s6['High'].max()) - float(s6['Low'].min())
            d10_t, d10_tk = gc + f6, gc - f6
            m15_l, m15_h = get_swings(m15, 3)
            m15_b, m15_s = sum(m15_l) / 2.98, sum(m15_h) / 3.0

            q11 = (d10_t - d10_tk) / 11.0
            zg = [round(d10_tk + q11 * k, 2) for k in range(1, 5)]
            zx = [round((d10_tk + q11 * k) - diff, 2) for k in range(1, 5)]

            return {
                "gc": round(gc, 2), "xau": round(xau, 2), "diff": round(diff, 2), "trend": trend, "troyka": troyka,
                "xb": round(b_ent - diff, 2), "xbsl": round(b_ent - diff - 5, 2), "xbt1": round(b_ent - diff + 10, 2), "xbt2": round(b_ent - diff + 20, 2), "xbbe": round(b_ent - diff + 5, 2),
                "xs": round(s_ent - diff, 2), "xssl": round(s_ent - diff + 6, 2), "xst1": round(s_ent - diff - 10, 2), "xst2": round(s_ent - diff - 20, 2), "xsbe": round(s_ent - diff - 6, 2),
                "xd9b": round(d9_b - diff, 2), "xd9s": round(d9_s - diff, 2), "xm15b": round(m15_b - diff, 2), "xm15s": round(m15_s - diff, 2),
                "xz": zx, "xzdn": round(d10_tk - q11 - diff, 2),
                "gb": round(b_ent, 2), "gbsl": round(b_ent - 5, 2), "gbt1": round(b_ent + 10, 2), "gbt2": round(b_ent + 20, 2), "gbbe": round(b_ent + 5, 2),
                "gs": round(s_ent, 2), "gssl": round(s_ent + 6, 2), "gst1": round(s_ent - 10, 2), "gst2": round(s_ent - 20, 2), "gsbe": round(s_ent - 6, 2),
                "gd9b": round(d9_b, 2), "gd9s": round(d9_s, 2), "gm15b": round(m15_b, 2), "gm15s": round(m15_s, 2),
                "gz": zg, "gzdn": round(d10_tk - q11, 2), "q11": round(q11, 2)
            }
        except Exception as e:
            logging.error(f"Tahlil xatosi: {e}")
            return None

def make_msg(r: dict, title: str):
    xz = " -> ".join([f"`{x}`" for x in r["xz"]])
    gz = " -> ".join([f"`{x}`" for x in r["gz"]])
    return (
        f"{title}\n🟡 **SPOT (XAU/USD):** `${r['xau']}`\n🟠 **FUTURES (GC=F):** `${r['gc']}` *(Farq: ${r['diff']})*\n"
        f"📊 **Trend:** `{r['trend']}` | **15m Troyka:** `{r['troyka']}`\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 **BUY (4 & 9-Dars):**\n• **Spot:** `{r['xb']}` *(Strax: `{r['xd9b']}`)* | SL: `{r['xbsl']}` | BE: `{r['xbbe']}` | TP1: `{r['xbt1']}` | TP2: `{r['xbt2']}`\n"
        f"• **Futures:** `{r['gb']}` *(Strax: `{r['gd9b']}`)* | SL: `{r['gbsl']}` | BE: `{r['gbbe']}` | TP1: `{r['gbt1']}` | TP2: `{r['gbt2']}`\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🔴 **SELL (4 & 9-Dars):**\n• **Spot:** `{r['xs']}` *(Strax: `{r['xd9s']}`)* | SL: `{r['xssl']}` | BE: `{r['xsbe']}` | TP1: `{r['xst1']}` | TP2: `{r['xst2']}`\n"
        f"• **Futures:** `{r['gs']}` *(Strax: `{r['gd9s']}`)* | SL: `{r['gssl']}` | BE: `{r['gsbe']}` | TP1: `{r['gst1']}` | TP2: `{r['gst2']}`\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🔄 **M15 Revers:** Spot `{r['xm15b']}`⇄`{r['xm15s']}` | Fut `{r['gm15b']}`⇄`{r['gm15s']}`\n"
        f"🪜 **Zinapoya (`/11`={r['q11']}):**\n• **Spot:** {xz} *(Past: `{r['xzdn']}`)*\n• **Futures:** {gz} *(Past: `{r['gzdn']}`)*"
    )

@dp.message(CommandStart())
async def cmd_start(m: types.Message):
    uid = m.from_user.id
    approved, _ = check_user(uid)
    await m.answer("👋 **Assalomu aleykum, MUSOXON MAXMUDOV botiga xush kelibsiz!**", parse_mode="Markdown")
    if not approved:
        await m.answer("🔒 **Bu yopiq bot.** Kirish uchun admin (**MUSOXON MAXMUDOV**) ruxsati kutilmoqda...", parse_mode="Markdown")
        adm = get_admin_id()
        if adm:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Ruxsat berish", callback_data=f"ok_{uid}"), InlineKeyboardButton(text="❌ Rad etish", callback_data=f"no_{uid}")]])
            uname = f"@{m.from_user.username}" if m.from_user.username else "yo'q"
            await bot.send_message(adm, f"🆕 **Yangi so'rov:** {m.from_user.full_name} ({uname}) | ID: `{uid}`", reply_markup=kb, parse_mode="Markdown")
        return
    await m.answer("⏳ SPOT va FUTURES tahlil qilinmoqda...")
    r = await asyncio.to_thread(QuantEngine.analyze)
    if r: await m.answer(make_msg(r, "✅ **1–11 DARSLAR: SPOT & FUTURES**"), parse_mode="Markdown")
    else: await m.answer("⚠️ Ma'lumot yuklanmoqda, biroz kuting.")

@dp.callback_query(F.data.startswith(("ok_", "no_")))
async def handle_approval(cb: types.CallbackQuery):
    act, tid = cb.data.split("_")
    tid = int(tid)
    if act == "ok":
        set_approved(tid, 1)
        await cb.message.edit_text(f"{cb.message.text}\n\n✅ **RUXSAT BERILDI!**", parse_mode="Markdown")
        try: await bot.send_message(tid, "🎉 **Admin sizga ruxsat berdi!** Pastki chap burchakdagi **Menu -> /start** tugmasini bosing.", parse_mode="Markdown")
        except Exception: pass
    else:
        set_approved(tid, 0)
        await cb.message.edit_text(f"{cb.message.text}\n\n❌ **RAD ETILDI!**", parse_mode="Markdown")
    await cb.answer()

async def scanner():
    last_sig, last_day = "", ""
    while True:
        try:
            users = get_approved_users()
            if users:
                r = await asyncio.to_thread(QuantEngine.analyze)
                if r:
                    now = datetime.now(UZ_TZ)
                    day = now.strftime("%Y-%m-%d")
                    
