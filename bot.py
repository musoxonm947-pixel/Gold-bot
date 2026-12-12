import os
import asyncio
import logging
import sqlite3
from datetime import datetime, timezone, timedelta
import yfinance as yf
from aiohttp import web
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart

BOT_TOKEN = os.getenv("BOT_TOKEN", "9008983491:AAFQvRVJhbKh5zRow8ZitWsgWeRW5r0-gOY")
PORT = int(os.getenv("PORT", 8080))
UZ_TZ = timezone(timedelta(hours=5))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def init_db():
    conn = sqlite3.connect("quant_11.db")
    conn.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()


def add_user(uid: int):
    conn = sqlite3.connect("quant_11.db")
    conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (uid,))
    conn.commit()
    conn.close()


def get_users():
    conn = sqlite3.connect("quant_11.db")
    rows = [r[0] for r in conn.execute("SELECT user_id FROM users").fetchall()]
    conn.close()
    return rows


def get_swings(df, n=3):
    highs, lows = df['High'].values, df['Low'].values
    s_lows, s_highs = [], []
    for i in range(len(df) - 2, 1, -1):
        if lows[i] < lows[i - 1] and lows[i] <= lows[i + 1]:
            s_lows.append(float(lows[i]))
            if len(s_lows) == n:
                break
    for i in range(len(df) - 2, 1, -1):
        if highs[i] > highs[i - 1] and highs[i] >= highs[i + 1]:
            s_highs.append(float(highs[i]))
            if len(s_highs) == n:
                break
    if len(s_lows) < n:
        s_lows = [float(x) for x in df['Low'].tail(n).values]
    if len(s_highs) < n:
        s_highs = [float(x) for x in df['High'].tail(n).values]
    return s_lows, s_highs


