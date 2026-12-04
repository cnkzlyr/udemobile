#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
📲 Telegram Bot Komut Dinleyicisi

Tek yetkili sohbetten (`TELEGRAM_CHAT_ID`) gelen komutları işler:
  /durum   — Sistem, SMTP ve defter özeti
  /kontrol — Hemen UETS + EYP + TickTick/Notion turu başlatır
  /denetim — TickTick (açık/tamamlandı/yapılmayacak) eksik & mükerrer denetimi yapar
  /takvim  — AJANDA takvimini eşitler
  /log     — Son izleyici kayıtlarını gönderir
  /yardim  — Komut listesini gösterir
"""

import os
import re
import threading
import time
import requests

from config import CONFIG


_OFFSET = None
_BASLADI = False
_DINLEYICI_AKTIF = False
_DURDUR_OLAYI = threading.Event()
_KUYRUK = {"uets": False, "denetim": False, "takvim": False}
_KUYRUK_KILIT = threading.Lock()


def _bot_bilgisi():
    token = (CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        return None, None
    return f"https://api.telegram.org/bot{token}", chat_id


def gonder(metin: str) -> bool:
    base, chat_id = _bot_bilgisi()
    if not base:
        return False
    try:
        r = requests.post(
            f"{base}/sendMessage",
            json={"chat_id": chat_id, "text": metin[:4000]},
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False


def baslangic_hazirla():
    """İlk çalıştırmada önceki eski mesajları atlayıp yalnızca yeni komutları dinler."""
    global _OFFSET, _BASLADI
    if _BASLADI:
        return
    base, _ = _bot_bilgisi()
    if not base:
        return
    try:
        requests.post(
            f"{base}/setMyCommands",
            json={
                "commands": [
                    {"command": "kontrol", "description": "UETS + EYP + TickTick kontrolünü hemen başlat"},
                    {"command": "denetim", "description": "TickTick tüm durumlar (tamamlandı/yapılmayacak) denetimi"},
                    {"command": "durum", "description": "Sistem, SMTP ve defter durumunu göster"},
                    {"command": "takvim", "description": "AJANDA takvimini eşitle"},
                    {"command": "log", "description": "Son 20 izleyici kaydını göster"},
                    {"command": "yardim", "description": "Komut menüsünü göster"},
                ]
            },
            timeout=6,
        )
        r = requests.get(f"{base}/getUpdates", params={"timeout": 0}, timeout=8)
        if r.status_code == 200:
            res = r.json().get("result") or []
            if res:
                _OFFSET = res[-1]["update_id"] + 1
        _BASLADI = True
    except Exception:
        pass


def guncel_offset_al():
    return _OFFSET


def offset_guncelle(yeni_offset):
    global _OFFSET, _BASLADI
    if yeni_offset is not None:
        _OFFSET = max(_OFFSET or 0, yeni_offset)
        _BASLADI = True


def _durum_metni(son_uets: float = 0.0, son_denetim: float = 0.0) -> str:
    satirlar = ["📊 *Avukat Asistanı Durum*"]
    try:
        import defter
        st = defter.istatistik()
        satirlar.append(f"📚 Defter: {st['dosya']} dosya · {st['tebligat']} tebligat · {st['durusma']} duruşma")
    except Exception as e:
        satirlar.append(f"📚 Defter okunamadı: {e}")
    try:
        from mail_sender import smtp_dogrula
        ok, msj = smtp_dogrula()
        satirlar.append(f"📧 SMTP: {'✅' if ok else '❌'} {msj}")
    except Exception as e:
        satirlar.append(f"📧 SMTP denetimi hatası: {e}")
    if son_uets:
        dk = int(max(0, time.time() - son_uets) // 60)
        satirlar.append(f"🛰️ Son UETS turu: {dk} dk önce")
    if son_denetim:
        dk = int(max(0, time.time() - son_denetim) // 60)
        satirlar.append(f"🧹 Son denetim: {dk} dk önce")
    satirlar.append("⏱️ Döngü: 30 dk UETS / 120 dk denetim")
    return "\n".join(satirlar).replace("*", "")


def _log_metni(satir_sayisi: int = 20) -> str:
    log_yolu = os.path.join(os.path.dirname(os.path.abspath(__file__)), "izleyici.log")
    if not os.path.exists(log_yolu):
        return "ℹ️ izleyici.log henüz oluşmadı."
    try:
        with open(log_yolu, "r", encoding="utf-8", errors="ignore") as f:
            sonlar = f.readlines()[-satir_sayisi:]
        icerik = "".join(sonlar).strip()
        return f"📜 Son {len(sonlar)} kayıt:\n\n{icerik}"[-3900:] if icerik else "ℹ️ Kayıt dosyası boş."
    except Exception as e:
        return f"⚠️ Kayıt okunamadı: {e}"


def mesaj_isle(metin: str, son_uets: float = 0.0, son_denetim: float = 0.0) -> dict:
    """
    Yetkili Telegram mesajını yorumlar, gerekiyorsa yanıt gönderir.
    Dönüş: {"uets": bool, "denetim": bool, "takvim": bool}
    """
    eylem = {"uets": False, "denetim": False, "takvim": False}
    txt = (metin or "").strip()
    if not txt:
        return eylem

    low = txt.lower().split()[0]
    if "@" in low:
        low = low.split("@", 1)[0]

    if low in ("/start", "/yardim", "/help", "/commands", "yardım", "yardim"):
        gonder(
            "⚖️ Avukat Asistanı Bot Komutları:\n\n"
            "/kontrol — Hemen UETS + EYP + TickTick kontrolü yap\n"
            "/denetim — Tüm TickTick görevlerini (tamamlandı/yapılmayacak dahil) denetle ve eksikleri tamamla\n"
            "/takvim — AJANDA takvimini eşitle\n"
            "/durum — Defter, SMTP ve son tur durumunu göster\n"
            "/log — Son 20 işlem kaydını getir\n"
            "• İstenirse 6 haneli OTP kodunu doğrudan yazabilirsiniz."
        )
    elif low in ("/durum", "durum"):
        gonder(_durum_metni(son_uets=son_uets, son_denetim=son_denetim))
    elif low in ("/log", "/logs", "log"):
        gonder(_log_metni(20))
    elif low in ("/kontrol", "/tebligat", "/uets", "kontrol"):
        gonder("🚀 UETS + EYP + TickTick kontrolü hemen başlatılıyor...")
        eylem["uets"] = True
    elif low in ("/denetim", "/audit", "denetim"):
        gonder("🧹 TickTick & Notion tam denetimi başlatılıyor...")
        eylem["denetim"] = True
    elif low in ("/takvim", "takvim"):
        gonder("📅 Takvim eşitlemesi başlatılıyor...")
        eylem["takvim"] = True
    else:
        otp_m = re.match(r"^(?:/otp\s+)?(\d{4,8})$", txt)
        if otp_m:
            try:
                from uets_downloader import otp_dosyasi
                with open(otp_dosyasi(), "w", encoding="utf-8") as f:
                    f.write(otp_m.group(1))
                gonder(f"✅ OTP kodu ({otp_m.group(1)}) kaydedildi.")
            except Exception as e:
                gonder(f"⚠️ OTP kaydedilemedi: {e}")

    return eylem


def komutlari_bekle_ve_isle(sure_sn: int = 15, son_uets: float = 0.0, son_denetim: float = 0.0) -> dict:
    """
    `sure_sn` boyunca Telegram'ı uzun sorgulamayla (long-poll) dinler; komut geldiyse hemen işler ve döner.
    """
    global _OFFSET, _BASLADI
    eylem = {"uets": False, "denetim": False, "takvim": False}
    base, chat_id = _bot_bilgisi()
    if not base:
        time.sleep(max(1, sure_sn))
        return eylem

    baslangic_hazirla()
    params = {"timeout": max(1, min(30, int(sure_sn)))}
    if _OFFSET is not None:
        params["offset"] = _OFFSET

    try:
        r = requests.get(f"{base}/getUpdates", params=params, timeout=params["timeout"] + 8)
        if r.status_code != 200:
            time.sleep(min(5, max(1, sure_sn)))
            return eylem
        for upd in r.json().get("result") or []:
            _OFFSET = upd["update_id"] + 1
            _BASLADI = True
            msg = upd.get("message") or {}
            if str((msg.get("chat") or {}).get("id", "")) != chat_id:
                continue
            res = mesaj_isle(msg.get("text") or "", son_uets=son_uets, son_denetim=son_denetim)
            for k in eylem:
                eylem[k] = eylem[k] or res[k]
    except Exception:
        time.sleep(min(5, max(1, sure_sn)))
    return eylem


def dinleyici_aktif_mi() -> bool:
    return _DINLEYICI_AKTIF


def bekleyen_eylemleri_al() -> dict:
    with _KUYRUK_KILIT:
        sonuc = dict(_KUYRUK)
        for k in _KUYRUK:
            _KUYRUK[k] = False
        return sonuc


def arka_plan_dinleyici_baslat(durum_fn=None, uyan_olayi=None):
    """Telegram komutlarını ana döngüyü bloklamadan arka planda anında yanıtlar."""
    global _DINLEYICI_AKTIF
    base, _ = _bot_bilgisi()
    if not base or _DINLEYICI_AKTIF:
        return None
    _DURDUR_OLAYI.clear()
    _DINLEYICI_AKTIF = True

    def _dongu():
        global _DINLEYICI_AKTIF
        try:
            baslangic_hazirla()
            while not _DURDUR_OLAYI.is_set():
                su, sd = (durum_fn() if durum_fn else (0.0, 0.0))
                res = komutlari_bekle_ve_isle(sure_sn=15, son_uets=su, son_denetim=sd)
                if any(res.values()):
                    with _KUYRUK_KILIT:
                        for k, v in res.items():
                            if v:
                                _KUYRUK[k] = True
                    if uyan_olayi is not None:
                        uyan_olayi.set()
        finally:
            _DINLEYICI_AKTIF = False

    t = threading.Thread(target=_dongu, name="telegram-komut-dinleyici", daemon=True)
    t.start()
    return t


def arka_plan_dinleyici_durdur():
    _DURDUR_OLAYI.set()
