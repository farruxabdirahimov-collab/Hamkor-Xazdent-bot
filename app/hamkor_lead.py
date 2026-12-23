# -*- coding: utf-8 -*-
"""🤝 Potensial sotuvchilar (lead) — hamkor.xazdent.uz dan Telegram orqali kelganlar.

Landingda telefon raqam YO'Q (ega talabi, 2026-10-09): «Telegram'da savol berish»
havolasi shu botni `/start hamkorlik` bilan ochadi.

2026-12-22 dan murojaat uchun shu havola SHART EMAS: panelga ulanmagan HAR KIM shu chatga
yozsa — murojaat bo'lib tushadi (AVVAL raqam so'raladi, xabar saqlanib turadi), MANBASI bilan
(app/start_obuna.py: sayt / bot / `src_<reklama>`). /start'ning o'zi ro'yxatga yozilmaydi.

  • Odam yozgan har bir xabar (matn, rasm, fayl, raqam) «XazDent shartnoma»
    guruhiga (`settings.hamkor_ariza_chat_id`) nusxalanadi; guruh bog'lanmagan
    bo'lsa — ADMIN_IDS ga shaxsiy xabar.
  • Guruhda xodim o'sha xabarga REPLY qilsa — javob bot orqali o'sha odamga boradi
    (bog'lanish `hamkor_lead_xabar` jadvalida: guruh xabari → odamning tg id'si).
  • Odam `hamkor_arizalar` ga manba='telegram' bilan yoziladi — admin panel
    «Potensial sotuvchilar» ro'yxatida sayt arizalari bilan birga ko'rinadi.

Panelga ULANGAN sotuvchilarga tegmaydi: ular odatdagi menyuni ko'radi.
"""
import asyncio
import html
import logging
import time
from types import SimpleNamespace

from aiogram import F
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReactionTypeEmoji, ReplyKeyboardRemove

from app.config import ADMIN_IDS
from app.database import db_all, db_get, db_insert, db_run, get_setting
from app.runtime import bot, router

log = logging.getLogger(__name__)
ARIZA = "hamkor_ariza_chat_id"
DEEP = "hamkorlik"
_JADVAL = {"ok": False}
_TASDIQ = {}            # tg_id → oxirgi «yuborildi» javobi vaqti (har xabarga emas)
TASDIQ_ORALIQ = 600
_ALBOM = {}             # tg_id → oxirgi albom (raqamsiz savolga bitta javob)
_QULF = asyncio.Lock()     # albom (bir nechta rasm) birdan kelsa — bitta odamga bitta qator


async def _jadval():
    if _JADVAL["ok"]:
        return
    # Jadvalni asosiy servis (app/hamkorlik.py) ham yaratadi — qaysi biri oldin
    # ishga tushsa, bir xil sxema bo'lsin.
    await db_run("""CREATE TABLE IF NOT EXISTS hamkor_arizalar (
        id SERIAL PRIMARY KEY, korxona TEXT NOT NULL, shakl TEXT DEFAULT '', inn TEXT DEFAULT '',
        telefon TEXT NOT NULL, telefon2 TEXT DEFAULT '', ism TEXT DEFAULT '', hudud TEXT DEFAULT '',
        izoh TEXT DEFAULT '', ip TEXT DEFAULT '', holat TEXT DEFAULT 'yangi',
        yuborildi INTEGER DEFAULT 0, created_at BIGINT DEFAULT 0)""")
    for ust in ("manba TEXT DEFAULT 'sayt'", "tg_id BIGINT DEFAULT 0", "tg_user TEXT DEFAULT ''",
                "admin_izoh TEXT DEFAULT ''", "updated_at BIGINT DEFAULT 0", "xabar_soni INTEGER DEFAULT 0"):
        await db_run("ALTER TABLE hamkor_arizalar ADD COLUMN IF NOT EXISTS " + ust)
    await db_run("""CREATE TABLE IF NOT EXISTS hamkor_lead_xabar (
        chat_id BIGINT NOT NULL, msg_id BIGINT NOT NULL, tg_id BIGINT NOT NULL,
        created_at BIGINT DEFAULT 0, PRIMARY KEY (chat_id, msg_id))""")
    _JADVAL["ok"] = True


