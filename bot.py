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
    def analyze():
        try:
            t = yf.Ticker("GC=F")
            df_m5 = t.history(period="5d", interval="5m")
            df_m15 = t.history(period="10d", interval="15m")
            df_m30 = t.history(period="1mo", interval="30m")
            df_h1 = t.history(period="2mo", interval="1h")
            if df_m5.empty or df_m15.empty or df_m30.empty or df_h1.empty:
                return None

            real = float(df_m5['Close'].iloc[-1])

            # 2-DARS: M5 (3 soat) + 15m Troyka
            last_3 = df_m5.iloc[-3:]
            prev_3h = df_m5.iloc[-39:-3] if len(df_m5) >= 39 else df_m5.iloc[:-3]
            farq_3h = float(prev_3h['High'].max()) - float(prev_3h['Low'].min())
            d2_talab, d2_taklif = real + farq_3h, real - farq_3h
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
            trend = "BUY" if real >= orta4 else "SELL"
            farq_14 = h1 - l1
            d3_talab, d3_taklif = real + farq_14, real - farq_14
            d3_reak = (d3_talab + d3_taklif) / 2.0

            # 4-DARS: M30 Kirish (/2.98 & /3) + SL / TP / BE
            m30_lows, m30_highs = get_swings(df_m30, 3)
            b_ent = sum(m30_lows) / 2.98
            s_ent = sum(m30_highs) / 3.0

            # 6-DARS: Kunlik va 4 Sessiya (/4)
            lday = df_m30.iloc[-48:] if len(df_m30) >= 48 else df_m30
            fkun = min(abs(float(lday['Low'].min()) - d3_taklif), abs(d3_talab - float(lday['High'].max())))
            sqadam = ((real + fkun) - (real - fkun)) / 4.0
            ses_talab, ses_taklif = real + sqadam, real - sqadam

            # 7-DARS: Ko'zgusimon (Zerkalniy) qadamlar
            z7_sell = d3_talab - ((d3_reak - d3_taklif) / 9.0)
            z7_buy = d3_taklif + ((d3_talab - d3_reak) / 9.0)

            # 8-DARS: 3 ish kunlik Straxovka (/3)
            sub_3 = df_h1.iloc[-72:] if len(df_h1) >= 72 else df_h1
            d1h = float(sub_3['High'].iloc[0]) - float(sub_3['Low'].iloc[0])
            if d1h == 0:
                d1h = float(sub_3['High'].max() - sub_3['Low'].min()) / 3.0
            d8_q = ((real + d1h) - (real - d1h)) / 3.0
            d8_t2, d8_tk2 = (real + d1h) + d8_q, (real - d1h) - d8_q

            # 9-DARS: M5 4 soatlik (/48) + $2/$3 Straxovka qonuni
            dm5 = df_m5.iloc[-288:] if len(df_m5) >= 288 else df_m5
            dval = abs(((float(dm5['Open'].iloc[0]) + float(dm5['High'].max())) / 4.0) - real)
            qkun = (float(dm5['Low'].min()) + dval) / 24.0
            q4h = ((real + qkun) - (real - qkun)) / 48.0
            d9_sell = (real + q4h) + 3.0
            d9_buy = (real - q4h) - 2.0

            # 10-DARS: 6 kunlik (/6) + M15 Stop-Revers
            sub_6 = df_h1.iloc[-144:] if len(df_h1) >= 144 else df_h1
            f6 = float(sub_6['High'].max()) - float(sub_6['Low'].min())
            d10_talab, d10_taklif = real + f6, real - f6
            m15_lows, m15_highs = get_swings(df_m15, 3)
            m15_b = sum(m15_lows) / 2.98
            m15_s = sum(m15_highs) / 3.0
                        # 11-DARS: 11 savdo kuniga (/11) pog'onali Zinapoya
            q11 = (d10_talab - d10_taklif) / 11.0
            z_up = [round(d10_taklif + q11 * k, 2) for k in range(1, 5)]
            z_dn = round(d10_taklif - q11, 2)

            return {
                "real": round(real, 2), "trend": trend, "troyka": troyka,
                "b_ent": round(b_ent, 2), "b_sl": round(b_ent - 5.0, 2),
                "b_tp1": round(b_ent + 10.0, 2), "b_tp2": round(b_ent + 20.0, 2), "b_be": round(b_ent + 5.0, 2),
                "s_ent": round(s_ent, 2), "s_sl": round(s_ent + 6.0, 2),
                "s_tp1": round(s_ent - 10.0, 2), "s_tp2": round(s_ent - 20.0, 2), "s_be": round(s_ent - 6.0, 2),
                "m15_b": round(m15_b, 2), "m15_s": round(m15_s, 2),
                "d9_b": round(d9_buy, 2), "d9_s": round(d9_sell, 2),
                "ses_t": round(ses_talab, 2), "ses_tk": round(ses_taklif, 2),
                "d2_t": round(d2_talab, 2), "d2_tk": round(d2_taklif, 2),
                "d8_t": round(d8_t2, 2), "d8_tk": round(d8_tk2, 2),
                "z7_s": round(z7_sell, 2), "z7_b": round(z7_buy, 2),
                "q11": round(q11, 2), "z_up": z_up, "z_dn": z_dn
            }
        except Exception as e:
            logging.error(f"Tahlil xatosi: {e}")
            return None


