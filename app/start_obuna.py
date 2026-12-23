# -*- coding: utf-8 -*-
"""📣 Do'koni yo'q odamlar: /start bosdi → raqam → «vrachlar nima izladi» xabarnomasi.

Asosiy servisdagi yig'ma xabar (xazdent-bot `app/qidiruv.py`) FAQAT do'kon egalariga
(`users.role='seller'`) boradi. Bu modul do'koni yo'qlarga:

  • Odamning DARAJASI (5 Start → 1 TOP) faktdan hisoblanadi, botda faqat keyingi qadam aytiladi.
  • Raqamsiz savol QABUL QILINMAYDI, lekin saqlanadi va raqam kelganda menejerga o'zi ketadi.
  • `/start` bosgan har kim `hamkor_start_kishi` ga yoziladi (manbasi bilan).
  • RAQAM BERGANLAR — 9, 12, 15, 18, 21 da (Toshkent): oxirgi xabardan beri izlangan so'zlar.
  • RAQAM BERMAGANLAR — kuniga bitta (12:00) eslatma: «vrachlar N ta mahsulotni topa olmadi».
  • Topilmagan so'z bo'lmasa — xabar YO'Q. «🔕» bosgan, botni bloklagan yoki do'kon ochib
    botga ulangan odamga ham yo'q (ulanganlar xabarni asosiy servisdan oladi — ikki marta kelmasin).

⚠️ `hamkor_arizalar` (menejerlar ro'yxati) ga /start'ning o'zi YOZILMAYDI — faqat raqam yoki
savol yuborganlar tushadi, aks holda ro'yxat shunchaki kirib chiqqanlar bilan to'lardi.

🔒 Anonimlik: xabarda faqat so'z va soni — kim izlagani yo'q.
Admin paneldagi «qidiruv xabari» o'chirilsa (`settings.qidiruv_xabar`='0') — bu ham to'xtaydi.
"""
import asyncio
import html
import logging
import re
import time
from datetime import datetime, timedelta, timezone

from aiogram import F
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.config import HAMKOR_URL
from app.database import db_all, db_get, db_run, get_setting, update_setting
from app.runtime import bot, router

log = logging.getLogger(__name__)

TOSHKENT = timezone(timedelta(hours=5))
SOATLAR = (9, 12, 15, 18, 21)       # raqam berganlar (asosiy servis bilan bir xil vaqt)
ESLATMA_SOAT = 12                   # raqam bermaganlar — kuniga bir marta
TOP = 10
K_ID = "hamkor_start_oxirgi_id"     # shu id gacha bo'lgan qidiruvlar yuborilgan
K_SLOT = "hamkor_start_slot"        # "2026-12-22 12" — bir slot bir marta
_JADVAL = {"ok": False}
_BELGI = re.compile(r"[\W_]+", re.U)


async def jadval():
    if _JADVAL["ok"]:
        return
    await db_run("""CREATE TABLE IF NOT EXISTS hamkor_start_kishi (
        tg_id BIGINT PRIMARY KEY, ism TEXT DEFAULT '', tg_user TEXT DEFAULT '',
        manba TEXT DEFAULT '', telefon TEXT DEFAULT '', obuna INTEGER DEFAULT 1,
        bloklagan INTEGER DEFAULT 0, kutish TEXT DEFAULT '', kutish_ts BIGINT DEFAULT 0,
        shartnoma_ts BIGINT DEFAULT 0, created_at BIGINT DEFAULT 0, updated_at BIGINT DEFAULT 0)""")
    await db_run("""CREATE TABLE IF NOT EXISTS hamkor_start_savol (
        id SERIAL PRIMARY KEY, tg_id BIGINT NOT NULL, msg_id BIGINT NOT NULL,
        matn TEXT DEFAULT '', created_at BIGINT DEFAULT 0)""")
    from app.hamkor_lead import _jadval as _lead_jadval
    await _lead_jadval()              # daraja `hamkor_arizalar` dan ham o'qiydi
    _JADVAL["ok"] = True


