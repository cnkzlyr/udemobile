#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
⏳ Yasal süre motoru (e-tebligat + HMK/CMK/İİK).

- e-Tebligat: muhatabın adresine ulaştığı günü izleyen 5. günün sonunda tebliğ edilmiş sayılır (7201 s.K. m.7/a).
- Süre tebliği izleyen günden işlemeye başlar (HMK 92); gün/hafta/ay olarak eklenir.
- Son gün hafta sonu veya resmî tatile denk gelirse ilk iş günü (HMK 93). Arife yarım gün: uyarı verilir.
- Adli tatil (20 Temmuz - 31 Ağustos): hukuk sürelerinde son gün tatile denk gelirse tatilin bittiği günden
  itibaren 1 hafta uzar (HMK 104). Ceza / icra / acele işlerde uzatma uygulanmaz (yalnız uyarı).
- İç son gün: yasal son günden N iş günü önce (varsayılan 2) - TickTick dueDate için.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re

# Sabit resmî tatiller (ay, gün)
_SABIT = {(1, 1), (4, 23), (5, 1), (5, 19), (7, 15), (8, 30), (10, 29)}
_SABIT_ARIFE = {(10, 28)}
# Dinî bayramlar (Diyanet takvimi). Yeni yıllar eklenmeli; eksik yıl için uyarı verilir.
_DINI = {
    2025: {"arife": ["2025-03-29", "2025-06-05"],
           "tatil": ["2025-03-30", "2025-03-31", "2025-04-01", "2025-06-06", "2025-06-07", "2025-06-08", "2025-06-09"]},
    2026: {"arife": ["2026-03-19", "2026-05-26"],
           "tatil": ["2026-03-20", "2026-03-21", "2026-03-22", "2026-05-27", "2026-05-28", "2026-05-29", "2026-05-30"]},
    2027: {"arife": ["2027-03-08", "2027-05-15"],
           "tatil": ["2027-03-09", "2027-03-10", "2027-03-11", "2027-05-16", "2027-05-17", "2027-05-18", "2027-05-19"]},
}

TURLER = ("hukuk", "ceza", "icra", "idare")


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def tatil_mi(g: dt.date) -> bool:
    if g.weekday() >= 5 or (g.month, g.day) in _SABIT:
        return True
    return g.isoformat() in _DINI.get(g.year, {}).get("tatil", [])


def arife_mi(g: dt.date) -> bool:
    return (g.month, g.day) in _SABIT_ARIFE or g.isoformat() in _DINI.get(g.year, {}).get("arife", [])


def is_gunune_kaydir(g: dt.date) -> dt.date:
    while tatil_mi(g):
        g += dt.timedelta(days=1)
    return g


def _ay_ekle(g: dt.date, ay: int) -> dt.date:
    y, m = divmod(g.month - 1 + ay, 12)
    y += g.year
    m += 1
    return dt.date(y, m, min(g.day, calendar.monthrange(y, m)[1]))


def sure_coz(metin: str) -> tuple[int, str]:
    """'7', '7 gün', '2 hafta', '1 ay', '30g' -> (miktar, birim)."""
    m = re.match(r"^\s*(\d+)\s*(g|gün|gun|h|hafta|a|ay)?\s*$", (metin or "").lower())
    if not m:
        raise ValueError(f"Süre anlaşılamadı: {metin!r} (örn. 7 gün, 2 hafta, 1 ay)")
    birim = {"h": "hafta", "hafta": "hafta", "a": "ay", "ay": "ay"}.get(m.group(2) or "g", "gün")
    return int(m.group(1)), birim