class QuantEngine:
    @staticmethod
    def get_spot_price(gc_real: float) -> float:
        try:
            spot_t = yf.Ticker("XAUUSD=X")
            df_s = spot_t.history(period="5d", interval="1h")
            if not df_s.empty:
                return float(df_s['Close'].iloc[-1])
            df_d = spot_t.history(period="5d", interval="1d")
            if not df_d.empty:
                return float(df_d['Close'].iloc[-1])
        except Exception as e:
            logging.warning(f"XAUUSD=X olishda xato, zaxira ishlatilmoqda: {e}")
        return gc_real - 22.4

    @staticmethod
    def analyze():
        try:
            t = yf.Ticker("GC=F")
            df_m5 = t.history(period="5d", interval="5m")
            df_m15 = t.history(period="10d", interval="15m")
            df_m30 = t.history(period="1mo", interval="30m")
            df_h1 = t.history(period="2mo", interval="1h")
            if df_m5.empty or df_m15.empty or df_m30.empty or df_h1.empty:
                return None

            gc_real = float(df_m5['Close'].iloc[-1])
            xau_real = QuantEngine.get_spot_price(gc_real)
            diff = gc_real - xau_real

            # 2-DARS: M5 (3 soat) + 15m Troyka
            last_3 = df_m5.iloc[-3:]
            prev_3h = df_m5.iloc[-39:-3] if len(df_m5) >= 39 else df_m5.iloc[:-3]
            farq_3h = float(prev_3h['High'].max()) - float(prev_3h['Low'].min())
            d2_talab, d2_taklif = gc_real + farq_3h, gc_real - farq_3h
            c, o = last_3['Close'].values, last_3['Open'].values
            troyka = "BUY" if (c[0] > o[0] and c[1] > o[1] and c[2] > o[2]) else ("SELL" if (c[0] < o[0] and c[1] < o[1] and c[2] < o[2]) else "KUTISH")

            # 3-DARS: 14 kunlik 4-bosqichli makro trend
            sub_14 = df_h1.iloc[-336:] if len(df_h1) >= 336 else df_h1
            hi14 = sub_14['High'].sort_values(ascending=False)
            lo14 = sub_14['Low'].sort_values(ascending=True)
            h1, l1 = float(hi14.iloc[0]), float(lo14.iloc[0])
            h2 = float(hi14.iloc[1]) if len(hi14) > 1 else h1
            l2 = float(lo14.iloc[1]) if len(lo14) > 1 else l1
            orta4 = (h1 + l1 + h2 + l2) / 4.0
            trend = "BUY" if gc_real >= orta4 else "SELL"
            farq_14 = h1 - l1
            d3_talab, d3_taklif = gc_real + farq_14, gc_real - farq_14
            d3_reak = (d3_talab + d3_taklif) / 2.0

            # 4-DARS: M30 Kirish (/2.98 & /3) + SL / TP / BE
            m30_lows, m30_highs = get_swings(df_m30, 3)
            b_ent = sum(m30_lows) / 2.98
            s_ent = sum(m30_highs) / 3.0

            # 6-DARS: Kunlik va 4 Sessiya (/4)
            lday = df_m30.iloc[-48:] if len(df_m30) >= 48 else df_m30
            fkun = min(abs(float(lday['Low'].min()) - d3_taklif), abs(d3_talab - float(lday['High'].max())))
            sqadam = ((gc_real + fkun) - (gc_real - fkun)) / 4.0
            ses_talab, ses_taklif = gc_real + sqadam, gc_real - sqadam

            # 7-DARS: Ko'zgusimon (Zerkalniy) qadamlar
            z7_sell = d3_talab - ((d3_reak - d3_taklif) / 9.0)
            z7_buy = d3_taklif + ((d3_talab - d3_reak) / 9.0)

            # 8-DARS: 3 ish kunlik Straxovka (/3)
            sub_3 = df_h1.iloc[-72:] if len(df_h1) >= 72 else df_h1
            d1h = float(sub_3['High'].iloc[0]) - float(sub_3['Low'].iloc[0])
            if d1h == 0:
                d1h = float(sub_3['High'].max() - sub_3['Low'].min()) / 3.0
            d8_q = ((gc_real + d1h) - (gc_real - d1h)) / 3.0
            d8_t2, d8_tk2 = (gc_real + d1h) + d8_q, (gc_real - d1h) - d8_q

            # 9-DARS: M5 4 soatlik (/48) + $2/$3 Straxovka qonuni
            dm5 = df_m5.iloc[-288:] if len(df_m5) >= 288 else df_m5
            dval = abs(((float(dm5['Open'].iloc[0]) + float(dm5['High'].max())) / 4.0) - gc_real)
            qkun = (float(dm5['Low'].min()) + dval) / 24.0
            q4h = ((gc_real + qkun) - (gc_real - qkun)) / 48.0
            d9_sell = (gc_real + q4h) + 3.0
            d9_buy = (gc_real - q4h) - 2.0

            # 10-DARS: 6 kunlik (/6) + M15 Stop-Revers
            sub_6 = df_h1.iloc[-144:] if len(df_h1) >= 144 else df_h1
            f6 = float(sub_6['High'].max()) - float(sub_6['Low'].min())
            d10_talab, d10_taklif = gc_real + f6, gc_real - f6
            m15_lows, m15_highs = get_swings(df_m15, 3)
            m15_b = sum(m15_lows) / 2.98
            m15_s = sum(m15_highs) / 3.0

            # 11-DARS: 11 savdo kuniga (/11) pog'onali Zinapoya
            q11 = (d10_talab - d10_taklif) / 11.0
            z_up_gc = [round(d10_taklif + q11 * k, 2) for k in range(1, 5)]
            z_up_xau = [round((d10_taklif + q11 * k) - diff, 2) for k in range(1, 5)]
                        return {
                "gc": round(gc_real, 2), "xau": round(xau_real, 2), "diff": round(diff, 2),
                "trend": trend, "troyka": troyka,
                # XAU/USD (Spot) darajalari
                "x_b": round(b_ent - diff, 2), "x_b_sl": round(b_ent - diff - 5.0, 2),
                "x_b_tp1": round(b_ent - diff + 10.0, 2), "x_b_tp2": round(b_ent - diff + 20.0, 2), "x_b_be": round(b_ent - diff + 5.0, 2),
                "x_s": round(s_ent - diff, 2), "x_s_sl": round(s_ent - diff + 6.0, 2),
                "x_s_tp1": round(s_ent - diff - 10.0, 2), "x_s_tp2": round(s_ent - diff - 20.0, 2), "x_s_be": round(s_ent - diff - 6.0, 2),
                "x_d9_b": round(d9_buy - diff, 2), "x_d9_s": round(d9_sell - diff, 2),
                "x_m15_b": round(m15_b - diff, 2), "x_m15_s": round(m15_s - diff, 2),
                "x_z_up": z_up_xau, "x_z_dn": round(d10_taklif - q11 - diff, 2),
                "x_ses_t": round(ses_talab - diff, 2), "x_ses_tk": round(ses_taklif - diff, 2),
                # GC=F (Futures) darajalari
                "g_b": round(b_ent, 2), "g_b_sl": round(b_ent - 5.0, 2),
                "g_b_tp1": round(b_ent + 10.0, 2), "g_b_tp2": round(b_ent + 20.0, 2), "g_b_be": round(b_ent + 5.0, 2),
                "g_s": round(s_ent, 2), "g_s_sl": round(s_ent + 6.0, 2),
                "g_s_tp1": round(s_ent - 10.0, 2), "g_s_tp2": round(s_ent - 20.0, 2), "g_s_be": round(s_ent - 6.0, 2),
                "g_d9_b": round(d9_buy, 2), "g_d9_s": round(d9_sell, 2),
                "g_m15_b": round(m15_b, 2), "g_m15_s": round(m15_s, 2),
                "g_z_up": z_up_gc, "g_z_dn": round(d10_taklif - q11, 2),
                "q11": round(q11, 2)
            }
        except Exception as e:
            logging.error(f"Tahlil xatosi: {e}")
            return None