# ── Manba ────────────────────────────────────────────────────────────────────
def manba_nomi(args) -> str:
    """/start parametri → manba. `src_<nom>` — reklama havolasi (t.me/<bot>?start=src_instagram)."""
    a = str(args or "").strip().lower()
    if a == "hamkorlik":
        return "hamkor.xazdent.uz sayti"
    if a.startswith("src_"):
        nom = re.sub(r"[^a-z0-9_-]", "", a[4:])[:40]
        if nom:
            return nom
    return "Telegram bot (/start)"


async def kishi(tgid):
    await jadval()
    return await db_get("SELECT * FROM hamkor_start_kishi WHERE tg_id=?", (int(tgid),))


async def eslab_qol(u, args=None):
    """Odamni yozib qo'yadi. Manba — BIRINCHI kelgani (keyingi /start uni o'zgartirmaydi).
    «🔕» bosgan odamning tanlovi saqlanadi; botga qaytgani uchun faqat `bloklagan` olinadi."""
    await jadval()
    now = int(time.time())
    await db_run(
        "INSERT INTO hamkor_start_kishi(tg_id,ism,tg_user,manba,created_at,updated_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT (tg_id) DO UPDATE SET ism=EXCLUDED.ism, tg_user=EXCLUDED.tg_user, bloklagan=0, "
        "updated_at=EXCLUDED.updated_at",
        (int(u.id), (u.full_name or "")[:120], u.username or "", manba_nomi(args), now, now))
    # Raqamini ilgari (shu jadvaldan oldin) menejerga bergan odamdan qayta so'ralmaydi
    await db_run(
        "UPDATE hamkor_start_kishi k SET telefon=a.telefon FROM hamkor_arizalar a WHERE k.tg_id=? AND k.telefon='' "
        "AND a.manba='telegram' AND a.tg_id=k.tg_id AND COALESCE(a.telefon,'')<>''", (int(u.id),))


async def raqam_yoz(tgid, tel):
    """Raqam berdi = xabarnomaga rozi → obuna yoqiladi."""
    await jadval()
    await db_run("UPDATE hamkor_start_kishi SET telefon=?, obuna=1, updated_at=? WHERE tg_id=?",
                 (tel, int(time.time()), int(tgid)))


# ── Izlangan so'zlar ─────────────────────────────────────────────────────────
def _ixcham(q) -> str:
    return _BELGI.sub("", str(q or "").lower())


def manosiz(q) -> bool:
    """«n i», «a», «aaaa» — ko'rsatishga arzimaydi (asosiy servis app/izlangan.py bilan bir qoida)."""
    c = _ixcham(q)
    if len(c) < 2 or len(set(c)) == 1:
        return True
    b = [_ixcham(x) for x in str(q or "").split()]
    b = [x for x in b if x]
    return bool(b) and all(len(x) == 1 for x in b) and not any(ch.isdigit() for ch in c)


def topilmaganlar(rows) -> list:
    """[(so'z, necha marta)] — faqat hech topilmaganlari, ko'p izlangani oldin."""
    g = {}
    for r in rows or []:
        q = " ".join(str(r["q"] or "").split())
        if manosiz(q):
            continue
        x = g.setdefault(_ixcham(q), {"q": q, "eng": 0, "n": 0, "r": 0})
        n = int(r["n"])
        if n > x["eng"]:
            x["q"], x["eng"] = q, n
        x["n"] += n
        x["r"] = max(x["r"], int(r["r"] or 0))
    return [(x["q"], x["n"]) for x in sorted(g.values(), key=lambda x: (-x["n"], x["q"])) if x["r"] == 0]


_SQL = ("SELECT LOWER(TRIM(query)) AS q, COUNT(*) AS n, MAX(results_count) AS r FROM search_logs "
        "WHERE aniq=1 AND TRIM(query)<>'' AND rasm_url IS NULL AND %s GROUP BY LOWER(TRIM(query))")


