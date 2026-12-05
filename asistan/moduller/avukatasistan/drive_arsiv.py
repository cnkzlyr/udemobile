#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
📦 UETS + GOOGLE DRIVE KALICI ARŞİV SİSTEMİ

- Geçmiş 100 tebligatın (ve yeni gelenlerin) ham `.eyp` paketini, EYP içinden çıkan tüm PDF'leri
  (üstyazı + ekler) ve `bilgi.json` özet dosyasını barkod bazlı düzenli klasörlere arşivler.
- Google Drive Webhook (`google_drive_webhook`) üzerinden `UYAP_Arsiv/Tebligatlar/...` altına
  yalnızca eksik dosyaları yükler; zaten Drive'da/yerelde olan barkodları tekrar indirmez.
- Tüm tebligatların bütün alanlarını içeren kapsamlı `UETS_Tum_Tebligatlar_Detay.csv` dosyasını
  üretir ve Google Drive kök klasörüne (`Tebligatlar/`) eşitler.
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import json
import os
import re
import shutil
from pathlib import Path

import requests

from config import CONFIG


_CSV_BASLIKLAR = [
    "Barkod", "UETS_No", "Mahkeme", "Esas_No", "Gonderen", "Konu",
    "Gelis_Tarihi", "Teblig_Sayilma_Tarihi", "Yasal_Son_Gun", "Uygulanan_Sure",
    "Muvekkil_Etiketi", "Davacilar", "Davalilar", "Vekiller", "Diger_Taraflar",
    "Durusma_Tarihi", "Evrak_Sayisi", "Evrak_Listesi",
    "EYP_Dosyasi", "Yerel_Klasor", "Drive_Klasor", "Drive_Tamam",
    "Notion_URL", "TickTick_Gorev_ID",
]


def _kok_dizin() -> Path:
    ozel = os.environ.get("UETS_ARSIV_DIR", "").strip()
    if ozel:
        p = Path(ozel)
        p.mkdir(parents=True, exist_ok=True)
        return p
    for d in CONFIG.get("DOWNLOAD_DIRS") or []:
        if os.path.exists(d):
            p = Path(d) / "Tebligat_Arsivi"
            p.mkdir(parents=True, exist_ok=True)
            return p
    p = Path.home() / "Downloads" / "UETS_Arsivi" / "Tebligat_Arsivi"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _indeks_yolu() -> Path:
    return _kok_dizin() / "arsiv_indeks.json"


def _csv_yolu() -> Path:
    return _kok_dizin() / "UETS_Tum_Tebligatlar_Detay.csv"


def _temiz_ad(metin: str, varsayilan: str = "Diger", max_uzun: int = 60) -> str:
    s = re.sub(r"[\\/:*?\"<>|\r\n]+", "_", str(metin or "")).strip(" ._")
    s = re.sub(r"\s+", " ", s)
    return (s[:max_uzun].strip(" ._")) or varsayilan


def webhook_bul() -> tuple[str, str]:
    """(.env / watcher_config / caneditor) içinden (google_drive_webhook, local_drive_dir) döner."""
    wh = str(os.environ.get("DRIVE_WEBHOOK") or os.environ.get("GOOGLE_DRIVE_WEBHOOK") or "").strip()
    ldir = str(os.environ.get("GOOGLE_DRIVE_DIR") or "").strip()
    aday_dosyalar = [
        Path.home() / "uyap-evrak-indirici" / "watcher_config.json",
        Path.home() / "udemobile" / "asistan" / "moduller" / "evrak" / "watcher_config.json",
        Path.home() / ".caneditor" / "kisisel.json",
    ]
    for p in aday_dosyalar:
        if not p.is_file():
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not wh:
                wh = str(d.get("google_drive_webhook") or d.get("drive_webhook") or "").strip()
            if not ldir:
                ldir = str(d.get("google_drive_dir") or "").strip()
        except Exception:
            pass
    return wh, ldir


def indeks_yukle() -> dict:
    p = _indeks_yolu()
    try:
        if p.is_file():
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d.setdefault("kayitlar", {})
                return d
    except Exception:
        pass
    return {"kayitlar": {}, "guncellendi": ""}


