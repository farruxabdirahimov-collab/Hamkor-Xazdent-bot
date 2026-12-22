# -*- coding: utf-8 -*-
"""📣 Do'koni yo'qlar: /start → manba, raqam → xabarnoma, savol → murojaat, «Do'kon ochish».

TEST_DATABASE_URL (BO'SH sinov bazasi — jadvallari o'chiriladi!) bo'lmasa faqat sof funksiyalar.
Yangilanishlar haqiqiy dispatcher'dan o'tadi, Telegram'ga chiqish esa soxta."""
import asyncio
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.environ.get("TEST_DATABASE_URL", "")
os.environ.update(BOT_TOKEN="123456:TEST_token_not_real_xxxxxxxxxxxxxxx", DATABASE_URL=DB, ADMIN_IDS="1",
                  BUYER_BOT_TOKEN="", APP_STAGE="prod")

from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import Update

from app import start_obuna as so

ok = 0


def check(c, nom):
    global ok
    assert c, nom
    ok += 1


# ── Sof funksiyalar ──
check(so.manba_nomi("hamkorlik") == "hamkor.xazdent.uz sayti", "sayt")
check(so.manba_nomi("src_Instagram") == "instagram", "reklama")
check(so.manba_nomi("src_<b>") == "b" and so.manba_nomi("src_") == so.manba_nomi(""), "manba tozalanadi")
R = lambda q, n, r=0: {"q": q, "n": n, "r": r}
check(so.topilmaganlar([R("3 d", 1), R("3d", 2), R("n i", 9), R("aaaa", 5), R("bor", 4, 3)]) == [("3d", 3)], "guruh")
check(so.topilmaganlar([R("bond", 1), R("Bond", 1, 2)]) == [], "bir marta topilgan — topilmagan emas")
check("<b>1 xil" in so.taklif_matni([("a<b", 2)]) and "a&lt;b" in so.taklif_matni([("a<b", 2)]), "escape")
check("topa olishmadi" not in so.taklif_matni([]), "raqam yo'q — son aytilmaydi")
check("va yana 2 ta" in so.royxat([(str(i), 1) for i in range(12)]), "kesish")
check(len(so.xabar_matni([("&" * 60, 9)] * 40)) < 4096, "Telegram chegarasi")

YUB = []
BLOK = set()


async def baza():
    from app.database import get_pool
    p = await get_pool()
    async with p.acquire() as c:
        for t in ("hamkor_start_kishi", "hamkor_arizalar", "hamkor_lead_xabar", "users", "shops", "settings",
                  "search_logs", "auth_identities", "panel_logins", "seller_tg_link", "web_sessions"):
            await c.execute("DROP TABLE IF EXISTS %s CASCADE" % t)
        await c.execute("""
          CREATE TABLE users(id BIGINT PRIMARY KEY, phone TEXT, role TEXT, full_name TEXT, clinic_name TEXT, region TEXT, lang TEXT);
          CREATE TABLE shops(id SERIAL PRIMARY KEY, owner_id BIGINT, shop_name TEXT);
          CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
          CREATE TABLE search_logs(id SERIAL PRIMARY KEY, query TEXT, results_count INT, aniq INT DEFAULT 1, rasm_url TEXT, ts BIGINT);
          CREATE TABLE auth_identities(user_id BIGINT, provider TEXT, provider_uid TEXT);
          CREATE TABLE panel_logins(uid BIGINT);
          CREATE TABLE web_sessions(user_id BIGINT, revoked INT, scope TEXT);
          INSERT INTO settings VALUES('hamkor_ariza_chat_id','-100');
          INSERT INTO users(id,role) VALUES(50,'seller');
          INSERT INTO shops(owner_id,shop_name) VALUES(50,'D'); INSERT INTO panel_logins VALUES(50);""")