async def oxirgi(kun=7) -> list:
    """Oxirgi N kunda topilmagan so'zlar. Xato bo'lsa bo'sh — /start javobi to'xtamasin."""
    try:
        return topilmaganlar(await db_all(_SQL % "ts>?", (int(time.time()) - int(kun) * 86400,)))
    except Exception as e:
        log.warning("start_obuna: qidiruvlar o'qilmadi: %s", e)
        return []


def royxat(sozlar, top=TOP) -> str:
    q = ["• %s — %d marta" % (html.escape(s[:60]), n) for s, n in sozlar[:top]]
    if len(sozlar) > top:
        q.append("… va yana %d ta" % (len(sozlar) - top))
    return "\n".join(q)


# ── 🪜 Darajalar ─────────────────────────────────────────────────────────────
# 5 Start → 4 Comfort (raqam) → 3 Biznes (firma nomi + INN YOKI ochilgan do'kon)
# → 2 Hamkor (shartnoma = XazDent oilasi) → 1 TOP (tahririyat admin panelda belgilaydi).
# Daraja USTUNDA SAQLANMAYDI — faktdan hisoblanadi, aks holda eskirib qolardi.
# ⚠️ Odamga faqat KEYINGI BITTA qadam aytiladi (egasining talabi, 2026-12-22).
DARAJA = {5: "Start", 4: "Comfort", 3: "Biznes", 2: "Hamkor", 1: "TOP hamkor"}


async def _dokon_daraja(shart, qiymat):
    """Eng yaxshi do'koni bo'yicha 3|2|1, do'kon bo'lmasa None. `sotuvchi_turi` / `top_hamkor` — xazdent-bot
    ustunlari; to_jsonb orqali o'qiladi: ustun hali yo'q bo'lsa ham so'rov yiqilmaydi."""
    r = await db_get(
        "SELECT MIN(CASE WHEN COALESCE(to_jsonb(s)->>'sotuvchi_turi','')='mehmon' THEN 3 "
        "WHEN to_jsonb(s)->>'top_hamkor'='1' THEN 1 ELSE 2 END) AS d FROM shops s " + shart, (qiymat,))
    return int(r["d"]) if r and r["d"] else None


async def sotuvchi_daraja_matni(uid) -> str:
    """Panelga ulangan sotuvchi menyusiga: darajasi va keyingi qadam (Markdown'siz oddiy matn)."""
    d = await _dokon_daraja("WHERE s.owner_id=?", int(uid))
    if not d:
        return ""
    return "🪜 Darajangiz: %s (%d-daraja)\n%s" % (DARAJA[d], d, {
        3: "⬆️ Hamkor (2-daraja): to'liq shartnoma oling va to'lovlarni saytda qabul qiling.",
        2: "⬆️ TOP hamkor (1-daraja): eng faol do'konlarni XazDent tahririyati tanlaydi.",
        1: "Do'koningiz nomi yonida vrachlarga tasdiqlangan belgi ko'rinadi."}[d])


async def daraja(tgid) -> tuple:
    """→ (daraja 5..1, do'koni bormi). Raqamni Telegram tasdiqlagan — do'kon shu raqam bo'yicha topiladi."""
    tel = ((await kishi(tgid)) or {}).get("telefon") or ""
    if not tel:
        return 5, False
    d = await _dokon_daraja("JOIN users u ON u.id=s.owner_id "
                            "WHERE right(regexp_replace(COALESCE(u.phone,''),'[^0-9]','','g'),9)=?", tel[-9:])
    if d:
        return d, True
    firma = await db_get("SELECT 1 AS x FROM hamkor_arizalar WHERE COALESCE(inn,'')<>'' "
                         "AND (tg_id=? OR telefon=?) LIMIT 1", (int(tgid), tel))
    return (3 if firma else 4), False


def _b(matn, data):
    return InlineKeyboardButton(text=matn, callback_data=data)