def make_msg(r: dict, title: str):
    z_str = " -> ".join([f"`{x}`" for x in r["z_up"]])
    return (
        f"{title}\n"
        f"💰 **XAU/USD Real narx:** `${r['real']}`\n"
        f"📊 **Trend (3-Dars):** `{r['trend']}` | **15m Troyka (2-Dars):** `{r['troyka']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 **BUY (4-Dars M30):** `{r['b_ent']}` | **-$2 Straxovka:** `{r['d9_b']}`\n"
        f"• SL: `{r['b_sl']}` | BE (+5): `{r['b_be']}` | TP1: `{r['b_tp1']}` | TP2: `{r['b_tp2']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔴 **SELL (4-Dars M30):** `{r['s_ent']}` | **+$3 Straxovka:** `{r['d9_s']}`\n"
        f"• SL: `{r['s_sl']}` | BE (-6): `{r['s_be']}` | TP1: `{r['s_tp1']}` | TP2: `{r['s_tp2']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔄 **M15 Stop-Revers (10-Dars):** BUY `{r['m15_b']}` ⇄ SELL `{r['m15_s']}`\n"
        f"🪜 **11-Dars Zinapoya (`/11`={r['q11']}):** {z_str} (Past: `{r['z_dn']}`)\n"
        f"🌍 **Sessiya (6-Dars):** `{r['ses_t']}` / `{r['ses_tk']}`\n"
        f"⚡ **3 Soatlik (2-Dars):** `{r['d2_t']}` / `{r['d2_tk']}`\n"
        f"🛡 **3 Kunlik (8-Dars):** `{r['d8_t']}` / `{r['d8_tk']}`\n"
        f"🪞 **Ko'zgusimon (7-Dars):** `{r['z7_s']}` / `{r['z7_b']}`\n"
        f"🏛 **Fundamental (5-Dars):** `$1,500 - $1,800`"
    )


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    add_user(message.from_user.id)
    await message.answer("⏳ 1–11 darslar asosida bozor avtomatik hisoblanmoqda...")
    r = await asyncio.to_thread(QuantEngine.analyze)
    if r:
        await message.answer(make_msg(r, "✅ **1–11 DARSLAR: TO'LIQ AVTO-TAHLIL**"), parse_mode="Markdown")
    else:
        await message.answer("⚠️ Ma'lumot yuklanmoqda, birozdan so'ng avtomatik yuboriladi.")


async def scanner():
    last_sig, last_day = "", ""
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

                    real, sig = r["real"], None
                    if abs(real - r["b_ent"]) <= 1.5 or abs(real - r["d9_b"]) <= 1.5 or (r["troyka"] == "BUY" and r["trend"] == "BUY"):
                        sig = f"🚨 **BUY SIGNAL:** `${real}`\nKirish: `{r['b_ent']}` (Strax: `{r['d9_b']}`)\nSL: `{r['b_sl']}` | TP1: `{r['b_tp1']}` | BE: `{r['b_be']}`"
                    elif abs(real - r["s_ent"]) <= 1.5 or abs(real - r["d9_s"]) <= 1.5 or (r["troyka"] == "SELL" and r["trend"] == "SELL"):
                        sig = f"🚨 **SELL SIGNAL:** `${real}`\nKirish: `{r['s_ent']}` (Strax: `{r['d9_s']}`)\nSL: `{r['s_sl']}` | TP1: `{r['s_tp1']}` | BE: `{r['s_be']}`"

                    if sig and sig != last_sig:
                        for u in users:
                            try:
                                await bot.send_message(u, sig, parse_mode="Markdown")
                            except Exception:
                                pass
                        last_sig = sig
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
    
