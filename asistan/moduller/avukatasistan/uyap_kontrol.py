#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
⚖️ UYAP Akıllı İmza & İşlemlerim Kontrol Modülü

- USB e-imza takılıysa (PIN ayarlıysa) doğrudan sessiz e-imza ile UYAP'a bağlanır.
- E-imza takılı değilse hiçbir zaman kendiliğinden telefona mobil imza pop-up'ı yollamaz;
  Telegram'dan butonlu onay ("[📱 Mobil İmza ile Gir]") ister.
- Açık TickTick görevlerindeki dosyaları UYAP Evrak / Safahat verisiyle çapraz kontrol eder;
  avukat tarafından dilekçe/işlem gönderildiği tespit edilirse görevi körü körüne kapatmak yerine
  Telegram'dan tek tıkla tamamlama onayı ("[✅ Tamamla]") sunar.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

from config import CONFIG
import kimlik


_OP_MAP = {
    "1": "turkcell",
    "turkcell": "turkcell",
    "2": "turktelekom",
    "turktelekom": "turktelekom",
    "avea": "turktelekom",
    "tt": "turktelekom",
    "3": "vodafone",
    "vodafone": "vodafone",
}

_AVUKAT_ISLEM_ANAHTARLARI = (
    "dilekçe", "dilekce", "cevap", "istinaf", "temyiz", "itiraz", "beyan",
    "mazeret", "talep", "vekalet", "savunma", "icra takibi", "tahsilat",
    "harç", "harc", "masraf", "feragat", "ıslah", "islah", "bilirkişi",
)


def _veri_dizini() -> Path:
    d = os.environ.get("UYAP_VERI_DIZINI") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "veri")
    p = Path(d)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _bildirim_durum_yolu() -> Path:
    return _veri_dizini() / "uyap_kontrol_bildirim.json"


def _durum_yukle() -> dict:
    p = _bildirim_durum_yolu()
    try:
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {"bildirilen": {}, "reddedilen": {}, "ertele_bitis": 0.0, "son_hatirlatma": 0.0}


def _durum_kaydet(d: dict) -> None:
    try:
        _bildirim_durum_yolu().write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def ertele(dakika: int = 30) -> float:
    d = _durum_yukle()
    bitis = time.time() + max(1, int(dakika)) * 60
    d["ertele_bitis"] = bitis
    _durum_kaydet(d)
    return bitis


def islem_reddet(task_id: str) -> None:
    if not task_id:
        return
    d = _durum_yukle()
    d.setdefault("reddedilen", {})[str(task_id)] = time.time()
    _durum_kaydet(d)


def imza_ayarlari() -> dict:
    """E-İmza PIN ve Mobil İmza (TC, GSM, operatör) bilgilerini yerel kaynaklardan toplar."""
    pin = str(CONFIG.get("EIMZA_PIN") or "").strip()
    tc = re.sub(r"\D", "", str(CONFIG.get("UYAP_TC") or CONFIG.get("UETS_TCKN") or ""))
    gsm = re.sub(r"\D", "", str(CONFIG.get("UYAP_GSM") or ""))
    op_raw = str(CONFIG.get("UYAP_OPERATOR") or "").strip().lower()

    caneditor_json = Path.home() / ".caneditor" / "kisisel.json"
    if caneditor_json.is_file():
        try:
            kd = json.loads(caneditor_json.read_text(encoding="utf-8"))
            pin = pin or str(kd.get("pin") or kd.get("eimza_pin") or kd.get("PIN") or "").strip()
            tc = tc or re.sub(r"\D", "", str(kd.get("tc") or kd.get("tckn") or kd.get("TCKNo") or ""))
            gsm = gsm or re.sub(r"\D", "", str(kd.get("gsm") or kd.get("telefon") or kd.get("GSMNo") or ""))
            op_raw = op_raw or str(kd.get("operator") or kd.get("GSMType") or "").strip().lower()
        except Exception:
            pass

    mobile_cfg = Path.home() / ".uki" / "mobileConfig"
    if mobile_cfg.is_file():
        try:
            kv = {}
            for line in mobile_cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    kv[k.strip()] = v.strip()
            tc = tc or re.sub(r"\D", "", kv.get("TCKNo", ""))
            gsm = gsm or re.sub(r"\D", "", kv.get("GSMNo", ""))
            op_raw = op_raw or kv.get("GSMType", "").strip().lower()
        except Exception:
            pass

    if gsm.startswith("90") and len(gsm) == 12:
        gsm = gsm[2:]
    elif gsm.startswith("0") and len(gsm) == 11:
        gsm = gsm[1:]

    op = _OP_MAP.get(op_raw, "")
    if not op and gsm:
        if gsm.startswith(("50", "55")):
            op = "turktelekom"
        elif gsm.startswith("54"):
            op = "vodafone"
        else:
            op = "turkcell"

    return {"pin": pin, "tc": tc, "gsm": gsm, "operator": op or "turktelekom"}