def kabinet_tugma(matn):
    # Mini App: telefon + SMS bilan o'zi do'kon ochadi yoki mavjudiga kiradi (hamkor.html showNeedLogin)
    return InlineKeyboardButton(text=matn, web_app=WebAppInfo(url=HAMKOR_URL + "/?kirish=1"))


def tugmalar(d, dokon=False, stop=False):
    """Darajaga mos KEYINGI qadam tugmalari. stop — xabarnoma ostidagi «🔕»."""
    q = []
    if d == 5:
        q.append([_b("📱 Raqamimni ulashish", "hs_raqam")] if stop else [kabinet_tugma("🔐 Do'konim bor — kirish")])
    elif d == 4:
        q += [[_b("🏢 Firma nomi va INN yozish", "hs_firma")], [kabinet_tugma("🏪 Do'kon ochish")]]
    elif d < 3:
        q.append([kabinet_tugma("🏪 Kabinetga kirish")])
    else:
        q += [[kabinet_tugma("➕ Mahsulot joylash" if dokon else "🏪 Do'kon ochish")],
              [_b("📄 Shartnoma olish", "hs_shartnoma")]]
    if stop:
        q.append([_b("🔕 Kerak emas", "hs_stop")])
    return InlineKeyboardMarkup(inline_keyboard=q)


def holat_matni(d, sozlar=(), dokon=False) -> str:
    """Odamning darajasi, hozirgi imkoniyati va faqat keyingi bitta qadam."""
    t = ["🤝 <b>XazDent Hamkor</b>", "", "Darajangiz: <b>%s (%d-daraja)</b>" % (DARAJA[d], d)]
    if d == 5:
        t.append("Kuniga 1 ta xabar olasiz: vrachlar izlab, topa olmagan mahsulotlar.")
        if sozlar:
            t += ["", "🔎 Oxirgi 7 kunda <b>%d xil mahsulot</b> topilmadi. Masalan: %s." % (
                len(sozlar), ", ".join("«%s»" % html.escape(s[:40]) for s, _n in sozlar[:3]))]
        t += ["", "⬆️ <b>Comfort (4-daraja)</b> — menejerga savol berasiz va ro'yxatni kuniga 5 martagacha olasiz.",
              "Buning uchun raqamingizni ulashing 👇"]
    elif d == 4:
        t += ["Savolingizni shu chatga yozing — menejer shu yerda javob beradi.",
              "", "⬆️ <b>Biznes (3-daraja)</b> — mahsulotlaringizni vrachlarga ko'rsatasiz.",
              "Buning uchun firma nomi va INN ni yozing yoki do'kon oching 👇"]
    elif d == 2:
        t += ["Shartnomangiz bor: buyurtma va to'lovlar saytda.",
              "", "⬆️ <b>TOP hamkor (1-daraja)</b> — eng faol do'konlarni XazDent tahririyati tanlaydi.",
              "Mahsulotlaringiz, narx va qoldiq yangi tursin 👇"]
    elif d == 1:
        t += ["Do'koningiz nomi yonida vrachlarga tasdiqlangan belgi ko'rinadi. Rahmat!"]
    else:
        t += ["Endi mahsulot joylang — vrachlar sizni topadi." if dokon else "Endi do'kon ochib, mahsulot joylang.",
              "", "⬆️ <b>Hamkor (2-daraja)</b> — tasdiqlangan do'kon maqomi.",
              "To'liq shartnoma oling: mijozdan qo'ng'iroq emas, to'g'ridan-to'g'ri to'lov qabul qilasiz 👇"]
    return "\n".join(t)


def xabar_matni(sozlar) -> str:
    return ("🔎 <b>Vrachlar XazDent'da izladi, lekin topa olmadi:</b>\n\n" + royxat(sozlar) +
            "\n\nSizda bormi? Joylab qo'ying — keyingi safar vrach sizni topadi.")