def indeks_kaydet(indeks: dict) -> None:
    indeks["guncellendi"] = dt.datetime.now().isoformat(timespec="seconds")
    p = _indeks_yolu()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(indeks, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _anahtar(barkod: str = "", uets_no: str = "") -> str:
    b = re.sub(r"\D", "", str(barkod or ""))
    if b:
        return b
    u = str(uets_no or "").strip()
    return f"uets_{u}" if u else ""


def drive_linkleri_getir(barkod: str = "", uets_no: str = "") -> dict:
    """Arşiv indeksinden tebligatın Google Drive dosya linklerini ({'ekler/ustyazi.pdf': url, ...}) döner."""
    k = _anahtar(barkod, uets_no)
    if not k:
        return {}
    kay = indeks_yukle().get("kayitlar", {}).get(k) or {}
    return dict(kay.get("yuklenen_linkler") or {})


def arsivde_mevcut_mu(barkod: str = "", uets_no: str = "", drive_kontrol: bool = False) -> bool:
    """Bu tebligat hem yerel EYP/evrak arşivi hem (istenirse) Google Drive açısından tam mı?"""
    k = _anahtar(barkod, uets_no)
    if not k:
        return False
    kay = indeks_yukle().get("kayitlar", {}).get(k)
    if not kay:
        return False
    eyp_ok = bool(kay.get("eyp_yerel") and os.path.exists(kay["eyp_yerel"]))
    if not eyp_ok:
        return False
    if drive_kontrol and not kay.get("drive_tamam"):
        return False
    return True


def drive_yukle(yerel_dosya: Path | str, drive_klasor_yolu: str) -> dict:
    """Dosyayı yerel Google Drive klasörüne veya Google Apps Script Webhook'una yükler."""
    p = Path(yerel_dosya)
    if not p.is_file() or p.stat().st_size == 0:
        return {"status": "error", "message": "Dosya yok"}

    wh, ldir = webhook_bul()
    if ldir and Path(ldir).exists():
        try:
            hedef = Path(ldir) / drive_klasor_yolu / p.name
            hedef.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, hedef)
            return {"status": "success", "mode": "local_drive", "path": str(hedef)}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    if wh:
        try:
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            resp = requests.post(
                wh,
                json={
                    "filename": p.name,
                    "folder_path": drive_klasor_yolu.replace("\\", "/").strip("/"),
                    "content": b64,
                },
                timeout=60,
            )
            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError:
                    return {"status": "error", "message": "Apps Script JSON döndürmedi"}
            return {"status": "error", "message": f"HTTP {resp.status_code}"}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    return {"status": "skipped", "message": "Drive yapılandırılmamış"}


def _taraflari_ayir(parties: list[dict]) -> dict:
    davacilar, davalilar, vekiller, diger = [], [], [], []
    seen = set()
    for p in parties or []:
        adi = re.sub(r"\s+", " ", str(p.get("adi") or "")).strip()
        rol = re.sub(r"\s+", " ", str(p.get("rol") or "")).strip()
        if not adi:
            continue
        kk = (rol.casefold(), adi.casefold())
        if kk in seen:
            continue
        seen.add(kk)
        rl = rol.lower()
        if any(x in rl for x in ("vekil", "müdafi", "mudafi")):
            if adi not in vekiller:
                vekiller.append(adi)
        elif any(x in rl for x in ("davacı", "davaci", "müşteki", "musteki", "katılan", "alacaklı")):
            davacilar.append(f"{adi} ({rol})" if rol else adi)
        elif any(x in rl for x in ("davalı", "davali", "sanık", "sanik", "borçlu", "şüpheli")):
            davalilar.append(f"{adi} ({rol})" if rol else adi)
        else:
            diger.append(f"{rol}: {adi}" if rol else adi)
    return {
        "davacilar": " | ".join(davacilar),
        "davalilar": " | ".join(davalilar),
        "vekiller": " | ".join(vekiller),
        "diger": " | ".join(diger),
    }