async def e2e():
    import app.handlers  # noqa: F401
    from aiogram.client.session.base import BaseSession
    from aiogram.types import Chat, Message, User
    from app.database import db_all, db_get, db_run
    from app.runtime import bot, dp, router
    dp.include_router(router)

    class S(BaseSession):
        async def close(self): pass
        async def stream_content(self, *a, **k): yield b""

        async def make_request(self, b, method, timeout=None):
            nom = type(method).__name__
            cid = getattr(method, "chat_id", None)
            if cid in BLOK:
                raise TelegramForbiddenError(method=method, message="blocked")
            YUB.append((nom, cid, getattr(method, "text", None) or "", getattr(method, "reply_markup", None)))
            if nom in ("SendMessage", "CopyMessage"):
                return Message(message_id=1000 + len(YUB), date=datetime.now(), chat=Chat(id=cid, type="private"),
                               from_user=User(id=123456, is_bot=True, first_name="b"))
            return True

    bot.session = S()
    n = [0]

    async def kel(uid, text=None, **kw):
        n[0] += 1
        YUB.clear()
        m = {"message_id": n[0], "date": int(time.time()), "chat": kw.pop("chat", {"id": uid, "type": "private"}),
             "from": {"id": uid, "is_bot": False, "first_name": "Ali<%d>" % uid, "username": "ali%d" % uid}, **kw}
        if text:
            m["text"] = text
        await dp.feed_update(bot, Update.model_validate({"update_id": n[0], "message": m}, context={"bot": bot}))
        return list(YUB)

    async def bos(uid, data):
        n[0] += 1
        YUB.clear()
        await dp.feed_update(bot, Update.model_validate({"update_id": n[0], "callback_query": {
            "id": "1", "chat_instance": "1", "data": data, "from": {"id": uid, "is_bot": False, "first_name": "A"},
            "message": {"message_id": 5, "date": int(time.time()), "chat": {"id": uid, "type": "private"},
                        "from": {"id": 123456, "is_bot": True, "first_name": "b"}, "text": "x"}}}, context={"bot": bot}))
        return list(YUB)

    async def qidir(q, r=0, yosh=0):
        await db_run("INSERT INTO search_logs(query,results_count,ts) VALUES(?,?,?)", (q, r, int(time.time()) - yosh))

    raqam = lambda uid, t: {"contact": {"phone_number": t, "first_name": "A", "user_id": uid}}
    url = lambda y: [b.url for _a, _c, _t, k in y if hasattr(k, "inline_keyboard") for q in k.inline_keyboard for b in q if b.url]
    K = lambda uid: db_get("SELECT * FROM hamkor_start_kishi WHERE tg_id=?", (uid,))

    await qidir("eski implant")
    await so.boshlangich()

    # /start: raqam taklifi + do'kon tugmasi; murojaatlar ro'yxatiga TUSHMAYDI, guruh bezovta qilinmaydi
    y = await kel(10, "/start src_instagram")
    check("Raqamingizni yuboring" in y[0][2] and "eski implant" in y[0][2], "taklif")
    check(y[0][3].keyboard[0][0].request_contact, "raqam tugmasi")
    check(url(y) == [so.LANDING], "do'kon tugmasi")
    check(all(c == 10 for _n, c, _t, _k in y), "guruhga xabar yo'q")
    check((await K(10))["manba"] == "instagram", "manba saqlandi")
    await kel(10, "/start")
    check((await K(10))["manba"] == "instagram", "birinchi manba o'zgarmaydi")

    # Savol — hech narsa bosmasdan, chatga yoziladi → guruhga manba bilan
    y = await kel(10, "Komissiya <qancha>?")
    g = [t for _n, c, t, _k in y if c == -100]
    check(len(g) == 1 and "Komissiya &lt;qancha&gt;?" in g[0] and "Manba: instagram" in g[0], "murojaat manba bilan")
    check(any(c == 10 and "yuborildi" in t for _n, c, t, _k in y), "tasdiq")
    lead = await db_all("SELECT * FROM hamkor_arizalar WHERE tg_id=10")
    check(len(lead) == 1 and lead[0]["izoh"] == "Komissiya <qancha>?", "admin ro'yxatida")
    # Menejer guruhda reply qiladi → odamga yetadi
    mid = (await db_get("SELECT msg_id FROM hamkor_lead_xabar WHERE tg_id=10"))["msg_id"]
    y = await kel(77, "Bepul", chat={"id": -100, "type": "supergroup"}, reply_to_message={
        "message_id": mid, "date": 1, "chat": {"id": -100, "type": "supergroup"},
        "from": {"id": 123456, "is_bot": True, "first_name": "b"}, "text": "x"})
    check(any(c == 10 and "Bepul" in t for _n, c, t, _k in y), "menejer javobi yetdi")

    # Bir vaqtda kelgan ikki xabar — bitta murojaat qatori
    await asyncio.gather(kel(11, "a savol"), kel(11, "b savol"))
    check(len(await db_all("SELECT id FROM hamkor_arizalar WHERE tg_id=11")) == 1, "takror qator yo'q")

    # Raqam: begonaniki rad, o'ziniki — yoziladi, darhol birinchi ro'yxat
    await kel(12, "/start hamkorlik")
    y = await kel(12, contact={"phone_number": "998901112233", "first_name": "B", "user_id": 99})
    check("sizning raqamingiz emas" in y[0][2] and not (await K(12))["telefon"], "begona kontakt")
    y = await kel(12, **raqam(12, "+998901112233"))
    check((await K(12))["telefon"] == "+998901112233", "raqam")
    check(any(c == -100 and "+998901112233" in t and "hamkor.xazdent.uz" in t for _n, c, t, _k in y), "guruhga raqam")
    check(any(c == 12 and "eski implant" in t for _n, c, t, _k in y) and url(y) == [so.LANDING], "darhol ro'yxat")
    y = await kel(12, "/start")
    check("Raqamingiz bizda bor" in y[0][2] and not hasattr(y[0][3], "keyboard"), "qayta so'ralmaydi")

    # Ulangan sotuvchi — bu oqimga tushmaydi
    y = await kel(50, "/start")
    check(await K(50) is None and "xush kelibsiz" in y[0][2], "sotuvchi menyusi")

    # Tarqatish
    T = lambda h, d=22: datetime(2026, 12, d, h, 3, tzinfo=so.TOSHKENT)
    yubor = lambda: sorted({c for _n, c, _t, _k in YUB})
    check(await so.tekshir(T(9)) == (0, 0), "eski qidiruvlar yuborilmaydi")
    await qidir("yangi bond"); await qidir("topilgan", 4); YUB.clear()
    check(await so.tekshir(T(10)) == (0, 0), "10:00 — slot emas")
    check(await so.tekshir(T(15)) == (1, 0) and yubor() == [12], "15:00 — faqat raqam bergan")
    check("yangi bond" in YUB[0][2] and "eski implant" not in YUB[0][2] and "topilgan" not in YUB[0][2], "faqat yangisi")
    check(await so.tekshir(T(15)) == (0, 0), "bir slot — bir marta")
    check(await so.tekshir(T(18)) == (0, 0), "yangi qidiruv yo'q — xabar yo'q")
    YUB.clear()
    a, b = await so.tekshir(T(12, 23))
    check((a, b) == (0, 2) and yubor() == [10, 11], "12:00 — raqamsizlarga eslatma")

    # 🔕 va blok
    await bos(12, "hs_stop")
    await qidir("yana bir narsa")
    check(await so.tekshir(T(15, 23)) == (0, 0), "to'xtatgan odamga yo'q")
    await kel(12, "/start")
    check((await K(12))["obuna"] == 0, "/start tanlovni bekor qilmaydi")
    await bos(12, "hs_yoq"); BLOK.add(12); await qidir("uchinchi narsa")
    check(await so.tekshir(T(18, 23)) == (0, 0) and (await K(12))["bloklagan"] == 1, "bloklagan belgilanadi")
    BLOK.clear(); await kel(12, "/start")
    check((await K(12))["bloklagan"] == 0, "qaytsa — ochiladi")
    y = await bos(10, "hs_raqam")
    check(any(hasattr(k, "keyboard") for _n, _c, _t, k in y), "raqam tugmasi eslatmadan")

    # Do'kon ochdi → asosiy servisdan oladi, bu yerdan ikkinchi marta kelmaydi
    await db_run("INSERT INTO users(id,role) VALUES(12,'seller')"); await qidir("to'rtinchi narsa")
    check(await so.tekshir(T(21, 23)) == (0, 0), "sotuvchiga ikki marta kelmaydi")
    await db_run("DELETE FROM users WHERE id=12")
    await db_run("INSERT INTO settings VALUES('qidiruv_xabar','0')"); await qidir("beshinchi")
    check(await so.tekshir(T(9, 24)) == (0, 0), "admin o'chirgan")


async def main():
    if DB:
        await baza()
        await e2e()


asyncio.run(main())
print("✅ start_obuna: %d ta tekshiruv o'tdi%s" % (ok, "" if DB else " (bazasiz qism)"))