def _e(s):
    return html.escape(str(s or ""))


async def _maqsadlar():
    gid = str((await get_setting(ARIZA)) or "").strip()
    try:
        return [int(gid)] if gid else [int(a) for a in ADMIN_IDS]
    except ValueError:
        return [int(a) for a in ADMIN_IDS]


async def _ulangan(tgid):
    from app.seller_link import ulangan_sotuvchi
    return await ulangan_sotuvchi(tgid)


async def _lead(tgid):
    await _jadval()
    return await db_get("SELECT * FROM hamkor_arizalar WHERE manba='telegram' AND tg_id=? "
                        "ORDER BY id DESC LIMIT 1", (int(tgid),))


async def _lead_ol(u):
    """→ (qator, yangimi). Bitta odamga bitta qator."""
    async with _QULF:
        return await _lead_ol_ich(u)


async def _lead_ol_ich(u):
    r = await _lead(u.id)
    now = int(time.time())
    if r:
        await db_run("UPDATE hamkor_arizalar SET updated_at=?, tg_user=? WHERE id=?",
                     (now, u.username or "", int(r["id"])))
        return r, False
    aid = await db_insert(
        "INSERT INTO hamkor_arizalar(korxona,telefon,ism,manba,tg_id,tg_user,created_at,updated_at,yuborildi) "
        "VALUES(?,?,?,?,?,?,?,?,1)",
        ("", "", (u.full_name or "")[:120], "telegram", int(u.id), u.username or "", now, now))
    return await db_get("SELECT * FROM hamkor_arizalar WHERE id=?", (int(aid),)), True


def _kim(r, manba=""):
    ism = (r["ism"] if r else "") or "—"
    s = "👤 <b>%s</b>" % _e(ism)
    un = r["tg_user"] if r else ""
    if un:
        s += " · @%s" % _e(un)
    s += " · <code>#L%d</code>" % int(r["id"])
    if r and (r["korxona"] or r["inn"]):
        s += "\n🏢 %s · INN <code>%s</code>" % (_e(r["korxona"] or "—"), _e(r["inn"] or "—"))
    if r and r["telefon"]:
        s += "\n📞 %s" % _e(r["telefon"])
    if manba:
        s += "\n📍 Manba: %s" % _e(manba)
    return s


async def _guruhga(r, sarlavha, matn="", nusxa_msg=None):
    """Guruhga (yoki adminlarga) yuboradi va har bir xabarni odamga bog'laydi."""
    tgid = int(r["tg_id"])
    from app.start_obuna import kishi
    k = await kishi(tgid) or {}
    qism = [sarlavha, _kim(r, k.get("manba") or "")]
    if matn:
        qism += ["", _e(matn)[:3500]]
    qism += ["", "<i>↩️ Javob berish uchun shu xabarga reply qiling — bot uni yetkazadi.</i>"]
    ok = False
    for cid in await _maqsadlar():
        try:
            m = await bot.send_message(cid, "\n".join(qism), parse_mode="HTML",
                                       disable_web_page_preview=True)
            ids = [m.message_id]
            if nusxa_msg is not None:
                c = await bot.copy_message(cid, nusxa_msg.chat.id, nusxa_msg.message_id,
                                           reply_to_message_id=m.message_id)
                ids.append(c.message_id)
            for mid in ids:
                await db_run("INSERT INTO hamkor_lead_xabar(chat_id,msg_id,tg_id,created_at) VALUES(?,?,?,?) "
                             "ON CONFLICT (chat_id,msg_id) DO NOTHING", (int(cid), int(mid), tgid, int(time.time())))
            ok = True
        except Exception as e:
            log.warning("lead: guruhga yuborilmadi (%s): %s", cid, e)
    return ok


async def _salom(chat_msg, u):
    r, yangi = await _lead_ol(u)
    from app.handlers.start import ulanmagan_javob
    await ulanmagan_javob(chat_msg, u)
    if yangi:
        await _guruhga(r, "🆕 <b>Yangi potensial sotuvchi</b>")
    log.info("lead: tg=%s ochdi (yangi=%s)", u.id, yangi)