def make_msg(r: dict, title: str):
    xz_str = " -> ".join([f"`{x}`" for x in r["x_z_up"]])
    gz_str = " -> ".join([f"`{x}`" for x in r["g_z_up"]])
    return (
        f"{title}\n"
        f"🟡 **XAU/USD (Spot/MT5):** `${r['xau']}`\n"
        f"🟠 **GC=F (COMEX Futures):** `${r['gc']}` *(Farq: ${r['diff']})*\n"
        f"📊 **Trend (3-Dars):** `{r['trend']}` | **15m Troyka (2-Dars):** `{r['troyka']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 **BUY DARJALARI (4 & 9-Dars):**\n"
        f"• **XAU/USD (Spot):** `{r['x_b']}` *(Strax: `{r['x_d9_b']}`)*\n"
        f"  SL: `{r['x_b_sl']}` | BE: `{r['x_b_be']}` | TP1: `{r['x_b_tp1']}` | TP2: `{r['x_b_tp2']}`\n"
        f"• **GC=F (Futures):** `{r['g_b']}` *(Strax: `{r['g_d9_b']}`)*\n"
        f"  SL: `{r['g_b_sl']}` | BE: `{r['g_b_be']}` | TP1: `{r['g_b_tp1']}` | TP2: `{r['g_b_tp2']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔴 **SELL DARJALARI (4 & 9-Dars):**\n"
        f"• **XAU/USD (Spot):** `{r['x_s']}` *(Strax: `{r['x_d9_s']}`)*\n"
        f"  SL: `{r['x_s_sl']}` | BE: `{r['x_s_be']}` | TP1: `{r['x_s_tp1']}` | TP2: `{r['x_s_tp2']}`\n"
        f"• **GC=F (Futures):** `{r['g_s']}` *(Strax: `{r['g_d9_s']}`)*\n"
        f"  SL: `{r['g_s_sl']}` | BE: `{r['g_s_be']}` | TP1: `{r['g_s_tp1']}` | TP2: `{r['g_s_tp2']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔄 **M15 Stop-Revers (10-Dars):**\n"
        f"• **Spot:** BUY `{r['x_m15_b']}` ⇄ SELL `{r['x_m15_s']}`\n"
        f"• **Futures:** BUY `{r['g_m15_b']}` ⇄ SELL `{r['g_m15_s']}`\n"
        f"🪜 **11-Dars Zinapoya (`/11`={r['q11']}):**\n"
        f"• **Spot:** {xz_str} *(Past: `{r['x_z_dn']}`)*\n"
        f"• **Futures:** {gz_str} *(Past: `{r['g_z_dn']}`)*"
    )


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    add_user(message.from_user.id)
    await message.answer("⏳ SPOT (XAU/USD) va FUTURES (GC=F) bo'yicha 1–11 darslar hisoblanmoqda...")
    r = await asyncio.to_thread(QuantEngine.analyze)
    if r:
        await message.answer(make_msg(r, "✅ **1–11 DARSLAR: SPOT & FUTURES TAHLILI**"), parse_mode="Markdown")
    else:
        await message.answer("⚠️ Ma'lumot yuklanmoqda, birozdan so'ng avtomatik yuboriladi.")


