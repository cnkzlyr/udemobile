#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
📋 Telegram için TickTick süre özeti ve hızlı görev.

- gunluk_ozet(): süresi geçmiş / bugün / 3 gün içinde biten açık görevler (tüm listeler).
- hizli_gorev(metin): "📞 Müvekkil & Genel Takip" (yoksa Inbox) listesine görev ekler.
  Metinde "GG.AA(.YYYY)" varsa son tarih olarak kullanılır.
- sabah_ozeti_gerekli_mi(): günde bir kez, SABAH_OZET_SAATI (varsayılan 08:30) sonrası True.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re

import requests

from config import CONFIG

_TZ = dt.timezone(dt.timedelta(hours=3))
_GENEL_LISTE_ADI = "Müvekkil & Genel Takip"
_SABAH_DOSYA = os.path.expanduser("~/.avukat_sabah_ozeti")


def _base():
    return CONFIG.get("TICKTICK_API_BASE") or "https://api.ticktick.com/open/v1"


def _h():
    return {"Authorization": f"Bearer {CONFIG.get('TICKTICK_TOKEN', '')}", "Content-Type": "application/json"}


def _tarih(s):
    if not s:
        return None
    try:
        return dt.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc).astimezone(_TZ)
    except ValueError:
        return None


def projeler() -> list[dict]:
    r = requests.get(f"{_base()}/project", headers=_h(), timeout=15)
    r.raise_for_status()
    return r.json()


def acik_gorevler() -> list[dict]:
    gorevler = []
    kimlikler = [(p["id"], p["name"]) for p in projeler() if not p.get("closed")] + [("inbox", "Inbox")]
    for pid, ad in kimlikler:
        try:
            r = requests.get(f"{_base()}/project/{pid}/data", headers=_h(), timeout=15)
            if r.status_code != 200:
                continue
            for t in r.json().get("tasks", []):
                if t.get("status", 0) == 0:
                    t["_liste"] = ad
                    gorevler.append(t)
        except requests.RequestException:
            continue
    return gorevler


def gunluk_ozet(simdi: dt.datetime | None = None, gun: int = 3) -> str:
    simdi = simdi or dt.datetime.now(_TZ)
    bugun = simdi.date()
    gecmis, bugunku, yakin = [], [], []
    for t in acik_gorevler():
        due = _tarih(t.get("dueDate"))
        if not due:
            continue
        satir = f"• {due:%d.%m %H:%M} — {t.get('title', '')[:90]}"
        if due.date() < bugun:
            gecmis.append((due, satir))
        elif due.date() == bugun:
            bugunku.append((due, satir))
        elif due.date() <= bugun + dt.timedelta(days=gun):
            yakin.append((due, satir))
    parca = [f"☀️ Süre özeti — {bugun:%d.%m.%Y}"]
    for baslik, liste in (("🚨 Süresi geçmiş", gecmis), ("🔴 Bugün", bugunku), (f"🟠 {gun} gün içinde", yakin)):
        if liste:
            parca.append(f"\n{baslik} ({len(liste)}):")
            parca += [s for _, s in sorted(liste)][:15]
    if len(parca) == 1:
        parca.append("\n✅ Yakın süreli açık iş yok.")
    return "\n".join(parca)


def hizli_gorev(metin: str) -> str:
    metin = (metin or "").strip()
    if not metin:
        return "📝 Kullanım: /gorev Müvekkili ara 12.12  (tarih isteğe bağlı)"
    pid = next((p["id"] for p in projeler() if _GENEL_LISTE_ADI in p.get("name", "")), None)
    govde = {"title": metin, "timeZone": "Europe/Istanbul"}
    m = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\b", metin)
    if m:
        yil = int(m.group(3) or dt.date.today().year)
        try:
            g = dt.date(yil, int(m.group(2)), int(m.group(1)))
            govde.update(dueDate=f"{g:%Y-%m-%d}T17:00:00+0300", isAllDay=False)
        except ValueError:
            pass
    if pid:
        govde["projectId"] = pid
    r = requests.post(f"{_base()}/task", headers=_h(), data=json.dumps(govde), timeout=15)
    if r.status_code != 200:
        return f"⚠️ Görev eklenemedi ({r.status_code})."
    yer = _GENEL_LISTE_ADI if pid else "Inbox"
    return f"✅ Görev eklendi → {yer}" + (f" (son gün {govde['dueDate'][:10]})" if "dueDate" in govde else "")


def sabah_ozeti_gerekli_mi(simdi: dt.datetime | None = None) -> bool:
    simdi = simdi or dt.datetime.now(_TZ)
    saat = os.environ.get("SABAH_OZET_SAATI", "08:30")
    try:
        hh, mm = (int(x) for x in saat.split(":"))
    except ValueError:
        hh, mm = 8, 30
    if os.environ.get("SABAH_OZETI", "1") == "0" or (simdi.hour, simdi.minute) < (hh, mm):
        return False
    try:
        with open(_SABAH_DOSYA, encoding="utf-8") as f:
            if f.read().strip() == simdi.date().isoformat():
                return False
    except OSError:
        pass
    return True


def sabah_ozeti_isaretle(simdi: dt.datetime | None = None) -> None:
    simdi = simdi or dt.datetime.now(_TZ)
    try:
        with open(_SABAH_DOSYA, "w", encoding="utf-8") as f:
            f.write(simdi.date().isoformat())
    except OSError:
        pass