# ── /start hamkorlik — landingdagi «Telegram'da savol berish» ───────────────
@router.message(CommandStart(deep_link=True), F.chat.type == "private")
async def lead_start(msg: Message, command: CommandObject, state: FSMContext):
    if (command.args or "").strip().lower() != DEEP:
        raise SkipHandler
    if await _ulangan(msg.from_user.id):
        raise SkipHandler          # ulangan sotuvchi — odatdagi /start
    await state.clear()
    from app.start_obuna import eslab_qol
    await eslab_qol(msg.from_user, DEEP)
    await _salom(msg, msg.from_user)


# ── Eski xabarlardagi «🤝 Sotuvchi bo'lmoqchiman» tugmasi (endi chizilmaydi) ──
@router.callback_query(F.data == "lead_boshla")
async def lead_boshla(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()
    from app.start_obuna import eslab_qol
    await eslab_qol(call.from_user)
    await _salom(call.message, call.from_user)


# ── Guruhda (yoki admin DM'da) lead xabariga REPLY → odamga yetkazish ───────
@router.message(F.reply_to_message)
async def lead_javob(msg: Message):
    rp = msg.reply_to_message
    if not rp or not rp.from_user or rp.from_user.id != bot.id:
        raise SkipHandler
    await _jadval()
    bog = await db_get("SELECT tg_id FROM hamkor_lead_xabar WHERE chat_id=? AND msg_id=?",
                       (int(msg.chat.id), int(rp.message_id)))
    if not bog:
        raise SkipHandler
    if msg.chat.type == "private" and msg.from_user.id not in ADMIN_IDS:
        raise SkipHandler
    tgid = int(bog["tg_id"])
    try:
        if msg.text:
            await bot.send_message(tgid, "💬 <b>XazDent menejeri:</b>\n\n" + _e(msg.text), parse_mode="HTML")
        else:
            await bot.copy_message(tgid, msg.chat.id, msg.message_id)
    except Exception as e:
        log.warning("lead javobi yetmadi (tg=%s): %s", tgid, e)
        await msg.reply("⚠️ Yetkazilmadi: odam botni to'xtatgan bo'lishi mumkin.", parse_mode=None)
        return
    # Javob qaysi lead'ga ketganini guruhda ham bog'laymiz (zanjir davom etsin)
    await db_run("INSERT INTO hamkor_lead_xabar(chat_id,msg_id,tg_id,created_at) VALUES(?,?,?,?) "
                 "ON CONFLICT (chat_id,msg_id) DO NOTHING", (int(msg.chat.id), int(msg.message_id), tgid, int(time.time())))
    await db_run("UPDATE hamkor_arizalar SET holat='boglanildi', updated_at=? "
                 "WHERE manba='telegram' AND tg_id=? AND holat='yangi'", (int(time.time()), tgid))
    try:
        await bot.set_message_reaction(msg.chat.id, msg.message_id, [ReactionTypeEmoji(emoji="👍")])
    except Exception:
        await msg.reply("✅ Yetkazildi", parse_mode=None)
    log.info("lead: javob yetkazildi tg=%s (chat %s)", tgid, msg.chat.id)


# ── seller_link.raqam_bilan_ulash / start.menyu_yoki_ulash chaqiradi ────────
async def lead_raqam(msg, raqam):
    """Ulanmagan odam o'z raqamini yubordi va u hech bir sotuvchiga tegishli emas.
    Raqamini yozadi, xabarnomani yoqadi va guruhga yuboradi. → True."""
    from app import start_obuna as so
    await so.eslab_qol(msg.from_user)
    r, _yangi = await _lead_ol(msg.from_user)
    tel = "+" + str(raqam).lstrip("+")
    await db_run("UPDATE hamkor_arizalar SET telefon=?, updated_at=? WHERE id=?",
                 (tel, int(time.time()), int(r["id"])))
    r = await db_get("SELECT * FROM hamkor_arizalar WHERE id=?", (int(r["id"]),))
    await so.raqam_yoz(msg.from_user.id, tel)
    await _guruhga(r, "📞 <b>Potensial sotuvchi raqamini yubordi</b> — qo'ng'iroq qiling")
    # Raqam kutib turgan savollar menejerga o'zi ketadi — odam qayta yozmaydi
    ketdi = 0
    for q in await so.savollar(msg.from_user.id):
        if await _savol_yubor(r, q["matn"], None if q["matn"] else SimpleNamespace(
                chat=SimpleNamespace(id=msg.from_user.id), message_id=int(q["msg_id"]))):
            await so.savol_ochir(q["id"])
            ketdi += 1
    d, dokon = await so.daraja(msg.from_user.id)
    await msg.answer("✅ Rahmat! <b>%s</b> yozib qo'yildi.%s" % (
        _e(tel), "\n💬 Savolingiz menejerga yuborildi, javob shu chatga keladi." if ketdi else ""),
        parse_mode="HTML", reply_markup=ReplyKeyboardRemove())
    sozlar = await so.oxirgi(7)
    if sozlar:                        # va'da qilingan ro'yxat navbatdagi soatni kutmaydi
        await msg.answer("🔎 <b>Oxirgi 7 kunda vrachlar topa olmadi:</b>\n\n" + so.royxat(sozlar), parse_mode="HTML")
    await msg.answer(so.holat_matni(d, dokon=dokon), parse_mode="HTML", reply_markup=so.tugmalar(d, dokon))
    return True


async def lead_xabarnoma(u, sarlavha):
    """Darajadagi harakat (INN yubordi, shartnoma so'radi) — guruhga, odam ma'lumoti bilan."""
    r, _yangi = await _lead_ol(u)
    r = await db_get("SELECT * FROM hamkor_arizalar WHERE id=?", (int(r["id"]),))
    return await _guruhga(r, sarlavha)


async def _savol_yubor(r, matn, nusxa):
    await db_run("UPDATE hamkor_arizalar SET xabar_soni=COALESCE(xabar_soni,0)+1, updated_at=?, "
                 "izoh=LEFT(CASE WHEN COALESCE(izoh,'')='' THEN ? ELSE izoh || E'\\n' || ? END, 2000) WHERE id=?",
                 (int(time.time()), matn or "[media]", matn or "[media]", int(r["id"])))
    return await _guruhga(r, "💬 <b>Potensial sotuvchidan murojaat</b>", matn, nusxa)


async def lead_xabar(msg):
    """Ulanmagan odamning oddiy xabari — murojaat, guruhga ketadi. → True agar ishlangan."""
    if msg.chat.type != "private" or (msg.text or "").startswith("/"):
        return False
    if msg.from_user.id in ADMIN_IDS and not await _lead(msg.from_user.id):
        return False               # admin botga shunchaki yozsa — murojaat emas
    from app import start_obuna as so
    await so.eslab_qol(msg.from_user)
    if not (await so.kishi(msg.from_user.id))["telefon"]:
        saqlandi = await so.savol_saqla(msg)
        albom = msg.media_group_id
        if albom and _ALBOM.get(msg.from_user.id) == albom:
            return True               # albomning har rasmiga alohida javob berilmaydi
        _ALBOM[msg.from_user.id] = albom
        from app.seller_link import _kontakt_kb
        await msg.answer(("✋ Xabaringiz saqlandi. " if saqlandi else "") +
                         "Menejer javob berishi uchun raqamingizni ulashing 👇" +
                         ("\n\nRaqam kelishi bilan xabaringiz menejerga o'zi ketadi, qayta yozish shart emas."
                          if saqlandi else ""), parse_mode=None, reply_markup=_kontakt_kb())
        return True
    r, _yangi = await _lead_ol(msg.from_user)
    if await so.firma_javob(msg, r):
        return True
    ok = await _savol_yubor(r, (msg.text or "").strip(), None if msg.text else msg)
    now = time.time()
    if not ok:
        await msg.answer("⚠️ Xabar hozir yetmadi — birozdan keyin qayta yozing.", parse_mode=None)
    elif now - _TASDIQ.get(msg.from_user.id, 0) > TASDIQ_ORALIQ:
        _TASDIQ[msg.from_user.id] = now
        await msg.answer("✅ Menejerga yuborildi. Javob shu chatga keladi.", parse_mode=None)
    return True