def tebligat_arsivle(tebligat: dict, eyp_path: str | None = None, drive_gonder: bool = True, csv_guncelle: bool = True) -> dict:
    """
    Tek bir tebligatı ham EYP + çıkarılan tüm PDF/UDF + `bilgi.json` ile birlikte
    düzenli barkod klasörüne yazar, eksik dosyaları Google Drive'a yükler ve master CSV'yi günceller.
    """
    barcode = str(tebligat.get("barcode") or "").strip()
    uets_no = str(tebligat.get("uets_no") or "").strip()
    anahtar = _anahtar(barcode, uets_no)
    if not anahtar:
        return {"tamam": False, "neden": "barkod/uets_no yok"}

    court = str(tebligat.get("court") or "").strip()
    esas = str(tebligat.get("esas_no") or "").strip()
    dl = tebligat.get("deadlines") or {}
    gelis_str = str(dl.get("gelis_str") or "")
    m_yil = re.search(r"\b(20\d{2})\b", gelis_str)
    yil = m_yil.group(1) if m_yil else str(dt.date.today().year)

    mahkeme_kl = _temiz_ad(court or "Diger_Merciler", "Diger_Merciler", 45)
    esas_kl = _temiz_ad(esas.replace("/", "-") if esas else "Esassiz", "Esassiz", 24)
    paket_kl = f"{esas_kl}_{anahtar}"

    yerel_kl = _kok_dizin() / yil / mahkeme_kl / paket_kl
    yerel_kl.mkdir(parents=True, exist_ok=True)
    drive_kl = f"Tebligatlar/{yil}/{mahkeme_kl}/{paket_kl}"

    # 1. Ham EYP paketini arşiv klasörüne kopyala
    kaynak_eyp = eyp_path or tebligat.get("eyp_path") or ""
    hedef_eyp = ""
    arsivlenecek_dosyalar: list[Path] = []
    if kaynak_eyp and os.path.isfile(kaynak_eyp):
        hedef_eyp_p = yerel_kl / f"{anahtar}.eyp"
        if not hedef_eyp_p.exists() or hedef_eyp_p.stat().st_size != Path(kaynak_eyp).stat().st_size:
            shutil.copy2(kaynak_eyp, hedef_eyp_p)
        hedef_eyp = str(hedef_eyp_p)
        arsivlenecek_dosyalar.append(hedef_eyp_p)

    # 2. Ayıklanmış PDF/UDF ekleri (üstyazı + ekler) kopyala
    ek_dir = yerel_kl / "ekler"
    ek_dir.mkdir(exist_ok=True)
    for ep in tebligat.get("extracted_paths") or []:
        if ep and os.path.isfile(ep):
            dst_ep = ek_dir / os.path.basename(ep)
            if not dst_ep.exists() or dst_ep.stat().st_size != Path(ep).stat().st_size:
                shutil.copy2(ep, dst_ep)
            arsivlenecek_dosyalar.append(dst_ep)

    docs = tebligat.get("documents") or []
    durusma_list = [f"{d.get('hearing_date', '')} {d.get('hearing_time', '')}".strip() for d in docs if d.get("hearing_date")]
    tf = _taraflari_ayir(tebligat.get("parties") or [])

    # 3. Kapsamlı bilgi.json metadata
    bilgi = {
        "barkod": barcode,
        "uets_no": uets_no,
        "mahkeme": court,
        "esas_no": esas,
        "gonderen": str(tebligat.get("gonderen") or ""),
        "konu": str(tebligat.get("konu_raw") or ""),
        "gelis_tarihi": gelis_str,
        "teblig_sayilma_tarihi": str(dl.get("teblig_str") or ""),
        "yasal_son_gun": str(dl.get("target_str") or dl.get("d14_str") or ""),
        "uygulanan_sure": str(dl.get("target_label") or ""),
        "7_gunluk_son": str(dl.get("d7_str") or ""),
        "14_gunluk_son": str(dl.get("d14_str") or ""),
        "muvekkil_etiketi": str(tebligat.get("client_tag") or ""),
        "notion_url": str(tebligat.get("notion_url") or ""),
        "ticktick_id": str(tebligat.get("ticktick_id") or ""),
        "durusmalar": durusma_list,
        "taraflar": tebligat.get("parties") or [],
        "evraklar": docs,
        "yerel_klasor": str(yerel_kl),
        "drive_klasor": drive_kl,
        "guncellendi": dt.datetime.now().isoformat(timespec="seconds"),
    }
    bilgi_p = yerel_kl / "bilgi.json"
    bilgi_p.write_text(json.dumps(bilgi, ensure_ascii=False, indent=2), encoding="utf-8")
    arsivlenecek_dosyalar.append(bilgi_p)

    # 4. İndeks kontrolü: yalnızca daha önce Drive'a gitmemiş (veya linki eksik) dosyaları yükle
    indeks = indeks_yukle()
    onceki = indeks["kayitlar"].get(anahtar) or {}
    yuklenen = set(onceki.get("yuklenen_dosyalar") or [])
    yuklenen_linkler = dict(onceki.get("yuklenen_linkler") or {})

    if drive_gonder:
        wh, ldir = webhook_bul()
        if wh or (ldir and Path(ldir).exists()):
            for dp in arsivlenecek_dosyalar:
                rel_key = f"{'ekler/' if dp.parent.name == 'ekler' else ''}{dp.name}"
                if rel_key in yuklenen and (rel_key in yuklenen_linkler or rel_key == "bilgi.json" or bool(ldir and not wh)):
                    continue
                alt_kl = f"{drive_kl}/ekler" if dp.parent.name == "ekler" else drive_kl
                res = drive_yukle(dp, alt_kl)
                if res.get("status") == "success":
                    yuklenen.add(rel_key)
                    if res.get("url"):
                        yuklenen_linkler[rel_key] = str(res["url"])

    if yuklenen_linkler and yuklenen_linkler != bilgi.get("drive_linkleri"):
        bilgi["drive_linkleri"] = yuklenen_linkler
        bilgi_p.write_text(json.dumps(bilgi, ensure_ascii=False, indent=2), encoding="utf-8")

    beklenen_keys = {
        f"{'ekler/' if dp.parent.name == 'ekler' else ''}{dp.name}" for dp in arsivlenecek_dosyalar
    }
    drive_tamam = bool(hedef_eyp) and beklenen_keys.issubset(yuklenen)

    satir = {
        "Barkod": barcode,
        "UETS_No": uets_no,
        "Mahkeme": court,
        "Esas_No": esas,
        "Gonderen": bilgi["gonderen"],
        "Konu": bilgi["konu"],
        "Gelis_Tarihi": gelis_str,
        "Teblig_Sayilma_Tarihi": bilgi["teblig_sayilma_tarihi"],
        "Yasal_Son_Gun": bilgi["yasal_son_gun"],
        "Uygulanan_Sure": bilgi["uygulanan_sure"],
        "Muvekkil_Etiketi": bilgi["muvekkil_etiketi"],
        "Davacilar": tf["davacilar"],
        "Davalilar": tf["davalilar"],
        "Vekiller": tf["vekiller"],
        "Diger_Taraflar": tf["diger"],
        "Durusma_Tarihi": " | ".join(durusma_list),
        "Evrak_Sayisi": len(docs),
        "Evrak_Listesi": " | ".join(f"{d.get('name', '')} ({d.get('doc_type', '')})".strip() for d in docs),
        "EYP_Dosyasi": os.path.basename(hedef_eyp) if hedef_eyp else "",
        "Yerel_Klasor": str(yerel_kl),
        "Drive_Klasor": drive_kl,
        "Drive_Tamam": "Evet" if drive_tamam else "Hayır",
        "Notion_URL": bilgi["notion_url"] or onceki.get("satir", {}).get("Notion_URL", ""),
        "TickTick_Gorev_ID": bilgi["ticktick_id"] or onceki.get("satir", {}).get("TickTick_Gorev_ID", ""),
    }
    indeks["kayitlar"][anahtar] = {
        "anahtar": anahtar,
        "barkod": barcode,
        "uets_no": uets_no,
        "eyp_yerel": hedef_eyp,
        "yerel_klasor": str(yerel_kl),
        "drive_klasor": drive_kl,
        "yuklenen_dosyalar": sorted(yuklenen),
        "yuklenen_linkler": yuklenen_linkler,
        "drive_tamam": drive_tamam,
        "satir": satir,
    }
    indeks["kayitlar"][anahtar] = indeks["kayitlar"][anahtar]
    indeks_kaydet(indeks)

    if csv_guncelle:
        master_csv_yaz(drive_gonder=drive_gonder)

    return {
        "tamam": True,
        "anahtar": anahtar,
        "drive_tamam": drive_tamam,
        "yerel_klasor": str(yerel_kl),
        "drive_linkleri": yuklenen_linkler,
    }