def hesapla(baslangic: dt.date, miktar: int, birim: str = "gün", tur: str = "hukuk",
            e_tebligat: bool = True, ic_pay_is_gunu: int = 2) -> dict:
    """baslangic: e_tebligat ise UETS'e ulaşma günü, değilse tebliğ günü."""
    uyarilar = []
    teblig = baslangic + dt.timedelta(days=5) if e_tebligat else baslangic
    if birim == "ay":
        ham = _ay_ekle(teblig, miktar)
    else:
        ham = teblig + dt.timedelta(days=miktar * (7 if birim == "hafta" else 1))
    son = is_gunune_kaydir(ham)

    adli_bas, adli_bit = dt.date(son.year, 7, 20), dt.date(son.year, 8, 31)
    if adli_bas <= son <= adli_bit:
        if tur == "hukuk":
            son = is_gunune_kaydir(adli_bit + dt.timedelta(days=7))
            uyarilar.append("Adli tatile denk geldi: HMK 104 ile 1 hafta uzatıldı (acele işlerde uzamaz!).")
        else:
            uyarilar.append("Son gün adli tatilde; bu iş türünde süre uzamaz.")
    if arife_mi(son):
        uyarilar.append("Son gün arife (yarım gün): öğleden önce sunun.")
    if son.year not in _DINI:
        uyarilar.append(f"{son.year} dinî bayram tarihleri tabloda yok; bayramları elle kontrol edin.")

    ic = son
    sayac = 0
    while sayac < ic_pay_is_gunu:
        ic -= dt.timedelta(days=1)
        if not tatil_mi(ic):
            sayac += 1
    return {"ulasma": baslangic if e_tebligat else None, "teblig": teblig, "ham_son": ham,
            "son_gun": son, "ic_son_gun": max(ic, teblig), "uyarilar": uyarilar}


def tarih_coz(s: str) -> dt.date:
    s = s.strip()
    for f in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            pass
    raise ValueError(f"Tarih anlaşılamadı: {s!r} (GG.AA.YYYY)")


def ozet_metni(s: dict, miktar: int, birim: str, tur: str) -> str:
    f = lambda g: g.strftime("%d.%m.%Y %a").replace("Mon", "Pzt").replace("Tue", "Sal").replace("Wed", "Çar") \
        .replace("Thu", "Per").replace("Fri", "Cum").replace("Sat", "Cmt").replace("Sun", "Paz")
    satir = []
    if s["ulasma"]:
        satir.append(f"📨 UETS'e ulaşma: {f(s['ulasma'])}")
    satir += [f"📌 Tebliğ: {f(s['teblig'])}",
              f"⏳ Süre: {miktar} {birim} ({tur})",
              f"🔴 Yasal son gün: {f(s['son_gun'])}",
              f"🟠 İç son gün (öneri): {f(s['ic_son_gun'])}"]
    satir += [f"⚠️ {u}" for u in s["uyarilar"]]
    return "\n".join(satir)


def komut_coz(arg: str) -> str:
    """Telegram /sure argümanı: 'GG.AA.YYYY [süre] [tür] [elden]'. Varsayılan: 2 hafta, hukuk, e-tebligat."""
    parca = (arg or "").split()
    if not parca:
        return ("⏳ Kullanım: /sure GG.AA.YYYY [süre] [tür] [elden]\n"
                "Örn: /sure 03.12.2026 2 hafta hukuk\n"
                "     /sure 03.12.2026 7 gün ceza\n"
                "     /sure 01.12.2026 7 icra elden  (elden = e-tebligat değil, tarih tebliğ günüdür)\n"
                f"Türler: {', '.join(TURLER)}")
    bas = tarih_coz(parca[0])
    kalan = parca[1:]
    e_teb = True
    if kalan and kalan[-1].lower() in ("elden", "fiziki", "posta"):
        e_teb = False
        kalan = kalan[:-1]
    tur = "hukuk"
    if kalan and kalan[-1].lower() in TURLER:
        tur = kalan[-1].lower()
        kalan = kalan[:-1]
    miktar, birim = sure_coz(" ".join(kalan)) if kalan else (2, "hafta")
    return ozet_metni(hesapla(bas, miktar, birim, tur, e_teb), miktar, birim, tur)


if __name__ == "__main__":
    import sys
    print(komut_coz(" ".join(sys.argv[1:])))
