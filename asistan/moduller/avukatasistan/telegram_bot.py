#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
📲 Telegram Bot Komut Dinleyicisi

Tek yetkili sohbetten (`TELEGRAM_CHAT_ID`) gelen komutları işler:
  /bugun   — Süresi geçmiş / bugün / 3 gün içinde biten işler (her sabah 08:30 kendiliğinden)
  /sure    — e-tebligat süre hesabı (HMK 92-93-104, resmî tatil + adli tatil)
  /gorev   — Hızlı TickTick görevi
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
_UYAP_KILIT = threading.Lock()
_OFFSET_DOSYASI = os.path.expanduser("~/.avukat_tg_offset")
_MEVCUT_ASAMA = "Beklemede"


def asama_ayarla(metin: str) -> None:
    global _MEVCUT_ASAMA
    _MEVCUT_ASAMA = str(metin or "Beklemede")


def asama_al() -> str:
    return _MEVCUT_ASAMA


def _offset_kullanilabilir_mi():
    tok = (CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    return len(tok) > 15 and tok != "tok"


def _offset_oku():
    if not _offset_kullanilabilir_mi():
        return None
    try:
        if os.path.exists(_OFFSET_DOSYASI):
            val = open(_OFFSET_DOSYASI, "r", encoding="utf-8").read().strip()
            if val.isdigit():
                return int(val)
    except Exception:
        pass
    return None


def _offset_kaydet(val):
    if val is None or not _offset_kullanilabilir_mi():
        return
    try:
        with open(_OFFSET_DOSYASI, "w", encoding="utf-8") as f:
            f.write(str(int(val)))
    except Exception:
        pass


_DURAKLAT_DOSYASI = os.path.expanduser("~/.avukat_izleyici_duraklatildi")


def izleyici_duraklatildi_mi() -> bool:
    return os.path.exists(_DURAKLAT_DOSYASI)


def izleyici_duraklat() -> None:
    try:
        with open(_DURAKLAT_DOSYASI, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except OSError:
        pass


def izleyici_devam_et() -> None:
    try:
        if os.path.exists(_DURAKLAT_DOSYASI):
            os.unlink(_DURAKLAT_DOSYASI)
    except OSError:
        pass


def _kontrol_butonlari():
    if izleyici_duraklatildi_mi():
        return [
            {"text": "▶️ İzleyiciyi Başlat", "callback_data": "izle:baslat"},
            {"text": "🛑 Botu Kapat", "callback_data": "izle:kapat"},
        ]
    return [
        {"text": "⏹️ İzleyiciyi Durdur", "callback_data": "izle:durdur"},
        {"text": "🛑 Botu Kapat", "callback_data": "izle:kapat"},
    ]


def _bot_bilgisi():
    token = (CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        return None, None
    return f"https://api.telegram.org/bot{token}", chat_id


def gonder(metin: str, butonlar=None) -> bool:
    base, chat_id = _bot_bilgisi()
    if not base:
        return False
    payload = {"chat_id": chat_id, "text": metin[:4000]}
    if butonlar:
        payload["reply_markup"] = {"inline_keyboard": butonlar}
    try:
        r = requests.post(
            f"{base}/sendMessage",
            json=payload,
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False


def _buton_yanitla(callback_query_id: str, metin: str = "") -> None:
    base, _ = _bot_bilgisi()
    if not base or not callback_query_id:
        return
    try:
        requests.post(
            f"{base}/answerCallbackQuery",
            json={"callback_query_id": callback_query_id, "text": metin[:180]},
            timeout=6,
        )
    except Exception:
        pass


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
                    {"command": "bugun", "description": "Süresi geçmiş / bugün / 3 gün içinde biten işler"},
                    {"command": "sure", "description": "Süre hesapla (/sure 03.12.2026 2 hafta hukuk)"},
                    {"command": "gorev", "description": "Hızlı görev ekle (/gorev Müvekkili ara 12.12)"},
                    {"command": "kontrol", "description": "UETS + EYP + TickTick kontrolünü hemen başlat"},
                    {"command": "denetim", "description": "TickTick tüm durumlar (tamamlandı/yapılmayacak) denetimi"},
                    {"command": "uyap", "description": "UYAP e-İmza / Mobil İmza ve işlem denetimi menüsü"},
                    {"command": "islemlerim", "description": "Açık görevleri UYAP evraklarıyla çapraz denetle"},
                    {"command": "dosya", "description": "Dosya incele (/dosya 2026/142)"},
                    {"command": "durum", "description": "Sistem, SMTP, UYAP ve defter durumunu göster"},
                    {"command": "durdur", "description": "Otomatik UETS/TickTick/Notion kontrolünü durdur"},
                    {"command": "baslat", "description": "Durdurulmuş izleyiciyi tekrar başlat"},
                    {"command": "kapat", "description": "Telegram botu ve izleyiciyi tamamen kapat"},
                    {"command": "arsiv", "description": "Geçmiş 100 tebligat arşivi ve Google Drive CSV senkronu"},
                    {"command": "ticktick", "description": "TickTick ek yükleme için web oturumu aç (/ticktick şifre)"},
                    {"command": "takvim", "description": "AJANDA takvimini eşitle"},
                    {"command": "log", "description": "Son 20 izleyici kaydını göster"},
                    {"command": "yardim", "description": "Komut menüsünü göster"},
                ]
            },
            timeout=6,
        )
        if _OFFSET is None:
            _OFFSET = _offset_oku()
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
        _offset_kaydet(_OFFSET)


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
    durum_izle = "⏸️ DURDURULDU (/baslat ile açılır)" if izleyici_duraklatildi_mi() else "🟢 AKTİF (30 dk UETS / 120 dk denetim)"
    satirlar.append(f"⏱️ İzleyici: {durum_izle}")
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


def _arka_planda(fn):
    """UYAP kilidi gerektirmeyen (TickTick okuma/yazma) işleri bekletmeden çalıştırır."""
    def _is():
        try:
            fn()
        except Exception as e:
            gonder(f"❌ İşlem hatası: {e}")
    threading.Thread(target=_is, name="telegram-is", daemon=True).start()


def _uyap_arka_planda_calistir(fn):
    if not _UYAP_KILIT.acquire(blocking=False):
        gonder("⏳ Zaten devam eden bir UYAP / Mobil İmza işlemi var, lütfen bitmesini bekleyin.")
        return
    def _is():
        try:
            fn()
        except Exception as e:
            gonder(f"❌ UYAP işlem hatası: {e}")
        finally:
            _UYAP_KILIT.release()
    threading.Thread(target=_is, name="uyap-telegram-is", daemon=True).start()


def _arsiv_senkron_calistir(canli: bool = False):
    import drive_arsiv
    gonder("📦 Geçmiş 100 tebligat arşivi & Google Drive senkronu başlatıldı...")
    if canli:
        from uets_downloader import login_and_download
        login_and_download(headless=True, count=100, auto_sync=True, arsiv_modu=True)
    sonuc = drive_arsiv.arsiv_100_senkronize_et(count=100, drive_gonder=True)
    oz = drive_arsiv.ozet_durum()
    gonder(
        f"✅ Tebligat Arşivi & Google Drive Güncellendi:\n"
        f"• Yeni arşivlenen: {sonuc.get('arsivlenen', 0)} · Zaten tam (atlanan): {sonuc.get('atlanan_tam', 0)}\n"
        f"• Toplam kayıt: {oz['toplam']} · Drive tam: {oz['drive_tamam']} · Bekleyen: {oz['bekleyen']}\n"
        f"• Master CSV: {oz['csv_yolu']}"
    )


def _uyap_denetim_calistir(onay_mobil: bool = False):
    import uyap_kontrol
    ok, msj, bridge = uyap_kontrol.uyap_oturum_ac(
        onay_mobil=onay_mobil,
        durum_cb=lambda m: gonder(m) if ("onay" in m.lower() or "parmak" in m.lower()) else None,
    )
    if not ok or bridge is None:
        buton = [[{"text": "📱 Mobil İmza ile UYAP'a Gir", "callback_data": "uyap:mobil"}]] if not onay_mobil else None
        gonder(f"⚠️ UYAP açılamadı: {msj}", butonlar=buton)
        return
    gonder("🔎 UYAP oturumu hazır; açık görevler evrak & safahatlarla karşılaştırılıyor...")
    oneriler = uyap_kontrol.acik_gorevleri_uyapta_denetle(bridge=bridge, bildir_fn=gonder)
    if not oneriler:
        gonder("✅ UYAP kontrolü bitti: açık TickTick görevleri için yeni tamamlanmış dilekçe/işlem kaydı bulunmadı.")
    else:
        gonder(f"📋 Toplam {len(oneriler)} görev için tamamlama önerisi yukarıda gönderildi.")


def callback_isle(veri: str) -> dict:
    eylem = {"uets": False, "denetim": False, "takvim": False}
    veri = (veri or "").strip()
    if veri == "uets:kontrol":
        if "UETS" in _MEVCUT_ASAMA or "TickTick" in _MEVCUT_ASAMA:
            gonder(f"🔄 Şu an zaten işlem sürüyor ({_MEVCUT_ASAMA}). Bitince hemen yeni UETS turu başlatılıp sonucu yazacağım.")
        else:
            gonder("🚀 UETS kontrolü hemen başlatılıyor...")
        eylem["uets"] = True
    elif veri == "uets:ertele":
        import uyap_kontrol
        uyap_kontrol.ertele(30)
        gonder("⏸️ Hatırlatma 30 dakika ertelendi.")
    elif veri == "izle:durdur":
        izleyici_duraklat()
        asama_ayarla("Durduruldu")
        gonder(
            "⏹️ Otomatik izleyici durduruldu.\nTickTick / UETS / Notion üzerinde hiçbir otomatik işlem yapılmayacak.",
            butonlar=[[{"text": "▶️ Tekrar Başlat", "callback_data": "izle:baslat"},
                       {"text": "🛑 Botu Tamamen Kapat", "callback_data": "izle:kapat"}]],
        )
    elif veri == "izle:baslat":
        izleyici_devam_et()
        asama_ayarla("Beklemede")
        eylem["uets"] = True
        gonder(
            "▶️ Otomatik izleyici tekrar başlatıldı (30 dk UETS / 120 dk denetim).",
            butonlar=[[{"text": "⏹️ İzleyiciyi Durdur", "callback_data": "izle:durdur"}]],
        )
    elif veri == "izle:kapat":
        izleyici_duraklat()
        gonder("🛑 İzleyici ve Telegram botu kapatılıyor. Tekrar açmak için Termux'ta `avukat-izle start` çalıştırın.")
        _DURDUR_OLAYI.set()
    elif veri == "uyap:iptal":
        gonder("⏭️ UYAP girişi iptal edildi.")
    elif veri == "uyap:mobil":
        gonder("📱 Mobil İmza akışı başlatılıyor, lütfen telefonunuzdaki onay bildirimini bekleyin...")
        _uyap_arka_planda_calistir(lambda: _uyap_denetim_calistir(onay_mobil=True))
    elif veri == "uyap:islemlerim":
        _uyap_arka_planda_calistir(lambda: _uyap_denetim_calistir(onay_mobil=False))
    elif veri == "uyap:arsiv":
        _uyap_arka_planda_calistir(lambda: _arsiv_senkron_calistir(canli=False))
    elif veri == "uyap:ozet":
        def _ozet():
            import uyap_kontrol
            ok, msj, bridge = uyap_kontrol.uyap_oturum_ac(onay_mobil=False)
            if not ok or bridge is None:
                gonder(f"ℹ️ {msj}", butonlar=[[{"text": "📱 Mobil İmza ile Aç", "callback_data": "uyap:mobil"}]])
                return
            dosyalar = bridge.fetch_all_cases(include_closed=False, use_cache=True) or []
            gonder(f"⚖️ UYAP'ta açık {len(dosyalar)} dosya görünüyor.")
        _uyap_arka_planda_calistir(_ozet)
    elif veri.startswith("tt:done:"):
        parca = veri.split(":", 3)
        if len(parca) == 4:
            _, _, pid, tid = parca
            try:
                from ticktick_sync import get_ticktick_headers
                r = requests.post(
                    f"{CONFIG['TICKTICK_API_BASE']}/project/{pid}/task/{tid}/complete",
                    headers=get_ticktick_headers(),
                    timeout=10,
                )
                if r.status_code in (200, 204):
                    gonder("✅ Görev TickTick'te Tamamlandı olarak işaretlendi.")
                else:
                    gonder(f"⚠️ TickTick görev kapatılamadı (HTTP {r.status_code}).")
            except Exception as e:
                gonder(f"⚠️ TickTick tamamlama hatası: {e}")
    elif veri.startswith("tt:keep:"):
        tid = veri.split(":", 2)[-1]
        import uyap_kontrol
        uyap_kontrol.islem_reddet(tid)
        gonder("📌 Anlaşıldı, görev açık kalacak (7 gün tekrar sorulmaz).")
    return eylem


def mesaj_isle(metin: str, son_uets: float = 0.0, son_denetim: float = 0.0) -> dict:
    """
    Yetkili Telegram mesajını yorumlar, gerekiyorsa yanıt gönderir.
    Dönüş: {"uets": bool, "denetim": bool, "takvim": bool}
    """
    eylem = {"uets": False, "denetim": False, "takvim": False}
    txt = (metin or "").strip()
    if not txt:
        return eylem

    parcalar = txt.split(None, 1)
    low = parcalar[0].lower()
    arg = parcalar[1].strip() if len(parcalar) > 1 else ""
    if "@" in low:
        low = low.split("@", 1)[0]

    if low in ("/start", "/yardim", "/help", "/commands", "yardım", "yardim"):
        gonder(
            "⚖️ Avukat Asistanı Bot Komutları:\n\n"
            "/bugun — Süresi geçmiş, bugün ve 3 gün içinde biten işler\n"
            "/sure 03.12.2026 2 hafta hukuk — e-tebligat süre hesabı (tatil + adli tatil dahil)\n"
            "/gorev Müvekkili ara 12.12 — Hızlı görev ekle\n"
            "/kontrol — Hemen UETS + EYP + TickTick kontrolü yap\n"
            "/denetim — Tüm TickTick görevlerini (tamamlandı/yapılmayacak dahil) denetle ve eksikleri tamamla\n"
            "/uyap — UYAP e-İmza / Mobil İmza menüsünü aç\n"
            "/islemlerim — Açık TickTick görevlerini UYAP evraklarıyla kontrol et\n"
            "/dosya 2026/142 — Dosya özetini ve son evrak/safahatlarını getir\n"
            "/takvim — AJANDA takvimini eşitle\n"
            "/arsiv — Geçmiş 100 tebligat arşivi + Google Drive + CSV senkronu (/arsiv canli ile UETS indir)\n"
            "/ticktick ŞİFRE — TickTick'e doğrudan PDF eki yüklemek için web oturumu aç\n"
            "/durdur — Otomatik UETS/TickTick/Notion kontrolünü durdur\n"
            "/baslat — Durdurulmuş izleyiciyi tekrar başlat\n"
            "/kapat — Telegram botu ve izleyiciyi tamamen kapat\n"
            "/durum — Defter, SMTP ve son tur durumunu göster\n"
            "/log — Son 20 işlem kaydını getir\n"
            "• İstenirse 6 haneli OTP kodunu doğrudan yazabilirsiniz."
        )
    elif low in ("/durum", "durum"):
        metin_d = _durum_metni(son_uets=son_uets, son_denetim=son_denetim)
        try:
            import uyap_kontrol
            u = uyap_kontrol.imza_durumu()
            metin_d += (
                f"\n⚖️ UYAP: {'Açık ✅' if u['oturum_acik'] else 'Kapalı'} · "
                f"e-İmza: {'Takılı ✅' if u['eimza_takili'] else 'Yok'} · "
                f"Mobil: {u['operator']} ({u['gsm_maskeli']})"
            )
        except Exception:
            pass
        gonder(metin_d)
    elif low in ("/bugun", "/ozet", "bugün", "bugun", "özet"):
        def _ozet_gonder():
            import telegram_ozet
            gonder(telegram_ozet.gunluk_ozet())
        _arka_planda(_ozet_gonder)
    elif low in ("/sure", "/süre", "sure", "süre"):
        import sure_motoru
        try:
            gonder(sure_motoru.komut_coz(arg))
        except ValueError as e:
            gonder(f"⚠️ {e}\n\n" + sure_motoru.komut_coz(""))
    elif low in ("/gorev", "/görev", "/ekle"):
        def _gorev(m=arg):
            import telegram_ozet
            gonder(telegram_ozet.hizli_gorev(m))
        _arka_planda(_gorev)
    elif low in ("/log", "/logs", "log"):
        gonder(_log_metni(20))
    elif low in ("/kontrol", "/tebligat", "/uets", "kontrol"):
        if "UETS" in _MEVCUT_ASAMA or "TickTick" in _MEVCUT_ASAMA:
            gonder(f"🔄 Şu an zaten işlem sürüyor ({_MEVCUT_ASAMA}). Bitince hemen yeni UETS kontrolü başlatılıp sonucu size yazacağım.")
        else:
            gonder("🚀 UETS + EYP + TickTick kontrolü hemen başlatılıyor...")
        eylem["uets"] = True
    elif low in ("/denetim", "/audit", "denetim"):
        gonder("🧹 TickTick & Notion tam denetimi başlatılıyor...")
        eylem["denetim"] = True
    elif low in ("/takvim", "takvim"):
        gonder("📅 Takvim eşitlemesi başlatılıyor...")
        eylem["takvim"] = True
    elif low in ("/uyap", "uyap"):
        import uyap_kontrol
        u = uyap_kontrol.imza_durumu()
        ozet = (
            f"⚖️ UYAP & İmza Durumu:\n"
            f"• Oturum: {'Açık ✅' if u['oturum_acik'] else 'Kapalı'}\n"
            f"• USB e-İmza: {'Takılı ✅' if u['eimza_takili'] else 'Takılı değil'}\n"
            f"• Mobil İmza: {u['operator']} ({u['gsm_maskeli']})"
        )
        butonlar = [
            [{"text": "🔎 Açık Görevleri UYAP'ta Denetle", "callback_data": "uyap:islemlerim"}],
            [{"text": "📱 Mobil İmza ile UYAP'a Gir", "callback_data": "uyap:mobil"},
             {"text": "🔄 UETS Kontrol Et", "callback_data": "uets:kontrol"}],
            [{"text": "📦 100 Tebligat Arşivi + Drive", "callback_data": "uyap:arsiv"}],
            _kontrol_butonlari(),
        ]
        gonder(ozet, butonlar=butonlar)
    elif low in ("/durdur", "/duraklat", "/stop", "durdur"):
        izleyici_duraklat()
        asama_ayarla("Durduruldu")
        gonder(
            "⏹️ Otomatik izleyici durduruldu.\nTickTick / UETS / Notion üzerinde hiçbir otomatik işlem yapılmayacak.",
            butonlar=[[{"text": "▶️ Tekrar Başlat", "callback_data": "izle:baslat"},
                       {"text": "🛑 Botu Tamamen Kapat", "callback_data": "izle:kapat"}]],
        )
    elif low in ("/baslat", "/devam", "baslat"):
        izleyici_devam_et()
        asama_ayarla("Beklemede")
        eylem["uets"] = True
        gonder(
            "▶️ Otomatik izleyici tekrar başlatıldı (30 dk UETS / 120 dk denetim).",
            butonlar=[[{"text": "⏹️ İzleyiciyi Durdur", "callback_data": "izle:durdur"}]],
        )
    elif low in ("/kapat", "/cik", "kapat"):
        izleyici_duraklat()
        gonder("🛑 İzleyici ve Telegram botu kapatılıyor. Tekrar açmak için Termux'ta `avukat-izle start` çalıştırın.")
        _DURDUR_OLAYI.set()
    elif low in ("/arsiv", "arsiv"):
        canli = arg.lower() in ("canli", "canlı", "indir", "--canli")
        _uyap_arka_planda_calistir(lambda: _arsiv_senkron_calistir(canli=canli))
    elif low in ("/ticktick", "/tt", "ticktick"):
        if not arg:
            import ticktick_web
            hazir = "✅ Açık" if ticktick_web.oturum_hazir_mi() else "❌ Kapalı"
            gonder(
                f"📎 TickTick Web Ek Oturumu: {hazir}\n\n"
                "Doğrudan PDF eki yüklemek için:\n"
                "`/ticktick TICKTICK_SIFRENIZ`\n"
                "(Mesajınız güvenlik için sohbetten otomatik silinir.)"
            )
        else:
            def _tt_login(sifre_val=arg):
                import ticktick_web
                ok, msj = ticktick_web.giris_sifre_ile(sifre=sifre_val)
                if ok:
                    gonder(f"✅ {msj}\nBundan sonraki UETS/denetim turunda tüm PDF ekleri doğrudan görevlerin içine eklenecek.")
                else:
                    gonder(f"❌ {msj}\nGoogle ile giriş kullanıyorsanız Termux'ta `python3 asistan.py ticktick-giris` komutunu kullanabilirsiniz.")
            _uyap_arka_planda_calistir(_tt_login)
    elif low in ("/islemlerim", "/islem", "islemlerim"):
        _uyap_arka_planda_calistir(lambda: _uyap_denetim_calistir(onay_mobil=False))
    elif low in ("/dosya", "dosya"):
        def _dosya():
            import uyap_kontrol
            yanit, butonlar = uyap_kontrol.dosya_incele(arg, onay_mobil=False)
            gonder(yanit, butonlar=butonlar)
        _uyap_arka_planda_calistir(_dosya)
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
            print(f"⚠️ Telegram getUpdates HTTP {r.status_code}: {r.text[:160]}")
            time.sleep(2 if r.status_code == 409 else min(5, max(1, sure_sn)))
            return eylem
        for upd in r.json().get("result") or []:
            _OFFSET = upd["update_id"] + 1
            _BASLADI = True
            _offset_kaydet(_OFFSET)
            try:
                cb = upd.get("callback_query")
                if cb:
                    cid = str(((cb.get("message") or {}).get("chat") or {}).get("id") or cb.get("from", {}).get("id", ""))
                    if cid == chat_id:
                        _buton_yanitla(cb.get("id", ""), "İşleniyor...")
                        print(f"📲 Telegram buton: {cb.get('data') or ''}")
                        res = callback_isle(cb.get("data") or "")
                        for k in eylem:
                            eylem[k] = eylem[k] or res[k]
                    continue
                msg = upd.get("message") or {}
                if str((msg.get("chat") or {}).get("id", "")) != chat_id:
                    continue
                # İlk çalıştırmada offset dosyası yoksa 15 dk'dan eski birikmiş mesajları atla; tazeleri işle
                if params.get("offset") is None and msg.get("date") and (time.time() - float(msg["date"]) > 900):
                    continue
                txt_in = msg.get("text") or ""
                if txt_in:
                    gizli_komut = txt_in.strip().lower().startswith(("/ticktick ", "/tt "))
                    print(f"📲 Telegram komutu: {'/ticktick ***' if gizli_komut else txt_in[:80]}")
                    if gizli_komut and msg.get("message_id"):
                        try:
                            requests.post(
                                f"{base}/deleteMessage",
                                json={"chat_id": chat_id, "message_id": msg["message_id"]},
                                timeout=6,
                            )
                        except Exception:
                            pass
                res = mesaj_isle(txt_in, son_uets=son_uets, son_denetim=son_denetim)
                for k in eylem:
                    eylem[k] = eylem[k] or res[k]
            except Exception as upd_err:
                print(f"⚠️ Telegram mesaj işleme hatası: {upd_err}")
    except Exception as poll_err:
        print(f"⚠️ Telegram dinleme hatası: {poll_err}")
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


def _sabah_ozeti_kontrol():
    """Günde bir kez (SABAH_OZET_SAATI, varsayılan 08:30) süre özetini kendiliğinden gönderir."""
    try:
        import telegram_ozet
        if izleyici_duraklatildi_mi() or not telegram_ozet.sabah_ozeti_gerekli_mi():
            return
        telegram_ozet.sabah_ozeti_isaretle()
        gonder(telegram_ozet.gunluk_ozet())
    except Exception as e:
        print(f"⚠️ Sabah özeti gönderilemedi: {e}")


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
                try:
                    _sabah_ozeti_kontrol()
                    su, sd = (durum_fn() if durum_fn else (0.0, 0.0))
                    res = komutlari_bekle_ve_isle(sure_sn=15, son_uets=su, son_denetim=sd)
                    if any(res.values()) or _DURDUR_OLAYI.is_set():
                        with _KUYRUK_KILIT:
                            for k, v in res.items():
                                if v:
                                    _KUYRUK[k] = True
                        if uyan_olayi is not None:
                            uyan_olayi.set()
                except Exception as loop_err:
                    print(f"⚠️ Telegram döngü hatası (yeniden deneniyor): {loop_err}")
                    time.sleep(3)
        finally:
            _DINLEYICI_AKTIF = False

    t = threading.Thread(target=_dongu, name="telegram-komut-dinleyici", daemon=True)
    t.start()
    return t


def arka_plan_dinleyici_durdur():
    _DURDUR_OLAYI.set()
