# -*- coding: utf-8 -*-
"""Sotuvchi bot handlerlari — import tartibi = ro'yxatga olish tartibi.

start eng birinchi (cmd_start + menyu), keyin qolganlari.
"""
# 🔗 seller_link ENG BIRINCHI: `/start slink_...` ni `cmd_start`
# dan OLDIN ushlashi kerak (aiogram ro'yxat tartibida tekshiradi).
from app import hamkor_lead  # noqa: F401  🤝 potensial sotuvchilar: /start hamkorlik + guruhdan reply (BIRINCHI)
from app import seller_link  # noqa: F401  panelni botga ulash
from app import start_obuna  # noqa: F401  📣 do'koni yo'qlar: raqam, xabarnoma (hs_* tugmalar)
from app import guruh_kuzatuv  # noqa: F401  👥 guruhlarni eslab qolish + ariza guruhi
from . import start       # noqa: F401  cmd_start, onboarding, menyu (Buyurtmalar/Yordam)
from . import seller      # noqa: F401  ehtiyojlar feed, takliflar, do'kon, statistika, mahsulotlar
from . import balance     # noqa: F401  💰 Hisobim + to'ldirish
from . import profile     # noqa: F401  ⚙️ Profil
from . import orders      # noqa: F401  buyurtma bajarish (seller-side)
from . import mvp_buyurtma  # noqa: F401  MVP:H 🆕 MVP buyurtma tugmalari (mvp:*), /buyurtmalar, /tugadi, /bor
from . import ai_agent     # noqa: F401  🤖 AI agent (/add) — groups fallback'dan OLDIN bo'lishi SHART
from . import groups      # noqa: F401  /setgroup, claim + fallback (eng oxirida)