def eslatma_matni(sozlar) -> str:
    return ("🔎 Oxirgi 24 soatda vrachlar <b>%d ta mahsulotni topa olmadi</b>:\n\n" % len(sozlar) +
            royxat(sozlar, 3) + "\n\n📱 Raqamingizni ulashsangiz, to'liq ro'yxatni olasiz va menejerga savol bera olasiz.")


# ── ✋ Raqamsiz savol — yo'qolmaydi, raqam kelganda o'zi ketadi ───────────────
SAVOL_MAX = 10


async def savol_saqla(msg) -> bool:
    """→ saqlandimi. Bir odamdan ko'pi bilan SAVOL_MAX ta."""
    await jadval()
    r = await db_get("SELECT COUNT(*) AS n FROM hamkor_start_savol WHERE tg_id=?", (msg.from_user.id,))
    if int(r["n"]) >= SAVOL_MAX:
        return False
    await db_run("INSERT INTO hamkor_start_savol(tg_id,msg_id,matn,created_at) VALUES(?,?,?,?)",
                 (msg.from_user.id, msg.message_id, msg.text or "", int(time.time())))
    return True


async def savollar(tgid) -> list:
    await jadval()
    return await db_all("SELECT * FROM hamkor_start_savol WHERE tg_id=? ORDER BY id", (int(tgid),)) or []


async def savol_ochir(sid):
    await db_run("DELETE FROM hamkor_start_savol WHERE id=?", (int(sid),))


# ── 🏢 Firma nomi va INN: ikki savol ─────────────────────────────────────────
# Kutish BAZADA (FSM emas): MemoryStorage deploy'da tozalanadi, ulanmagan odamning xabarini esa
# to'siq (seller_link._faqat_ulangan) state handler'lardan OLDIN ushlaydi.
KUTISH_MUDDAT = 3600


async def kutish_qoy(tgid, nima):
    await db_run("UPDATE hamkor_start_kishi SET kutish=?, kutish_ts=? WHERE tg_id=?",
                 (nima, int(time.time()), int(tgid)))


def inn_ol(matn) -> str:
    """9 raqam (STIR) yoki 14 raqam (JShShIR); boshqasi — bo'sh. Orasidagi bo'shliq va «INN» so'zi mumkin."""
    t = re.sub(r"(?i)\b(inn|stir|jshshir|инн|стир)\b", "", str(matn or ""))
    t = re.sub(r"[\s:.№#-]+", "", t)
    return t if re.fullmatch(r"[0-9]{9}|[0-9]{14}", t) else ""


def _bekor():
    return InlineKeyboardMarkup(inline_keyboard=[[_b("Keyinroq", "hs_bekor")]])


async def firma_javob(msg, lead) -> bool:
    """Firma nomi / INN kutilayotgan bo'lsa — javobni oladi. → True: xabar savol EMAS edi."""
    k = await kishi(msg.from_user.id) or {}
    if not k.get("kutish") or time.time() - int(k.get("kutish_ts") or 0) > KUTISH_MUDDAT:
        return False
    matn = " ".join((msg.text or "").split())
    if "?" in matn:
        return False                  # savol yozdi — menejerga ketsin, kutish davom etadi
    if k["kutish"] == "firma":
        if not 2 <= len(matn) <= 160:
            await msg.answer("Firma yoki do'kon nomini matn bilan yozing.", parse_mode=None, reply_markup=_bekor())
            return True
        await db_run("UPDATE hamkor_arizalar SET korxona=? WHERE id=?", (matn, int(lead["id"])))
        await kutish_qoy(msg.from_user.id, "inn")
        await msg.answer("Endi INN (STIR) ni yozing: 9 ta raqam. YaTT bo'lsangiz, JShShIR — 14 ta raqam.",
                         parse_mode=None, reply_markup=_bekor())
        return True
    inn = inn_ol(matn)
    if not inn:
        await msg.answer("INN 9 ta, JShShIR 14 ta raqam bo'ladi. Qayta yozing yoki «Keyinroq» ni bosing.",
                         parse_mode=None, reply_markup=_bekor())
        return True
    await db_run("UPDATE hamkor_arizalar SET inn=?, updated_at=? WHERE id=?", (inn, int(time.time()), int(lead["id"])))
    await kutish_qoy(msg.from_user.id, "")
    from app.hamkor_lead import lead_xabarnoma
    await lead_xabarnoma(msg.from_user, "🏢 <b>Firma nomi va INN yubordi</b> — Biznes (3-daraja)")
    d, dokon = await daraja(msg.from_user.id)
    await msg.answer("🎉 Tabriklaymiz!\n\n" + holat_matni(d, dokon=dokon), parse_mode="HTML",
                     reply_markup=tugmalar(d, dokon))
    return True