def _evrak_koprusu_yukle():
    """Varsa udemobile/avukatasistan evrak modülündeki UyapBrowserBridge sınıfını döndürür."""
    kandidatlar = []
    if os.environ.get("UYAP_EVRAK_DIR"):
        kandidatlar.append(Path(os.environ["UYAP_EVRAK_DIR"]))
    kok = Path(__file__).resolve()
    kandidatlar.extend([
        kok.parents[2] / "evrak" if len(kok.parents) > 2 else Path("/nonexistent"),
        Path.home() / "udemobile" / "asistan" / "moduller" / "evrak",
        Path.home() / "uyap-evrak-indirici",
    ])
    for d in kandidatlar:
        if (d / "uyap_indirici.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            import uyap_indirici  # type: ignore
            return uyap_indirici
    return None


_BRIDGE = None


def kopru_al():
    global _BRIDGE
    mod = _evrak_koprusu_yukle()
    if mod is None:
        return None
    if _BRIDGE is None:
        _BRIDGE = mod.UyapBrowserBridge()
    return _BRIDGE


def imza_durumu() -> dict:
    ay = imza_ayarlari()
    bridge = kopru_al()
    oturum_acik = False
    eimza_takili = False
    if bridge is not None:
        try:
            oturum_acik = bool(bridge.is_logged_in())
        except Exception:
            pass
        try:
            eimza_takili = bool(bridge.kart_takili_mi())
        except Exception:
            pass
    gsm = ay["gsm"]
    gsm_mask = f"***{gsm[-4:]}" if len(gsm) >= 4 else "(yok)"
    return {
        "kopru_var": bridge is not None,
        "oturum_acik": oturum_acik,
        "eimza_takili": eimza_takili,
        "pin_ayarli": bool(ay["pin"]),
        "mobil_hazir": bool(ay["tc"] and ay["gsm"]),
        "gsm_maskeli": gsm_mask,
        "operator": ay["operator"],
    }


def uyap_oturum_ac(onay_mobil: bool = False, durum_cb=None) -> tuple[bool, str, object]:
    """
    Akıllı UYAP girişi:
      1) Zaten açıksa mevcut oturumu kullanır.
      2) USB e-imza takılı + PIN varsa sessiz e-imza ile girer.
      3) Yalnız `onay_mobil=True` ise Mobil İmza başlatır.
    """
    bridge = kopru_al()
    if bridge is None:
        return False, "UYAP köprü modülü (uyap_indirici.py) bulunamadı.", None

    ay = imza_ayarlari()
    try:
        if bridge.is_logged_in():
            return True, "UYAP oturumu zaten açık.", bridge
    except Exception:
        pass

    eimza_ok = False
    try:
        eimza_ok = bool(bridge.kart_takili_mi())
    except Exception:
        pass

    if eimza_ok and ay["pin"]:
        ok, msj = bridge.auto_relogin(pin=ay["pin"])
        return bool(ok), msj, bridge if ok else None

    if not onay_mobil:
        if eimza_ok and not ay["pin"]:
            return False, "USB e-imza kartı takılı ama EIMZA_PIN ayarlı değil.", None
        return False, "UYAP oturumu kapalı (e-imza yok; mobil imza için kullanıcı onayı gerekir).", None

    if not (ay["tc"] and ay["gsm"]):
        return False, "Mobil İmza için TC ve GSM ayarlı değil (.env veya ~/.uki/mobileConfig).", None

    ok, msj = bridge.login_with_mobil_imza(
        ay["tc"], ay["gsm"], ay["operator"], status_cb=durum_cb, confirmed=True
    )
    return bool(ok), msj, bridge if ok else None


def _tarih_coz(deger) -> dt.date | None:
    s = str(deger or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        m = re.search(r"(\d{4}-\d{2}-\d{2}|\d{2}[./]\d{2}[./]\d{4})", s)
        if m:
            try:
                return dt.datetime.strptime(m.group(1), fmt).date()
            except ValueError:
                pass
    return None


def _norm_birim_esas(birim: str, esas: str) -> tuple[str, str]:
    b = re.sub(r"\s+", " ", (birim or "").lower()).strip()
    b = b.replace("mahkemesi", "mah").replace("icra dairesi", "icra")
    e = re.sub(r"\s+", "", str(esas or "")).strip()
    return b, e


def yapilan_islem_tespiti(gorev: dict, evraklar: list[dict], safahatlar: list[dict], avukat_adi: str = "") -> dict | None:
    """
    Açık TickTick görevi açıldıktan sonra UYAP evrak veya safahatlarında
    avukat/taraf dilekçesi veya tamamlayıcı işlem olup olmadığını denetler.
    """
    ref_tarih = (
        _tarih_coz(gorev.get("startDate"))
        or _tarih_coz(gorev.get("createdTime"))
        or (dt.date.today() - dt.timedelta(days=14))
    )
    min_tarih = ref_tarih - dt.timedelta(days=1)
    av_parcalar = [p.lower() for p in re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü]{3,}", avukat_adi or "")]

    for kaynak_tur, liste in (("evrak", evraklar or []), ("safahat", safahatlar or [])):
        for kayit in liste:
            aciklama = str(kayit.get("aciklama") or kayit.get("islem") or "").strip()
            tur = str(kayit.get("tur") or kayit.get("islem") or "").strip()
            tam = f"{tur} {aciklama}".strip()
            low = tam.lower()
            if not tam:
                continue

            tar = _tarih_coz(kayit.get("tarih") or kayit.get("evrakTarihi") or kayit.get("safahatTarihiSTR"))
            if tar and tar < min_tarih:
                continue

            avukat_gonderimi = any(k in low for k in _AVUKAT_ISLEM_ANAHTARLARI)
            if not avukat_gonderimi and av_parcalar:
                gonderen = str(kayit.get("gonderen") or kayit.get("birim") or "").lower()
                avukat_gonderimi = bool(gonderen and all(p in gonderen for p in av_parcalar[-2:]))

            if avukat_gonderimi:
                return {
                    "bulundu": True,
                    "kaynak": kaynak_tur,
                    "tarih": tar.strftime("%d.%m.%Y") if tar else str(kayit.get("tarih") or ""),
                    "tur": tur or "İşlem",
                    "ozet": aciklama[:140] or tur,
                }
    return None


def _uyap_dosya_detay_cek(bridge, dosya_id: str) -> tuple[list[dict], list[dict]]:
    did = dosya_id if str(dosya_id).startswith('"') else f'"{dosya_id}"'
    js = f"""
    return (async () => {{
        const post = async (u, body) => {{
            try {{
                const r = await fetch(u, {{
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: {{'Content-Type': 'application/json', 'Accept': 'application/json, */*'}},
                    body: JSON.stringify(body)
                }});
                return r.ok ? await r.json() : null;
            }} catch (_) {{ return null; }}
        }};
        const ev = await post('/list_dosya_evraklar.ajx', {{dosyaId: {json.dumps(did)}, pageNumber: 1}});
        const sf = await post('/dosya_safahat_bilgileri_brd.ajx', {{dosyaId: {json.dumps(did)}}});
        return {{evraklar: (ev && (ev.tumEvraklar || ev.son20Evrak)) || [], safahatlar: (sf && sf.safahatlar) || []}};
    }})();
    """
    veri = bridge.eval_js(js, timeout=25.0, retries=1, target="uyap") or {}
    return veri.get("evraklar") or [], veri.get("safahatlar") or []


def acik_gorevleri_uyapta_denetle(bridge=None, gorevler=None, max_gorev: int = 20, bildir_fn=None) -> list[dict]:
    """
    Açık TickTick görevlerindeki dosyaları UYAP evrak ve safahatlarıyla karşılaştırır.
    İşlem yapıldığı görülen görevler için `bildir_fn` ile Telegram'a butonlu onay gönderir.
    """
    if bridge is None:
        ok, msj, bridge = uyap_oturum_ac(onay_mobil=False)
        if not ok or bridge is None:
            return []

    if gorevler is None:
        from ticktick_sync import tum_aktif_gorevler
        gorevler = tum_aktif_gorevler() or []

    uyap_dosyalar = bridge.fetch_all_cases(include_closed=True, use_cache=True) or []
    by_esas: dict[str, list[dict]] = {}
    for d in uyap_dosyalar:
        eno = re.sub(r"\s+", "", str(d.get("dosyaNo") or "")).strip()
        if eno:
            by_esas.setdefault(eno, []).append(d)

    durum = _durum_yukle()
    bildirilen = durum.setdefault("bildirilen", {})
    reddedilen = durum.setdefault("reddedilen", {})
    av_adi = str(CONFIG.get("AVUKAT_ADI") or "")

    oneriler = []
    incelenen = 0
    for g in gorevler:
        if g.get("status", 0) != 0:
            continue
        k = kimlik.oku(g.get("content") or "")
        esas_ham = k.get("esas") or ""
        if not esas_ham:
            m_es = re.search(r"(20\d{2}|19\d{2})\s*/\s*(\d+)", f"{g.get('title', '')} {g.get('content', '')}")
            if m_es:
                esas_ham = f"{m_es.group(1)}/{m_es.group(2)}"
        elif k.get("tur") not in ("TEBLİGAT", "DURUŞMA", "DOSYA"):
            continue
        esas = re.sub(r"\s+", "", str(esas_ham)).strip()
        if not esas or esas not in by_esas:
            continue
        tid = str(g.get("id") or "")
        if tid in reddedilen and time.time() - float(reddedilen[tid] or 0) < 7 * 86400:
            continue
        if tid in bildirilen and time.time() - float(bildirilen[tid] or 0) < 24 * 3600:
            continue

        adaylar = by_esas[esas]
        secili = adaylar[0]
        if len(adaylar) > 1 and k.get("mahkeme"):
            nb, _ = _norm_birim_esas(k["mahkeme"], esas)
            for a in adaylar:
                ab, _ = _norm_birim_esas(a.get("birimAdi", ""), esas)
                if nb and (nb in ab or ab in nb):
                    secili = a
                    break

        did = secili.get("dosyaId")
        if not did:
            continue
        incelenen += 1
        try:
            evraklar, safahatlar = _uyap_dosya_detay_cek(bridge, did)
        except Exception:
            evraklar, safahatlar = [], []

        bulgu = yapilan_islem_tespiti(g, evraklar, safahatlar, avukat_adi=av_adi)
        if bulgu:
            pid = str(g.get("projectId") or g.get("_pid") or "inbox")
            kayit = {"gorev": g, "dosya": secili, "bulgu": bulgu, "projectId": pid, "taskId": tid}
            oneriler.append(kayit)
            bildirilen[tid] = time.time()
            if bildir_fn is not None:
                baslik = (g.get("title") or "")[:90]
                birim = secili.get("birimAdi") or k.get("mahkeme") or ""
                mesaj = (
                    f"🕵️‍♂️ UYAP İşlem Tespit Edildi:\n"
                    f"📁 {birim} - {esas}\n"
                    f"📌 Görev: {baslik}\n"
                    f"📄 {bulgu['tarih']} — {bulgu['ozet']}\n\n"
                    f"Bu görev tamamlanmış görünüyor; TickTick'te kapatayım mı?"
                )
                butonlar = [[
                    {"text": "✅ Görevi Tamamla", "callback_data": f"tt:done:{pid}:{tid}"[:64]},
                    {"text": "📌 Açık Kalsın", "callback_data": f"tt:keep:{tid}"[:64]},
                ]]
                bildir_fn(mesaj, butonlar)
        if incelenen >= max_gorev:
            break

    _durum_kaydet(durum)
    return oneriler


def dosya_incele(sorgu: str, onay_mobil: bool = False) -> tuple[str, list | None]:
    """UYAP (açıksa/imza varsa) ve yerel defter üzerinden bir dosyanın son durumunu özetler."""
    m = re.search(r"(20\d{2}|19\d{2})\s*/\s*(\d+)", sorgu or "")
    esas = f"{m.group(1)}/{m.group(2)}" if m else (sorgu or "").strip()
    if not esas:
        return "Kullanım: `/dosya 2026/142` (esas numarası yazın).", None

    ok, msj, bridge = uyap_oturum_ac(onay_mobil=onay_mobil)
    satirlar = []
    butonlar = None

    if ok and bridge is not None:
        try:
            dosyalar = bridge.fetch_all_cases(include_closed=True, use_cache=True) or []
            eslesen = [d for d in dosyalar if re.sub(r"\s+", "", str(d.get("dosyaNo") or "")) == re.sub(r"\s+", "", esas)]
            if eslesen:
                d = eslesen[0]
                satirlar.append(f"📁 {d.get('birimAdi', '')} — {d.get('dosyaNo', '')} [{d.get('dosyaDurum', 'Bilinmiyor')}]")
                ev, sf = _uyap_dosya_detay_cek(bridge, d["dosyaId"])
                if ev:
                    satirlar.append("\n📄 Son Evraklar:")
                    for e in ev[:5]:
                        satirlar.append(f"  • {e.get('tarih', e.get('evrakTarihi', ''))} — {(e.get('aciklama') or e.get('tur') or '')[:80]}")
                if sf:
                    satirlar.append("\n🧾 Son Safahat:")
                    for s in sf[:5]:
                        satirlar.append(f"  • {s.get('safahatTarihiSTR', s.get('tarih', ''))} — {(s.get('safahatTuruAciklama') or s.get('aciklama') or '')[:80]}")
        except Exception as err:
            satirlar.append(f"⚠️ UYAP sorgusunda hata: {err}")
    else:
        satirlar.append(f"ℹ️ UYAP canlı bağlantısı kapalı ({msj}).")
        butonlar = [[
            {"text": "📱 Mobil İmza ile UYAP'a Bak", "callback_data": "uyap:mobil"},
            {"text": "🔄 UETS Kontrol Et", "callback_data": "uets:kontrol"},
        ]]

    try:
        import defter
        kayit = defter.dosya_bul(esas)
        if kayit:
            satirlar.append(f"\n📚 Defter Kaydı: {kayit.get('birim')} {kayit.get('esas')} [{kayit.get('durum') or '—'}]")
            if kayit.get("muvekkil"):
                satirlar.append(f"👤 Müvekkil: {kayit['muvekkil']}")
            if kayit.get("taraflar"):
                tf = ", ".join(f"{t['ad']} ({t['rol']})" for t in kayit["taraflar"][:6])
                satirlar.append(f"👥 Taraflar: {tf}")
    except Exception:
        pass

    if not satirlar:
        return f"🔎 '{esas}' için UYAP veya defterde kayıt bulunamadı.", butonlar
    return "\n".join(satirlar)[:3800], butonlar


def hatirlatma_gerekli_mi(son_basarili_uets: float, esik_sn: int = 1800) -> bool:
    """Son kontrolün üzerinden >= 30 dk geçmiş ve sorun/erteleme yoksa True döner."""
    simdi = time.time()
    d = _durum_yukle()
    if simdi < float(d.get("ertele_bitis") or 0):
        return False
    if simdi - float(d.get("son_hatirlatma") or 0) < esik_sn:
        return False
    return (simdi - (son_basarili_uets or 0)) >= esik_sn


def hatirlatma_isaretle() -> None:
    d = _durum_yukle()
    d["son_hatirlatma"] = time.time()
    _durum_kaydet(d)


def otomatik_denetim_turu(bildir_fn=None) -> dict:
    """Eğer UYAP oturumu açıksa veya USB e-imza takılıysa sessizce açık görevleri denetler."""
    if str(CONFIG.get("UYAP_OTOMATIK_KONTROL", "1")).strip() in ("0", "false", "hayir"):
        return {"atlandi": True}
    ok, msj, bridge = uyap_oturum_ac(onay_mobil=False)
    if not ok or bridge is None:
        return {"bagli": False, "neden": msj}
    oneriler = acik_gorevleri_uyapta_denetle(bridge=bridge, bildir_fn=bildir_fn)
    return {"bagli": True, "oneri_sayisi": len(oneriler)}
