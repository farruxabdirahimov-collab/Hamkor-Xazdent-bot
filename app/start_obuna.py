# -*- coding: utf-8 -*-
"""📣 Do'koni yo'q odamlar: /start bosdi → raqam → «vrachlar nima izladi» xabarnomasi.

Asosiy servisdagi yig'ma xabar (xazdent-bot `app/qidiruv.py`) FAQAT do'kon egalariga
(`users.role='seller'`) boradi. Bu modul do'koni yo'qlarga:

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
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.database import db_all, db_get, db_run, get_setting, update_setting
from app.runtime import bot, router

log = logging.getLogger(__name__)

LANDING = "https://hamkor.xazdent.uz/hamkorlik#ariza"   # «Do'kon ochish» arizasi — sahifaning oxirgi bo'limi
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
        bloklagan INTEGER DEFAULT 0, created_at BIGINT DEFAULT 0, updated_at BIGINT DEFAULT 0)""")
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


# ── Tugmalar va matnlar ──────────────────────────────────────────────────────
def dokon_tugma():
    return InlineKeyboardButton(text="🏪 Do'kon ochish", url=LANDING)


def _kb(raqamsiz=False):
    q = [[dokon_tugma()]]
    if raqamsiz:
        q.append([InlineKeyboardButton(text="📱 Raqamimni yuborish", callback_data="hs_raqam")])
    q.append([InlineKeyboardButton(text="🔕 Kerak emas", callback_data="hs_stop")])
    return InlineKeyboardMarkup(inline_keyboard=q)


def taklif_matni(sozlar, raqam_bor=False) -> str:
    """Do'koni yo'q odamga /start javobi. Raqam HAQIQIY qidiruvlardan — bo'lmasa aytilmaydi."""
    t = ["🤝 <b>XazDent Hamkor</b>", "", "Vrachlar har kuni XazDent'dan stomatologik mahsulot izlaydi."]
    if sozlar:
        t += ["Oxirgi 7 kunda <b>%d xil mahsulotni topa olishmadi</b>. Masalan: %s." % (
            len(sozlar), ", ".join("«%s»" % html.escape(s[:40]) for s, _n in sozlar[:3]))]
    t.append("")
    if raqam_bor:
        t.append("✅ Raqamingiz bizda bor.")
    else:
        t.append("📱 <b>Raqamingizni yuboring</b> — vrachlar nima izlayotganini har 3 soatda shu yerga "
                 "yozib turamiz. Bepul.")
    t += ["", "💬 <b>Savolingiz bormi?</b> Shu chatga yozing — menejerimiz shu yerda javob beradi."]
    return "\n".join(t)


def xabar_matni(sozlar) -> str:
    return ("🔎 <b>Vrachlar XazDent'da izladi, lekin topa olmadi:</b>\n\n" + royxat(sozlar) +
            "\n\nSizda bormi? Do'kon oching — keyingi safar vrach sizni topadi.\n"
            "💬 Savolingiz bo'lsa, shu chatga yozing.")


def eslatma_matni(sozlar) -> str:
    return ("🔎 Oxirgi 24 soatda vrachlar <b>%d ta mahsulotni topa olmadi</b>:\n\n" % len(sozlar) +
            royxat(sozlar, 3) + "\n\nSizda bormi? Do'kon oching.\n"
            "📱 Raqamingizni yuborsangiz, to'liq ro'yxatni har 3 soatda yozib turamiz.")


# ── Tugmalar ─────────────────────────────────────────────────────────────────
@router.callback_query(F.data == "hs_raqam")
async def hs_raqam(call: CallbackQuery):
    from app.seller_link import _kontakt_kb
    await call.answer()
    await eslab_qol(call.from_user)
    await bot.send_message(call.from_user.id, "👇 Pastdagi «📱 Raqamimni yuborish» tugmasini bosing.",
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
        n += 1 if await _yubor(tg, matn, _kb(raqamsiz=not raqamli)) else 0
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