# ── Tugmalar ─────────────────────────────────────────────────────────────────
@router.callback_query(F.data == "hs_raqam")
async def hs_raqam(call: CallbackQuery):
    await call.answer()
    await eslab_qol(call.from_user)
    await _raqam_sora(call.from_user.id)


async def _raqam_sora(tg):
    from app.seller_link import _kontakt_kb
    await bot.send_message(tg, "👇 Pastdagi «📱 Raqamimni yuborish» tugmasini bosing.",
                           parse_mode=None, reply_markup=_kontakt_kb())


@router.callback_query(F.data.in_({"hs_stop", "hs_yoq"}))
async def hs_obuna(call: CallbackQuery):
    yoq = call.data == "hs_yoq"
    await call.answer()
    await eslab_qol(call.from_user)
    await db_run("UPDATE hamkor_start_kishi SET obuna=? WHERE tg_id=?", (1 if yoq else 0, call.from_user.id))
    if yoq:
        await bot.send_message(call.from_user.id, "🔔 Xabarlar yoqildi.", parse_mode=None)
        return
    await bot.send_message(
        call.from_user.id, "🔕 Bu xabarlar endi kelmaydi. Savolingiz bo'lsa, shu chatga yozavering.",
        parse_mode=None, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔔 Qayta yoqish", callback_data="hs_yoq")]]))


@router.callback_query(F.data == "hs_firma")
async def hs_firma(call: CallbackQuery):
    await call.answer()
    tg = call.from_user.id
    await eslab_qol(call.from_user)
    d, _dokon = await daraja(tg)
    if d == 5:
        await _raqam_sora(tg)
        return
    await kutish_qoy(tg, "firma")
    await bot.send_message(tg, "🏢 Firma yoki do'kon nomini yozing.", parse_mode=None, reply_markup=_bekor())


@router.callback_query(F.data == "hs_bekor")
async def hs_bekor(call: CallbackQuery):
    await call.answer()
    await eslab_qol(call.from_user)
    await kutish_qoy(call.from_user.id, "")
    await bot.send_message(call.from_user.id, "Mayli, keyinroq yozasiz. Savolingiz bo'lsa, shu chatga yozing.",
                           parse_mode=None)


@router.callback_query(F.data == "hs_shartnoma")
async def hs_shartnoma(call: CallbackQuery):
    await call.answer()
    tg = call.from_user.id
    await eslab_qol(call.from_user)
    k = await kishi(tg)
    if not k["telefon"]:
        await _raqam_sora(tg)
        return
    if time.time() - int(k.get("shartnoma_ts") or 0) > 86400:      # qayta bosish guruhni to'ldirmasin
        from app.hamkor_lead import lead_xabarnoma
        if not await lead_xabarnoma(call.from_user, "📄 <b>Shartnoma olmoqchi</b> — bog'laning"):
            await bot.send_message(tg, "⚠️ So'rov hozir yetmadi — birozdan keyin qayta bosing.", parse_mode=None)
            return
        await db_run("UPDATE hamkor_start_kishi SET shartnoma_ts=? WHERE tg_id=?", (int(time.time()), tg))
    await bot.send_message(tg, "✅ So'rovingiz menejerda. U shartnoma bo'yicha siz bilan bog'lanadi.", parse_mode=None)


# ── Tarqatish ────────────────────────────────────────────────────────────────
async def oluvchilar(raqamli: bool) -> list:
    """Do'koni yo'qlar. Botga ulangan yoki `role='seller'` — asosiy servisdan oladi."""
    from app import stage
    from app.seller_link import ulangan_sotuvchi
    await jadval()
    rows = await db_all(
        "SELECT k.tg_id FROM hamkor_start_kishi k WHERE k.obuna=1 AND k.bloklagan=0 AND " +
        ("k.telefon<>''" if raqamli else "k.telefon=''") +
        " AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id=k.tg_id AND u.role='seller') ORDER BY k.tg_id") or []
    out = []
    for r in rows:
        tg = int(r["tg_id"])
        if stage.IS_DEV and not stage.is_tester(tg):
            continue            # DEV bazasi PROD nusxasi — haqiqiy odamlarga yozilmaydi
        if not await ulangan_sotuvchi(tg):
            out.append(tg)
    return out


async def _yubor(tg, matn, kb) -> bool:
    for urinish in (1, 2):
        try:
            await bot.send_message(tg, matn, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
            return True
        except TelegramRetryAfter as e:
            if urinish == 2:
                return False
            await asyncio.sleep(int(e.retry_after) + 1)
        except TelegramForbiddenError:
            await db_run("UPDATE hamkor_start_kishi SET bloklagan=1 WHERE tg_id=?", (tg,))
            return False
        except Exception as e:
            log.warning("start_obuna: ketmadi (tg=%s): %s", tg, e)
            return False
    return False


async def _tarqat(raqamli, matn) -> int:
    n = 0
    for tg in await oluvchilar(raqamli):
        n += 1 if await _yubor(tg, matn, tugmalar(*(await daraja(tg)), stop=True)) else 0
        await asyncio.sleep(0.05)
    return n


async def _max_id() -> int:
    return int(((await db_get("SELECT COALESCE(MAX(id),0) AS m FROM search_logs")) or {}).get("m") or 0)


async def boshlangich():
    """Birinchi ishga tushish: eski qidiruvlar yuborilmaydi — hisob shu paytdan."""
    await jadval()
    if (await get_setting(K_ID)) in (None, ""):
        await update_setting(K_ID, str(await _max_id()))


async def tekshir(hozir=None) -> tuple:
    """Slot kelgan bo'lsa yuboradi → (raqamlilarga, raqamsizlarga) nechta ketdi."""
    hozir = hozir or datetime.now(TOSHKENT)
    slot = hozir.strftime("%Y-%m-%d ") + str(hozir.hour)
    if hozir.hour not in SOATLAR or (await get_setting(K_SLOT)) == slot:
        return 0, 0
    # Avval belgilaymiz: yarmida qayta ishga tushsa, bir xabar ikki marta ketmasin
    await update_setting(K_SLOT, slot)
    dan, gacha = int((await get_setting(K_ID)) or 0), await _max_id()
    await update_setting(K_ID, str(gacha))
    if str((await get_setting("qidiruv_xabar")) or "1") == "0":
        return 0, 0
    a = b = 0
    sozlar = topilmaganlar(await db_all(_SQL % "id>? AND id<=?", (dan, gacha)))
    if sozlar:
        a = await _tarqat(True, xabar_matni(sozlar))
    if hozir.hour == ESLATMA_SOAT:
        kunlik = await oxirgi(1)
        if kunlik:
            b = await _tarqat(False, eslatma_matni(kunlik))
    log.info("📣 start_obuna %s: raqamli=%d, raqamsiz=%d, topilmagan so'z=%d", slot, a, b, len(sozlar))
    return a, b


async def loop():
    await asyncio.sleep(60)
    while True:
        try:
            await boshlangich()
            await tekshir()
        except Exception as e:
            log.warning("start_obuna loop: %s", e)
        await asyncio.sleep(300)