async def scanner():
    last_sig_type, last_day = "", ""
    while True:
        try:
            users = get_users()
            if users:
                r = await asyncio.to_thread(QuantEngine.analyze)
                if r:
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

                    gc, xau = r["gc"], r["xau"]
                    sig_type, spot_sig, fut_sig = None, None, None

                    if abs(gc - r["g_b"]) <= 1.5 or abs(gc - r["g_d9_b"]) <= 1.5 or (r["troyka"] == "BUY" and r["trend"] == "BUY"):
                        sig_type = f"BUY_{r['x_b']}"
                        spot_sig = (
                            f"🟡 **BU SPOT SIGNAL (XAU/USD) — 🟢 BUY**\n"
                            f"💰 **Joriy Spot narx:** `${xau}`\n"
                            f"🎯 **Kirish:** `{r['x_b']}` *(Straxovka: `{r['x_d9_b']}`)*\n"
                            f"🛑 **SL:** `{r['x_b_sl']}` | 🛡 **BE:** `{r['x_b_be']}`\n"
                            f"✅ **TP1:** `{r['x_b_tp1']}` | 🚀 **TP2:** `{r['x_b_tp2']}`"
                        )
                        fut_sig = (
                            f"🟠 **BU FUTURES SIGNAL (GC=F) — 🟢 BUY**\n"
                            f"💰 **Joriy Futures narx:** `${gc}`\n"
                            f"🎯 **Kirish:** `{r['g_b']}` *(Straxovka: `{r['g_d9_b']}`)*\n"
                            f"🛑 **SL:** `{r['g_b_sl']}` | 🛡 **BE:** `{r['g_b_be']}`\n"
                            f"✅ **TP1:** `{r['g_b_tp1']}` | 🚀 **TP2:** `{r['g_b_tp2']}`"
                        )
                    elif abs(gc - r["g_s"]) <= 1.5 or abs(gc - r["g_d9_s"]) <= 1.5 or (r["troyka"] == "SELL" and r["trend"] == "SELL"):
                        sig_type = f"SELL_{r['x_s']}"
                        spot_sig = (
                            f"🟡 **BU SPOT SIGNAL (XAU/USD) — 🔴 SELL**\n"
                            f"💰 **Joriy Spot narx:** `${xau}`\n"
                            f"🎯 **Kirish:** `{r['x_s']}` *(Straxovka: `{r['x_d9_s']}`)*\n"
                            f"🛑 **SL:** `{r['x_s_sl']}` | 🛡 **BE:** `{r['x_s_be']}`\n"
                            f"✅ **TP1:** `{r['x_s_tp1']}` | 🚀 **TP2:** `{r['x_s_tp2']}`"
                        )
                        fut_sig = (
                            f"🟠 **BU FUTURES SIGNAL (GC=F) — 🔴 SELL**\n"
                            f"💰 **Joriy Futures narx:** `${gc}`\n"
                            f"🎯 **Kirish:** `{r['g_s']}` *(Straxovka: `{r['g_d9_s']}`)*\n"
                            f"🛑 **SL:** `{r['g_s_sl']}` | 🛡 **BE:** `{r['g_s_be']}`\n"
                            f"✅ **TP1:** `{r['g_s_tp1']}` | 🚀 **TP2:** `{r['g_s_tp2']}`"
                        )

                    if sig_type and sig_type != last_sig_type:
                        for u in users:
                            try:
                                await bot.send_message(u, spot_sig, parse_mode="Markdown")
                                await bot.send_message(u, fut_sig, parse_mode="Markdown")
                            except Exception:
                                pass
                        last_sig_type = sig_type
        except Exception as e:
            logging.error(f"Scanner xatosi: {e}")
        await asyncio.sleep(60)


async def health_check(request):
    return web.Response(text="Bot ishlamoqda!")


async def main():
    init_db()
    asyncio.create_task(scanner())

    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    logging.info(f"Server {PORT}-portda ishga tushdi...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
            