def master_csv_yaz(drive_gonder: bool = False) -> Path:
    """Tüm arşivlenmiş tebligatların ayrıntılı UTF-8 BOM CSV kataloğunu yazar (ve Drive'a yükler)."""
    indeks = indeks_yukle()
    kayitlar = [v.get("satir") for v in indeks.get("kayitlar", {}).values() if v.get("satir")]

    def _sirala_anahtar(s):
        g = s.get("Gelis_Tarihi") or ""
        try:
            return dt.datetime.strptime(g[:16], "%d.%m.%Y %H:%M")
        except Exception:
            return dt.datetime.min

    kayitlar.sort(key=_sirala_anahtar, reverse=True)
    csv_p = _csv_yolu()
    with open(csv_p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=_CSV_BASLIKLAR, delimiter=";")
        w.writeheader()
        for r in kayitlar:
            w.writerow({k: r.get(k, "") for k in _CSV_BASLIKLAR})

    if drive_gonder and kayitlar:
        drive_yukle(csv_p, "Tebligatlar")
    return csv_p


def arsiv_100_senkronize_et(csv_path: str | None = None, count: int = 100, eyp_indir_fn=None, drive_gonder: bool = True) -> dict:
    """
    Geçmiş `count` (varsayılan 100) tebligatı CSV'den okur (30 gün sınırı olmadan),
    eksik EYP'leri varsa `eyp_indir_fn(item)` ile indirir, çıkarır, arşivler ve Drive'a eşitler.
    """
    from csv_parser import parse_csv_file
    from eyp_parser import scan_all_eyp_files, parse_eyp_file
    from uets_downloader import eyp_barkod_dizini

    items = parse_csv_file(csv_path, tumunu_al=True)[:count]
    local_cache = eyp_barkod_dizini(
        scan_all_eyp_files(),
        lambda p, extract_files=False: parse_eyp_file(p, extract_files=extract_files, tumunu_al=True),
    )

    islenen = indirilen = drive_yeni = atlanan = 0
    for item in items:
        barcode = item.get("barcode") or ""
        uets_no = item.get("uets_no") or ""
        if arsivde_mevcut_mu(barcode, uets_no, drive_kontrol=drive_gonder):
            atlanan += 1
            continue

        eyp_yol = local_cache.get(barcode) if barcode else None
        if (not eyp_yol or not os.path.exists(eyp_yol)) and eyp_indir_fn is not None:
            eyp_yol = eyp_indir_fn(item)
            if eyp_yol and os.path.exists(eyp_yol):
                indirilen += 1
                if barcode:
                    local_cache[barcode] = eyp_yol

        birlesik = dict(item)
        if eyp_yol and os.path.exists(eyp_yol):
            parsed = parse_eyp_file(eyp_yol, extract_files=True, tumunu_al=True)
            if parsed:
                birlesik.update({
                    "parties": parsed.get("parties") or item.get("parties") or [],
                    "documents": parsed.get("documents") or [],
                    "extracted_paths": parsed.get("extracted_paths") or [],
                    "eyp_path": eyp_yol,
                })

        sonuc = tebligat_arsivle(birlesik, eyp_path=eyp_yol, drive_gonder=drive_gonder, csv_guncelle=False)
        islenen += 1
        if sonuc.get("drive_tamam"):
            drive_yeni += 1

    csv_p = master_csv_yaz(drive_gonder=drive_gonder)
    return {
        "incelenen": len(items),
        "atlanan_tam": atlanan,
        "arsivlenen": islenen,
        "yeni_inen_eyp": indirilen,
        "drive_tamam": drive_yeni,
        "csv": str(csv_p),
    }


def ozet_durum() -> dict:
    indeks = indeks_yukle().get("kayitlar", {})
    wh, ldir = webhook_bul()
    return {
        "toplam": len(indeks),
        "drive_tamam": sum(1 for v in indeks.values() if v.get("drive_tamam")),
        "bekleyen": sum(1 for v in indeks.values() if not v.get("drive_tamam")),
        "csv_yolu": str(_csv_yolu()),
        "webhook_var": bool(wh or ldir),
    }
