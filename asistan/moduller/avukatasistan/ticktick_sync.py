#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TickTick Entegrasyon, Görev Oluşturucu, Ek (Attachment) ve Mükerrer Temizleme Modülü (v8.1)
- Önceden tamamlanmış (status=2) ve yapılmayacak (status=-1) tebligatları otomatik tespit eder ve mükerrer açmaz.
- Mahkeme türüne göre doğru yasal süreyi (İcra/Ceza: 7 gün, Hukuk: 14 gün, İdari: 30 gün) ve hafta sonu kuralını seçer.
- E-posta ile ek yükleme sırasında tarih bozulmalarını (2003/2024 ve 'Son Gün: 26' hatalarını) önler.
- Otomatik sağlık denetimi (audit & heal): Parent'sız görevleri tespit edip bağlar, etiketleri kurala göre düzeltir.
"""

import os
import time
import requests
import json
import re
from datetime import datetime
import gatekeeper as gk
import kimlik
from config import CONFIG, PROJECT_IDS
from utils import normalize_tr, clean_text, determine_list, normalize_tags
from mail_sender import send_task_via_email
from state_manager import get_barcode_state, update_barcode_state

_PROJECT_TASKS_CACHE = {}
_COMPLETED_TASKS_CACHE = None
_LAST_COMPLETED_FETCH = 0

def get_ticktick_headers():
    return {
        "Authorization": f"Bearer {CONFIG['TICKTICK_TOKEN']}",
        "Content-Type": "application/json"
    }

import baglanti


class TickTickOkumaHatasi(baglanti.BaglantiHatasi):
    """TickTick'ten okuma, yeniden denemelere ve bağlantı beklemesine rağmen yapılamadı. Okuma başarısızken liste
    "boş" SAYILMAZ (sayılırsa var olan kart/görev "yok" görünür ve KOPYASI açılır): yazma yapmadan durulur."""


def _yeniden_deneme_beklemeleri():
    return baglanti.kisa_beklemeler()


def tt_oku(url, what="görevler", method="GET", json_body=None, timeout=40):
    """TickTick'ten OKUMA: kısa yeniden denemeler, sonra internet gelene kadar bekleyip AYNI yerden devam.
    200 ya da 404 yanıtını döndürür; başaramazsa TickTickOkumaHatasi (asla sessizce boş liste döndürmez)."""
    return baglanti.oku(method, url, get_ticktick_headers(), json_body=json_body, timeout=timeout,
                        ne=f"TickTick {what}", hata_sinifi=TickTickOkumaHatasi,
                        yetki_mesaji="TickTick erişim anahtarı reddedildi: TICKTICK_TOKEN geçersiz ya da süresi dolmuş")


def _olusturulmus_gorev(payload):
    """Yanıtı kaybolan 'görev oluştur' isteği sunucuda gerçekleşmiş mi? Aynı listede aynı başlık ve (varsa) aynı
    KİMLİK satırıyla görev arar. Bulursa görevi döndürür."""
    pid = payload.get("projectId") or "inbox"
    baslik = (payload.get("title") or "").strip()
    k = kimlik.oku(payload.get("content") or "")
    for t in get_project_tasks_live(pid, force_refresh=True):
        if t.get("status", 0) != 0:
            continue
        tk = kimlik.oku(t.get("content") or "")
        if k and tk == k and (t.get("parentId") or "") == (payload.get("parentId") or ""):
            return t
        if not k and (t.get("title") or "").strip() == baslik and (t.get("parentId") or "") == (payload.get("parentId") or ""):
            return t
    return None


def tt_post(url, payload, what="görev", timeout=12):
    """TickTick'e POST atar; 200 dışındaki yanıtları SESSİZCE yutmaz (eskiden görev açılamayınca hiçbir iz kalmıyordu).
    401/403: token geçersiz/süresi dolmuş. 400: tarih biçimi, proje kimliği vb. Döner: dict (başarılı) ya da None."""
    # Bağlantı koparsa bekleyip devam eder. OLUŞTURMA isteğinin yanıtı kaybolursa önce "oluşmuş mu?" bakılır:
    # oluşmuşsa o görev döner (kopya açılmaz). Güncelleme (url'de görev kimliği var) güvenle tekrar gönderilir.
    olusturma = url.rstrip("/").endswith("/task") and not payload.get("id")
    if olusturma:
        # SON SAVUNMA HATTI: aynı kimlikli görev daha önce tamamlanmış ya da "yapılmayacak" yapılmışsa YENİDEN AÇILMAZ
        # (hangi yoldan gelirse gelsin: UETS, UYAP listesi, duruşma, elle aktarma).
        kapali = kapali_kopya_bul(payload)
        if kapali:
            lbl = "yapılmayacak" if kapali.get("status") == -1 else "tamamlanmış"
            print(f"   🛡️ Aynı görev daha önce {lbl} olarak kapatılmış; kopyası açılmadı: {(payload.get('title') or '')[:70]}")
            return kapali
    resp, var = baglanti.yaz("POST", url, get_ticktick_headers(), json_body=payload, timeout=timeout, ne=f"TickTick {what}",
                             olusturma=olusturma, dogrula=(lambda: _olusturulmus_gorev(payload)) if olusturma else None,
                             anahtar=(payload.get("title") or payload.get("id") or "")[:120])
    if var is not None:
        return var
    if resp is None:
        print(f"⚠️ TickTick {what} gönderilemedi (bağlantı); bir sonraki çalışmada yeniden denenecek.")
        return None
    if resp.status_code == 200:
        try:
            return resp.json() if resp.content else {}
        except ValueError:
            return {}
    body = (resp.text or "")[:300].replace("\n", " ")
    if resp.status_code in (401, 403):
        print(f"❌ TickTick {what} REDDEDİLDİ ({resp.status_code}): erişim anahtarı (TICKTICK_TOKEN) geçersiz ya da süresi dolmuş. "
              f"TickTick > Ayarlar > Hesap > API Token'dan yenisini alıp .env dosyasına yazın.")
    else:
        print(f"❌ TickTick {what} açılamadı/güncellenemedi: HTTP {resp.status_code} {body}")
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ticktick_hatalar.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{what}\t{resp.status_code}\t{payload.get('title', payload.get('id', ''))}\t{body}\n")
    except Exception:
        pass
    return None

_TUM_GOREVLER = None
_TUM_GOREVLER_ZAMAN = 0
SON_KART_YENI = False   # find_or_create_parent_task son çağrıda YENİ kart mı açtı (yoksa var olanı mı buldu)


def tum_aktif_gorevler(force=False):
    """TÜM listelerdeki aktif görevler (yalnızca PROJECT_IDS'teki listeler değil: kullanıcı görevi başka
    bir listeye taşırsa da bulunur). 60 sn önbellek. Her görevde _pid alanı vardır."""
    global _TUM_GOREVLER, _TUM_GOREVLER_ZAMAN
    if not force and _TUM_GOREVLER is not None and time.time() - _TUM_GOREVLER_ZAMAN < 300:
        return _TUM_GOREVLER
    pids = []
    r = tt_oku(f"{CONFIG['TICKTICK_API_BASE']}/project", what="liste adları", timeout=20)
    if r.status_code == 200:
        pids = [p["id"] for p in r.json() if not p.get("closed")]
    for pid in list(PROJECT_IDS.values()) + ["inbox"]:
        if pid and pid not in pids:
            pids.append(pid)
    gorevler, gorulen = [], set()
    for pid in pids:
        for t in get_project_tasks_live(pid, force_refresh=force):
            if t.get("id") in gorulen:
                continue
            gorulen.add(t.get("id"))
            t["_pid"] = t.get("projectId") or pid
            gorevler.append(t)
    _TUM_GOREVLER, _TUM_GOREVLER_ZAMAN = gorevler, time.time()
    return gorevler


def gorev_getir(project_id, task_id):
    """Tek görevi kimliğiyle getirir (başlık ya da liste değişse de). Yoksa None."""
    if not (project_id and task_id) or str(task_id).startswith("pending"):
        return None
    try:
        r = requests.get(f"{CONFIG['TICKTICK_API_BASE']}/project/{project_id}/task/{task_id}", headers=get_ticktick_headers(), timeout=8)
        if r.status_code == 200 and r.content:
            return r.json()
    except Exception:
        pass
    return None


def etiket_birlestir(mevcut, sistem):
    """Kullanıcının elle eklediği etiketleri KORUR, sistemin zorunlu etiketlerini ekler."""
    sonuc = list(mevcut or [])
    for e in sistem or []:
        if e not in sonuc:
            sonuc.append(e)
    return sonuc


def kimlige_gore_bul(tur, barkod="", esas="", mahkeme="", uets_no="", durusma=""):
    """Aktif görevler arasında KİMLİK satırına (yoksa nottaki barkoda) göre arar; başlığa BAKMAZ."""
    mahkeme_t = clean_text(mahkeme) if mahkeme else ""
    for t in tum_aktif_gorevler():
        icerik = t.get("content") or ""
        k = kimlik.oku(icerik)
        if barkod:
            if (k and k.get("tur") == tur and k.get("barkod") == barkod) or (not k and tur == "TEBLİGAT" and extract_barcode_from_text(icerik) == barkod):
                return t
            continue
        if uets_no:
            if k.get("uets_no") == uets_no:
                return t
            continue
        if not k or k.get("tur") != tur or not esas or k.get("esas") != esas:
            continue
        if durusma:
            gun = durusma.replace(".", "/").strip()[:10]
            if not (k.get("durusma") or "").replace(".", "/").startswith(gun):
                continue
        if mahkeme_t and k.get("mahkeme") and clean_text(k["mahkeme"]) != mahkeme_t:
            continue
        return t
    return None


def _yerel_gun(iso):
    """TickTick tarih alanı ("2026-12-10T11:25:00+0300" ya da "+0000") -> Türkiye günü "2026-12-10"."""
    if not iso:
        return ""
    try:
        from config import TZ_TURKEY
        dt = datetime.strptime(iso[:24].replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z")
        return dt.astimezone(TZ_TURKEY).strftime("%Y-%m-%d")
    except ValueError:
        return iso[:10]


def _gun_anahtari(tarih):
    """'10/12/2026' ya da '10.12.2026' -> '2026-12-10'"""
    m = re.match(r"\s*(\d{1,2})[./](\d{1,2})[./](\d{4})", tarih or "")
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else ""


def durusma_gorevi_mi(t):
    k = kimlik.oku(t.get("content") or "")
    if k:
        return k.get("tur") == "DURUŞMA"
    ti = (t.get("title") or "")
    tags = [x.lower() for x in (t.get("tags") or [])]
    return "DURUŞMA" in ti.upper() or "DURUSMA" in ti.upper() or "⚖️" in ti or "duruşma" in tags or "durusma" in tags


def durusma_mukerrerlerini_birlestir(gorevler=None):
    """Aynı esas + aynı GÜN için birden çok AKTİF duruşma görevi varsa birleştirir.
    Kalan: alt görevi olan, yoksa EN ESKİ görev (kullanıcının asıl görevi; başlığı, notları, etiketleri korunur).
    Kalan göreve kimlik satırı eklenir; kopyaların farklı not satırları ve etiketleri taşınır; kopya silinir.
    Alt görevi olan kopya silinmez. Döner: (birlesen_grup, silinen)."""
    gorevler = gorevler if gorevler is not None else tum_aktif_gorevler(force=True)
    gruplar = {}
    for t in gorevler:
        if t.get("status", 0) != 0 or not durusma_gorevi_mi(t):
            continue
        k = kimlik.oku(t.get("content") or "")
        esas = k.get("esas") or extract_esas_from_text(t.get("content") or "") or extract_esas_from_text(t.get("title") or "")
        gun = _gun_anahtari(k.get("durusma", "")) or _yerel_gun(t.get("dueDate"))
        if esas and gun:
            gruplar.setdefault((esas, gun), []).append(t)
    birlesen = silinen = 0
    for (esas, gun), liste in gruplar.items():
        if len(liste) < 2:
            continue
        liste.sort(key=lambda x: (0 if x.get("childIds") else 1, x.get("createdTime") or "9999"))
        ana, kopyalar = liste[0], liste[1:]
        icerik = ana.get("content") or ""
        etiketler = list(ana.get("tags") or [])
        kimlik_s = next((kimlik.oku(x.get("content") or "") for x in liste if kimlik.var_mi(x.get("content") or "")), None)
        mevcut = {l.strip() for l in icerik.splitlines() if l.strip()}
        ek = []
        for c in kopyalar:
            for tg in c.get("tags") or []:
                if tg not in etiketler:
                    etiketler.append(tg)
            for l in (c.get("content") or "").splitlines():
                l2 = l.strip()
                if l2 and l2 not in mevcut and not kimlik.var_mi(l2) and not l2.startswith(("⚖️ **DURUŞMA BİLGİSİ", "- **Merci:**",
                        "- **Dosya:**", "- **Duruşma Tarihi:**", "- **Duruşma Saati:**", "### DURUŞMA NOTLARI")):
                    ek.append(l2)
                    mevcut.add(l2)
        if kimlik_s and not kimlik.var_mi(icerik):
            icerik = kimlik.ekle(icerik, kimlik.satir("DURUŞMA", mahkeme=kimlik_s.get("mahkeme", ""), esas=esas,
                                                      durusma=kimlik_s.get("durusma", "")))
        elif not kimlik.var_mi(icerik):
            icerik = kimlik.ekle(icerik, kimlik.satir("DURUŞMA", esas=esas, durusma=gun))
        if ek:
            icerik += "\n\n📌 **BİRLEŞTİRİLEN NOTLAR (mükerrer duruşma görevinden):**\n" + "\n".join(ek)
        tt_post(f"{CONFIG['TICKTICK_API_BASE']}/task/{ana['id']}",
                {"id": ana["id"], "projectId": ana.get("projectId"), "content": icerik, "tags": etiketler,
                 **({"items": ana["items"]} if ana.get("items") else {})}, what="duruşma birleştirme")
        for c in kopyalar:
            if c.get("childIds"):
                print(f"   🛡️ Mükerrer duruşma silinmedi (alt görevleri var): {(c.get('title') or '')[:60]}")
                continue
            try:
                r = requests.delete(f"{CONFIG['TICKTICK_API_BASE']}/project/{c.get('projectId')}/task/{c['id']}",
                                    headers=get_ticktick_headers(), timeout=8)
                if r.status_code == 200:
                    silinen += 1
            except Exception as e:
                print(f"   ⚠️ Silinemedi ({c['id']}): {e}")
        birlesen += 1
        print(f"   🔗 Duruşma birleştirildi: {esas} {gun} -> \"{(ana.get('title') or '')[:50]}\" ({len(kopyalar)} kopya)")
    global _TUM_GOREVLER
    _TUM_GOREVLER = None
    return birlesen, silinen


def gercek_ek_var(task, barcode=None):
    """Görevde GERÇEKTEN dosya eki var mı? Tek kural, her yerde aynı (indirici + senkronizasyon).
    Eskiden notta "EKLİ EVRAKLAR" / "Cihazdaki Dosya Yolu" yazısı ya da durum dosyasındaki has_eyp
    "ek var" sayılıyordu: dosyası hiç yüklenmemiş görevler her çalışmada "eki eksik" diye işaretlenip
    senkronizasyonda "zaten mevcut" denerek HİÇ eklenmiyordu.
    - TickTick eki notta ![file](...) olarak görünür -> var.
    - Ekler son 24 saatte e-postayla gönderildiyse TickTick'in işlemesi beklenir -> var (yeniden gönderilmez)."""
    if "![file]" in ((task or {}).get("content") or ""):
        return True
    st = get_barcode_state(barcode) if barcode else None
    try:
        return time.time() - float((st or {}).get("ek_gonderildi") or 0) < 24 * 3600
    except (TypeError, ValueError):
        return False

def get_project_tasks_live(project_id, force_refresh=False):
    """Belirli bir projedeki aktif görevleri çeker ve önbelleğe alır."""
    global _PROJECT_TASKS_CACHE
    if not force_refresh and project_id in _PROJECT_TASKS_CACHE:
        return _PROJECT_TASKS_CACHE[project_id]
        
    # Okunamazsa TickTickOkumaHatasi: eskiden [] dönüyordu ve liste BOŞ sanılıp kartların kopyası açılabiliyordu.
    url = f"{CONFIG['TICKTICK_API_BASE']}/project/{project_id}/data"
    resp = tt_oku(url, what=f"liste görevleri ({project_id})")
    if resp.status_code == 404:
        print(f"⚠️ TickTick listesi bulunamadı (silinmiş/arşivlenmiş?): {project_id}")
        tasks = []
    else:
        tasks = (resp.json() or {}).get("tasks", []) if resp.content else []
    _PROJECT_TASKS_CACHE[project_id] = tasks
    return tasks

_KAPALI_FILTRE = None
_KAPALI_FILTRE_ZAMAN = 0


class _FiltreKesildi(Exception):
    """Filtre isteği sınır/bağlantı yüzünden yapılamadı: bölerek çekme durdurulur (yüzlerce istek gönderilmez)."""


def _filtre_istek(govde, kes=False):
    """POST /task/filter (TickTick Open API): status 2 = tamamlandı, -1 = yapılmayacak. Desteklenmiyorsa [].
    kes=True: okunamazsa _FiltreKesildi fırlatılır (bölerek çekmede kalan istekler atlanır)."""
    try:
        r = tt_oku(f"{CONFIG['TICKTICK_API_BASE']}/task/filter", what="kapalı görevler (filtre)", method="POST",
                   json_body=govde, timeout=60)
        if r.status_code == 200 and r.content:
            v = r.json()
            return v if isinstance(v, list) else (v.get("tasks") or v.get("result") or [])
    except Exception as e:  # noqa: BLE001  — filtre uç noktası yoksa eski davranış (yalnız /task/completed)
        print(f"   ⚠️ TickTick kapalı görev filtresi okunamadı: {str(e)[:120]}")
        if kes:
            raise _FiltreKesildi(str(e)) from e
    return []


def _filtre_onbellek_yolu():
    d = os.environ.get("UYAP_VERI_DIZINI") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "veri")
    return os.path.join(d, "ticktick_kapali_onbellek.json")


def kapali_gorevler_filtre(force=False):
    """Tamamlanan ve YAPILMAYACAK görevlerin tamamı (tüm listeler). Yanıt 200 kayıtla sınırlıysa liste liste,
    gerekirse yıl yıl bölünerek çekilir.
    v4.9.3: 30 dk'lık önbellek artık DİSKTE ve tüm süreçlerce paylaşılır (UETS, TickTick düzeni, otokontrol aynı
    listeyi ayrı ayrı çekip TickTick'i HTTP 429'a sokuyordu). Bölerek çekmede bir istek bile sınıra takılırsa
    kalanlar atlanır, eldeki kısmi liste kullanılır (mükerrer kontrolü aktif görevlerle yine yapılır)."""
    global _KAPALI_FILTRE, _KAPALI_FILTRE_ZAMAN
    if not force and _KAPALI_FILTRE is not None and time.time() - _KAPALI_FILTRE_ZAMAN < 600:
        return _KAPALI_FILTRE
    if not force:
        try:
            with open(_filtre_onbellek_yolu(), encoding="utf-8") as f:
                ob = json.load(f)
            if time.time() - float(ob.get("zaman") or 0) < 1800 and isinstance(ob.get("gorevler"), list):
                _KAPALI_FILTRE, _KAPALI_FILTRE_ZAMAN = ob["gorevler"], float(ob["zaman"])
                return _KAPALI_FILTRE
        except (OSError, ValueError, TypeError):
            pass
    sonuc, gorulen = [], set()

    def ekle(lst):
        for t in lst or []:
            if t.get("id") and t["id"] not in gorulen and t.get("status") in (2, -1):
                gorulen.add(t["id"])
                sonuc.append(t)

    tam = True
    try:
        ilk = _filtre_istek({"status": [2, -1]}, kes=True)
        ekle(ilk)
        if len(ilk) >= 190:
            pids = []
            try:
                r = tt_oku(f"{CONFIG['TICKTICK_API_BASE']}/project", what="liste adları", timeout=20)
                pids = [p["id"] for p in (r.json() or []) if r.status_code == 200]
            except Exception:  # noqa: BLE001
                pass
            for pid in pids + ["inbox"]:
                for durum in (2, -1):
                    lst = _filtre_istek({"projectIds": [pid], "status": [durum]}, kes=True)
                    ekle(lst)
                    if len(lst) >= 190:
                        yil = datetime.now().year
                        for y in range(yil, yil - 8, -1):
                            ekle(_filtre_istek({"projectIds": [pid], "status": [durum],
                                                "startDate": f"{y}-01-01T00:00:00.000+0000",
                                                "endDate": f"{y + 1}-01-01T00:00:00.000+0000"}, kes=True))
    except _FiltreKesildi:
        tam = False
        print(f"   ↪️ Kapalı görev listesi kısmi alındı ({len(sonuc)} görev); kalan istekler sonraki tura bırakıldı.", flush=True)
    _KAPALI_FILTRE, _KAPALI_FILTRE_ZAMAN = sonuc, time.time()
    if tam:
        try:
            yol = _filtre_onbellek_yolu()
            os.makedirs(os.path.dirname(yol), exist_ok=True)
            gecici = yol + f".{os.getpid()}.tmp"
            with open(gecici, "w", encoding="utf-8") as f:
                json.dump({"zaman": _KAPALI_FILTRE_ZAMAN, "gorevler": sonuc}, f, ensure_ascii=False)
            os.replace(gecici, yol)
        except OSError:
            pass
    return sonuc


def _kimlik_anahtari(k):
    """Aynı tebligat/duruşma/dosyayı gösteren görevler için ortak anahtar (mükerrer tespiti)."""
    tur = (k or {}).get("tur") or ""
    if not tur:
        return None
    if k.get("barkod"):
        return (tur, "B", k["barkod"])
    if k.get("uets_no"):
        return (tur, "U", k["uets_no"])
    esas = k.get("esas") or ""
    mah = clean_text(k.get("mahkeme") or "")
    if tur == "DURUŞMA" and esas:
        return (tur, esas, mah, (k.get("durusma") or "").replace(".", "/")[:10])
    if tur == "EVRAK" and esas and k.get("konu"):
        return (tur, esas, mah, clean_text(k["konu"]))
    if tur == "DOSYA":
        if esas:
            return (tur, esas, mah)
        if k.get("konu"):
            return (tur, "KONU", clean_text(k["konu"]))
    return None


def gorev_anahtarlari(t_or_content, baslik=""):
    """Bir görevin (ya da açılacak görev notunun) BAŞLIKTAN BAĞIMSIZ tüm eşleşme anahtarları.

    v4.10.0: Eskiden yalnız kimlik satırına bakılıyordu. Kullanıcı notu düzenleyip kimlik satırını sildiyse ya da
    görev kimlik düzeninden önce açılmışsa, tamamlanmış/yapılmayacak kopyası TANINMIYOR ve aynı tebligat için yeni
    görev açılıyordu. Artık şu anahtarların HERHANGİ BİRİ tutarsa aynı iş sayılır:
      1. kimlik satırı anahtarı (_kimlik_anahtari)
      2. ("BARKOD", barkod): başlıkta ya da notta geçen UETS/PTT barkodu (tebligat ve EK alt görevi aynı barkodu
         taşır; bu yüzden tür ayrımı yapılmaz — barkod tek başına benzersizdir)
      3. ("UETSNO", no)
    EN: title-independent match keys; any shared key means the same piece of work."""
    if isinstance(t_or_content, dict):
        # Kontrol listeli (CHECKLIST) görevlerde TickTick notu "desc" alanında tutar: ikisi de okunur
        content = "\n".join(x for x in (t_or_content.get("content"), t_or_content.get("desc")) if x)
        baslik = t_or_content.get("title") or ""
    else:
        content = t_or_content or ""
    k = kimlik.oku(content)
    out = set()
    a = _kimlik_anahtari(k)
    if a:
        out.add(a)
    barkod = (k or {}).get("barkod") or extract_barcode_from_text(content) or extract_barcode_from_text(baslik)
    if barkod and len(barkod) >= 11:
        out.add(("BARKOD", barkod))
    if (k or {}).get("uets_no"):
        out.add(("UETSNO", k["uets_no"]))
    return out


def _ayni_is_mi(a1, t2):
    """a1: açılacak görevin anahtar kümesi; t2: mevcut görev. Tür uyuşmazlığı (EK vs TEBLİGAT) eşleşme sayılmaz."""
    a2 = gorev_anahtarlari(t2)
    if not (a1 & a2):
        return False
    tur1 = next((x[0] for x in a1 if x[0] in kimlik.TURLER), None)
    tur2 = next((x[0] for x in a2 if x[0] in kimlik.TURLER), None)
    if tur1 and tur2 and tur1 != tur2:
        return False
    if tur1 and not tur2:
        # Kimliksiz eski görev: EK alt görevleri "📎" ile başlar
        baslik = (t2.get("title") or "")
        if (tur1 == "EK") != baslik.lstrip().startswith("📎"):
            return False
    return True


def ayni_kimlikli_aktif(content):
    """Tüm listelerdeki aktif görevlerde aynı işi gösteren görev (kimlik ya da barkod; başlıktan bağımsız)."""
    anahtarlar = gorev_anahtarlari(content or "")
    if not anahtarlar:
        return None
    for t in tum_aktif_gorevler():
        if _ayni_is_mi(anahtarlar, t):
            return t
    return None


TOPLU_EVRAK_KONU = "UYAP evrakları"


def _evrak_kalemi(tur, tarih, aciklama=""):
    """Toplu görevdeki kontrol listesi satırı: "[YYYY-AA-GG] Tür — açıklama". Başı (tarih+tür) kimliktir."""
    bas = f"[{str(tarih or '')[:10]}] {(tur or 'Evrak').strip()}"
    return bas, (bas + (f" — {aciklama.strip()[:140]}" if aciklama and aciklama.strip() else ""))[:250]


def uyap_evrak_gorevi(birim, dosya_no, tur, aciklama="", tarih="", son_gun_iso="", oncelik=3, etiketler=None, detay=""):
    """UYAP'a düşen evrak için görev — v4.10.0: EVRAK BAŞINA GÖREV AÇILMAZ.

    Her dosya için tek bir "📥 UYAP evrakları - <mahkeme> - <esas> Esas" toplu görevi tutulur (dosya kartının alt
    görevi, kimlik: EVRAK · konu "UYAP evrakları"); her evrak bu görevin KONTROL LİSTESİNE bir satır olarak eklenir.
    Neden: 23.11.2026'da tek dosyada 2020'den beri gelen 165 evrakın her biri için ayrı görev ve bugünden
    hesaplanmış sahte son gün açılmıştı. Kurallar:
      * Aynı evrak (tarih+tür) aktif toplu görevde, tamamlanmış/yapılmayacak toplu görevlerde ya da eski evrak-başı
        görevlerde (aktif/tamamlanan/yapılmayacak) zaten varsa hiçbir şey eklenmez (başlıktan bağımsız).
      * Toplu görev tamamlanmışsa yeni evrak için yeni toplu görev açılır (eskiler tekrar listelenmez).
      * Son gün yalnız süreli ve yeni evrakta (entegrasyon._yasal_son_gun_iso) yazılır; daha erkense öne çekilir.
    EN: one aggregate task per case with a checklist item per document; never one task per document."""
    bas_anahtar, kalem = _evrak_kalemi(tur, tarih, aciklama)
    # 1) Eski düzende (v4.6–v4.9) açılmış evrak-başı görev varsa yeni kayıt yok
    eski = kimlik.satir("EVRAK", mahkeme=birim, esas=dosya_no, konu=f"{(tur or 'Evrak').strip()} {str(tarih or '')[:10]}".strip())
    var = ayni_kimlikli_aktif(eski) or kapali_kopya_bul({"content": eski})
    if var:
        return {"ok": True, "gorev": var, "mevcut": True}
    kim = kimlik.satir("EVRAK", mahkeme=birim, esas=dosya_no, konu=TOPLU_EVRAK_KONU)
    anahtar = _kimlik_anahtari(kimlik.oku(kim))
    katla = lambda x: clean_text(x or "")  # noqa: E731
    # 2) Kapalı toplu görevlerde zaten listelenmiş mi?
    try:
        kapali = get_completed_tasks_live()
    except Exception:  # noqa: BLE001
        kapali = []
    for t in kapali:
        if _kimlik_anahtari(kimlik.oku((t.get("content") or "") + "\n" + (t.get("desc") or ""))) == anahtar and \
                any(katla(i.get("title", "")).startswith(katla(bas_anahtar)) for i in (t.get("items") or [])):
            return {"ok": True, "gorev": t, "mevcut": True}
    # 3) Aktif toplu görev varsa kontrol listesine ekle
    aktif = ayni_kimlikli_aktif(kim)
    if aktif:
        tam = gorev_getir(aktif.get("projectId"), aktif["id"]) or aktif
        kalemler = list(tam.get("items") or [])
        if any(katla(i.get("title", "")).startswith(katla(bas_anahtar)) for i in kalemler):
            return {"ok": True, "gorev": tam, "mevcut": True}
        kalemler.append({"title": kalem, "status": 0})
        payload = {"id": tam["id"], "projectId": tam.get("projectId"), "items": kalemler,
                   "title": f"📥 UYAP evrakları ({len(kalemler)}) - {birim} - {dosya_no} Esas"[:250]}
        if son_gun_iso:
            yeni_due = son_gun_iso if "T" in son_gun_iso else f"{son_gun_iso}T17:00:00+0300"
            if not tam.get("dueDate") or yeni_due[:10] < str(tam.get("dueDate"))[:10]:
                payload.update({"dueDate": yeni_due, "isAllDay": False})
        g = tt_post(f"{CONFIG['TICKTICK_API_BASE']}/task/{tam['id']}", payload, what="UYAP evrak listesi")
        return {"ok": bool(g), "gorev": g or tam, "mevcut": False, "eklendi": kalem}
    # 4) Yeni toplu görev
    liste = determine_list(birim)
    pid = PROJECT_IDS.get(liste) or PROJECT_IDS.get("Inbox") or "inbox"
    kart, kart_pid = find_or_create_parent_task(birim, dosya_no, pid)
    payload = {"title": f"📥 UYAP evrakları (1) - {birim} - {dosya_no} Esas"[:250],
               "projectId": kart_pid or pid,
               "desc": kim + "\n\nBu dosyaya UYAP'tan düşen evraklar aşağıdaki listede. Evrak başına ayrı görev açılmaz.\n\n"
                          + (detay or aciklama or "").strip(),
               "items": [{"title": kalem, "status": 0}], "kind": "CHECKLIST",
               "priority": int(oncelik or 0), "tags": list(etiketler or ["uyap"]), "timeZone": "Europe/Istanbul"}
    if kart:
        payload["parentId"] = kart
    if son_gun_iso:
        payload["dueDate"] = son_gun_iso if "T" in son_gun_iso else f"{son_gun_iso}T17:00:00+0300"
        payload["isAllDay"] = False
    g = tt_post(f"{CONFIG['TICKTICK_API_BASE']}/task", payload, what="UYAP evrak listesi")
    return {"ok": bool(g), "gorev": g, "mevcut": False, "eklendi": kalem}


def kapali_kopya_bul(payload):
    """Açılmak üzere olan görevin TAMAMLANMIŞ ya da YAPILMAYACAK bir kopyası var mı (kimlik satırıyla)? Varsa döndürür."""
    anahtarlar = gorev_anahtarlari((payload or {}).get("content") or "", (payload or {}).get("title") or "")
    if not anahtarlar:
        return None
    try:
        kapali = get_completed_tasks_live()
    except Exception:  # noqa: BLE001
        return None
    for t in kapali:
        if _ayni_is_mi(anahtarlar, t):
            return t
    return None


def get_completed_tasks_live(force_refresh=False):
    """TickTick'teki yakın zamanda tamamlanmış veya kapatılmış görevleri çeker."""
    global _COMPLETED_TASKS_CACHE, _LAST_COMPLETED_FETCH
    now = time.time()
    # v4.9.3: 60 sn → 10 dk. UETS her tebligatta bu listeyi yeniden çekiyordu; TickTick HTTP 429 verip
    # tebligat aktarımı saatlerce takılıyordu.
    if not force_refresh and _COMPLETED_TASKS_CACHE is not None and (now - _LAST_COMPLETED_FETCH < 600):
        return _COMPLETED_TASKS_CACHE

    # Tamamlanmış görevler, kapatılmış tebligat/kartların YENİDEN açılmasını önler: okunamazsa durulur.
    url = f"{CONFIG['TICKTICK_API_BASE']}/task/completed"
    resp = tt_oku(url, what="tamamlanmış görevler", method="POST", json_body={})
    tasks = resp.json() if resp.status_code == 200 and resp.content else []
    if not isinstance(tasks, list):
        tasks = []
    # "Yapılmayacak" (status -1) görevler /task/completed yanıtında YOK: filtre uç noktasıyla eklenir. Mükerrer
    # kontrolü böylece aktif + tamamlanan + yapılmayacak görevlerin TAMAMINA bakar (kullanıcı şartı).
    gorulen = {t.get("id") for t in tasks}
    for t in kapali_gorevler_filtre(force=force_refresh):
        if t.get("id") not in gorulen:
            gorulen.add(t.get("id"))
            tasks.append(t)
    _COMPLETED_TASKS_CACHE = tasks
    _LAST_COMPLETED_FETCH = now
    return tasks

def extract_barcode_from_text(text):
    """
    Metin içerisinden gerçek UETS barkod numarasını (11-15 haneli, genellikle 500 ile başlayan) çeker.
    Notion linklerindeki rastgele sayıları barkod olarak almaz!
    """
    if not text:
        return None
        
    # 1. Öncelik: Açıkça "Barkod: `...`" veya "Barkod: 500..." formatında yazılanlar
    m1 = re.search(r"(?:Barkod|barkod)[^\d]*(\d{11,15})", text)
    if m1:
        return m1.group(1)
        
    # 2. Öncelik: UETS 500 ile başlayan 13 haneli PTT barkodu
    m2 = re.search(r"\b(500\d{10})\b", text)
    if m2:
        return m2.group(1)
        
    # 3. Öncelik: URL dışındaki bağımsız 11-15 haneli sayılar
    clean_lines = []
    for line in text.splitlines():
        if "notion.com" in line.lower() or "http://" in line or "https://" in line:
            continue
        clean_lines.append(line)
    clean_str = " ".join(clean_lines)
    m3 = re.search(r"`?(\d{11,15})`?", clean_str)
    if m3:
        return m3.group(1)
        
    return None

def extract_esas_from_text(text):
    """Metin içinden Yıl/Sayı formatında esas numarasını çeker."""
    if not text:
        return None
    m = re.search(r"\[(\d{4}/\d+)\]", text) or re.search(r"\b(\d{4}/\d+)\b", text)
    return m.group(1) if m else None

def is_case_card(task):
    """Görevin duruşma veya tebligat değil, bir 'Ana Dava Dosyası Kartı' olup olmadığını doğrular."""
    t = (task.get("title") or "").upper()
    return not any(k in t for k in ["#DURUŞMA", "#TEBLİGAT", "#KEŞİF", "#SATIŞ", "DURUŞMA", "TEBLİGAT", "📨"])

def get_related_court_projects(court):
    c = normalize_tr(court)
    if "ceza" in c:
        return ["AsliyeCezaMahkemesi", "AğırCezaMahkemesi", "BAM-CezaDairesi", "Yargıtay-CezaDairesi", "ÇocukMahkemesi"]
    if any(k in c for k in ["idare", "vergi", "danıştay", "bim"]):
        return ["İdareMahkemesi", "VergiMahkemesi", "BİM_İdareDosyaları", "DanıştayDosyaları"]
    return ["AsliyeHukukMahkemesi", "AsliyeTicaretMahkemesi", "İşMahkemesi", "SulhHukukMahkemesi", "AileMahkemesi", "BAM_HukukDairesi", "Yargıtay-HukukDairesi"]

def _kart_zenginlestir(kart, court, esas_no, project_id, client_tag="", notion_url="", parties=None, konu="", konu_kaynak="Notion"):
    """Mevcut Ana Dava Kartında müvekkil etiketi, Notion linki, taraf bilgisi veya konu eksikse tamamlar."""
    if not kart or not kart.get("id"):
        return
    if not (client_tag or notion_url or parties or konu):
        return
    icerik = kart.get("content") or ""
    yeni_icerik = icerik
    raw_tag = client_tag.replace("#", "").strip() if client_tag else ""
    is_cmk_parent = raw_tag.startswith("cmk_") or "cmk" in raw_tag.lower() or any("cmk" in tg.lower() for tg in (kart.get("tags") or []))
    beklenen_tags = [tg for tg in normalize_tags([raw_tag] if raw_tag else [], is_cmk=is_cmk_parent) if tg != "uets"]
    mevcut_tags = list(kart.get("tags") or [])
    yeni_tags = [tg for tg in normalize_tags(etiket_birlestir(mevcut_tags, beklenen_tags), is_cmk=is_cmk_parent) if tg != "uets"]

    if not kimlik.var_mi(yeni_icerik):
        yeni_icerik = kimlik.ekle(yeni_icerik, kimlik.satir("DOSYA", mahkeme=court, esas=esas_no))
    if raw_tag and f"#{raw_tag}" not in yeni_icerik:
        yeni_icerik = yeni_icerik.rstrip() + f"\n👤 **Müvekkil:** #{raw_tag}"
    if notion_url and "notion." not in yeni_icerik.lower():
        yeni_icerik = yeni_icerik.rstrip() + f"\n🔗 **Notion Dosyası:** {notion_url}"
    if konu:
        try:
            import gorev_format
            if gorev_format.konu_oku(yeni_icerik) != konu.strip():
                yeni_icerik = gorev_format.konu_blogu(yeni_icerik, konu, konu_kaynak)
        except Exception:
            pass
    if parties and "TARAFLAR:" not in yeni_icerik:
        taraf_satirlari = ["", "👥 **TARAFLAR:**"] + [f"- **{p.get('rol', '')}:** {p.get('adi', '')}" for p in parties if p.get("adi")]
        if len(taraf_satirlari) > 2:
            yeni_icerik = yeni_icerik.rstrip() + "\n" + "\n".join(taraf_satirlari)

    degisti_icerik = yeni_icerik != icerik
    degisti_tag = sorted(yeni_tags) != sorted(mevcut_tags)
    if degisti_icerik or degisti_tag:
        update_task_details(
            kart["id"],
            kart.get("projectId") or project_id,
            None,
            tags=yeni_tags if degisti_tag else None,
            content=yeni_icerik if degisti_icerik else None,
        )


def find_or_create_parent_task(court, esas_no, project_id, client_tag="", notion_url="", konu="", konu_kaynak="Notion", parties=None):
    """
    Mahkeme ve esas no için Ana Dava Kartını bulur; yoksa otomatik açar.
    Var olan kartta müvekkil etiketi, Notion linki, konu veya taraf bilgisi eksikse tamamlar.
    Daima (parent_id, actual_project_id) çifti döndürür ki TickTick içinde subtask ile parent aynı projede olsun.
    """
    global SON_KART_YENI
    SON_KART_YENI = False
    # 0. Tüm listelerde KİMLİK satırıyla ara (kullanıcı kartı yeniden adlandırsa ya da başka listeye taşısa da bulunur)
    try:
        t0 = kimlige_gore_bul("DOSYA", esas=esas_no, mahkeme=court)
        if t0:
            actual_pid = t0.get("_pid") or t0.get("projectId") or project_id
            _kart_zenginlestir(t0, court, esas_no, actual_pid, client_tag=client_tag, notion_url=notion_url,
                               parties=parties, konu=konu, konu_kaynak=konu_kaynak)
            return t0["id"], actual_pid
    except Exception:  # noqa: BLE001
        pass
    # 1. Mevcut projede ara (okunamazsa TickTickOkumaHatasi: kart "yok" sanılıp kopyası AÇILMAZ)
    tasks = get_project_tasks_live(project_id)
    for t in tasks:
        if is_case_card(t) and esas_no in (t.get("title") or ""):
            _kart_zenginlestir(t, court, esas_no, project_id, client_tag=client_tag, notion_url=notion_url,
                               parties=parties, konu=konu, konu_kaynak=konu_kaynak)
            return t["id"], project_id
            
    # 2. İlgili diğer mahkeme listelerinde ara
    for rel_name in get_related_court_projects(court):
        r_pid = PROJECT_IDS.get(rel_name)
        if not r_pid or r_pid == project_id or r_pid == "inbox":
            continue
        r_tasks = get_project_tasks_live(r_pid)
        for t in r_tasks:
            if is_case_card(t) and esas_no in (t.get("title") or ""):
                # Parent bu projede! Alt görev de bu projede olmalı
                _kart_zenginlestir(t, court, esas_no, r_pid, client_tag=client_tag, notion_url=notion_url,
                                   parties=parties, konu=konu, konu_kaynak=konu_kaynak)
                return t["id"], r_pid
                
    # 3. Bulunamadıysa yeni Ana Dava Dosyası Kartı oluştur
    raw_tag = client_tag.replace("#", "").strip() if client_tag else ""
    is_cmk_parent = raw_tag.startswith("cmk_") or "cmk" in raw_tag.lower()
    tags = normalize_tags([raw_tag] if raw_tag else [], is_cmk=is_cmk_parent)
    # Parent kartlarına ASLA 'uets' etiketi verilmez!
    tags = [tg for tg in tags if tg != "uets"]
            
    import gorev_format
    content = gorev_format.dosya_karti_icerigi(court, esas_no, raw_tag, notion_url, konu=konu, konu_kaynak=konu_kaynak)
    if parties:
        taraf_satirlari = [f"- **{p.get('rol', '')}:** {p.get('adi', '')}" for p in parties if p.get("adi")]
        if taraf_satirlari:
            content += "\n\n👥 **TARAFLAR:**\n" + "\n".join(taraf_satirlari) + "\n"

    url = f"{CONFIG['TICKTICK_API_BASE']}/task"
    payload = {
        "title": f"{court} - {esas_no} Esas",
        "projectId": project_id,
        "content": content,
        "tags": tags,
        "priority": 0
    }
    
    if not gk.guard_create(payload, kind="kart", source="find_or_create_parent_task"):
        print(f"🛑 GATEKEEPER: Dava kartı sözleşmeyi ihlal ettiği için engellendi: {payload.get('title')}")
        return None, project_id

    created = tt_post(url, payload, what="ana dava kartı")
    if created and created.get("id"):
        tasks.append(created)
        SON_KART_YENI = True
        return created.get("id"), project_id
        
    return None, project_id

def find_existing_tebligat_in_completed(barcode, esas_no, court, deadlines=None):
    """
    Tamamlanmış veya kapatılmış (yapılmayacak) görevler arasında bu tebligatın olup olmadığını inceler.
    - Barkod varsa: YALNIZCA aynı barkodu taşıyan görevle eşleşir. Farklı barkodlu tebligatlar ASLA eşleşmez!
    - Görevde barkod yoksa: Yalnızca aynı dosya ve aynı son gün tarihi eşleşiyorsa kabul edilir.
      (Geçmiş yıllara veya farklı tebligatlara ait kapatılmış görevler yeni tebligatı ASLA engellemez!)
    """
    completed_tasks = get_completed_tasks_live()
    court_clean = clean_text(court) if court else ""
    
    for t in completed_tasks:
        c = t.get("content") or ""
        t_title = t.get("title") or ""
        t_bar = extract_barcode_from_text(c) or extract_barcode_from_text(t_title)
        
        # 1. Barkod varsa kesin barkod kontrolü
        if barcode:
            if t_bar:
                if t_bar == barcode:
                    return t
                else:
                    # Görev başka bir barkod taşıyor, bu kesinlikle farklı bir tebligattır!
                    continue
            else:
                # Görevde barkod yok: Eski veya elle açılmış görev olabilir.
                # Yalnızca esas no, mahkeme ve TARİH (yıl ve son gün) uyuyorsa eşleştir!
                if esas_no and ("TEBLİGAT" in t_title.upper() or "📨" in t_title or "#TEBLİGAT" in t_title.upper() or "uets" in (t.get("tags") or [])):
                    t_esas = extract_esas_from_text(t_title) or extract_esas_from_text(c)
                    if t_esas == esas_no:
                        t_court_clean = clean_text(t_title + " " + c)
                        if not court_clean or (court_clean in t_court_clean or t_court_clean in court_clean):
                            # Tarih kontrolü: Eğer tebligatın yasal süresi ile görev tarihi uyumsuzsa (ör. 2023 vs 2026) ASLA eşleştirme!
                            if deadlines:
                                target_str = deadlines.get("target_str") or deadlines.get("d14_str") or ""
                                d_due = (t.get("dueDate") or "")[:10]
                                m_title_due = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", t_title)
                                if m_title_due and target_str:
                                    t_due_formatted = f"{m_title_due.group(1)}.{m_title_due.group(2)}.{m_title_due.group(3)}"
                                    if t_due_formatted != target_str:
                                        continue
                                elif d_due and deadlines.get("due_iso"):
                                    if d_due != deadlines["due_iso"][:10]:
                                        continue
                                return t
        else:
            # Gelen tebligatta da barkod yoksa (nadir durum)
            if esas_no and ("TEBLİGAT" in t_title.upper() or "📨" in t_title or "#TEBLİGAT" in t_title.upper() or "uets" in (t.get("tags") or [])):
                t_esas = extract_esas_from_text(t_title) or extract_esas_from_text(c)
                if t_esas == esas_no:
                    t_court_clean = clean_text(t_title + " " + c)
                    if not court_clean or (court_clean in t_court_clean or t_court_clean in court_clean):
                        return t
                        
    return None


def find_existing_tebligat_closed(barcode, esas_no, court, project_id=None, deadlines=None, uets_no=""):
    """Tamamlandı (status=2) VE Yapılmayacak (status=-1) görevleri birlikte arar."""
    comp = find_existing_tebligat_in_completed(barcode, esas_no, court, deadlines=deadlines)
    if comp:
        return comp

    adaylar = []
    if barcode:
        st = get_barcode_state(barcode) or {}
        if st.get("task_id") and st.get("project_id"):
            adaylar.append((st["project_id"], st["task_id"]))
    if uets_no:
        st_u = get_barcode_state(f"UETS:{uets_no}") or {}
        if st_u.get("task_id") and st_u.get("project_id"):
            adaylar.append((st_u["project_id"], st_u["task_id"]))
    try:
        import defter
        dk = defter.tebligat_bul(barkod=barcode or "", uets_no=uets_no or "")
        if dk and dk.get("ticktick_id"):
            tid = dk["ticktick_id"]
            pids = [p for p in (project_id, PROJECT_IDS.get(determine_list(court)) if court else None, "inbox") if p]
            for pid in dict.fromkeys(pids):
                adaylar.append((pid, tid))
    except Exception:
        pass

    gorulen = set()
    for pid, tid in adaylar:
        if (pid, tid) in gorulen:
            continue
        gorulen.add((pid, tid))
        t_obj = gorev_getir(pid, tid)
        if t_obj and t_obj.get("status", 0) != 0:
            return t_obj
    return None


def find_existing_tebligat_in_active(barcode, esas_no, court, project_id, deadlines=None):
    """
    Aktif görevler arasında bu tebligatın olup olmadığını inceler.
    Farklı barkodlu tebligatları asla birbirinin üzerine yazmaz ve birleştirmez!
    """
    # 0. Bu barkod için daha önce açılan görev (kullanıcı başlığını değiştirse, listesini taşısa da aynı görev)
    if barcode:
        st = get_barcode_state(barcode) or {}
        t0 = gorev_getir(st.get("project_id"), st.get("task_id"))
        if t0 and t0.get("status", 0) == 0:
            return t0, t0.get("projectId") or st.get("project_id")
    # 0.5 TÜM listelerde kimlik satırı / nottaki barkod ile ara
    t1 = kimlige_gore_bul("TEBLİGAT", barkod=barcode) if barcode else None
    if not t1 and esas_no and not barcode:
        t1 = kimlige_gore_bul("TEBLİGAT", esas=esas_no, mahkeme=court)
    if t1:
        return t1, t1.get("_pid") or t1.get("projectId") or project_id

    proj_tasks = get_project_tasks_live(project_id)
    court_clean = clean_text(court) if court else ""
    
    # 1. Barkod ile ara (en kesin)
    if barcode:
        for t in proj_tasks:
            t_bar = extract_barcode_from_text(t.get("content") or "") or extract_barcode_from_text(t.get("title") or "")
            if t_bar == barcode:
                return t, project_id
                
        # Inbox'ta ara (eğer mevcut project_id Inbox değilse)
        inbox_pid = PROJECT_IDS.get("Inbox", "inbox")
        if inbox_pid != project_id:
            inbox_tasks = get_project_tasks_live(inbox_pid)
            for ot in inbox_tasks:
                ot_bar = extract_barcode_from_text(ot.get("content") or "") or extract_barcode_from_text(ot.get("title") or "")
                if ot_bar == barcode:
                    return ot, inbox_pid

    # 2. Esas No ve Mahkeme ile ara (Yalnızca görevde barkod yoksa veya bilinmiyorsa)
    if esas_no:
        for t in proj_tasks:
            t_title = t.get("title") or ""
            t_cnt = t.get("content") or ""
            if "TEBLİGAT" in t_title.upper() or "📨" in t_title or "uets" in (t.get("tags") or []):
                t_esas = extract_esas_from_text(t_title) or extract_esas_from_text(t_cnt)
                if t_esas == esas_no:
                    t_bar = extract_barcode_from_text(t_cnt) or extract_barcode_from_text(t_title)
                    # Eğer görev farklı bir barkod taşıyorsa, KESİNLİKLE farklı bir tebligattır!
                    if barcode and t_bar and barcode != t_bar:
                        continue
                    # Eğer görevde barkod yoksa, ancak tarih parametresi verildiyse tarihleri doğrula:
                    if deadlines and not t_bar:
                        target_str = deadlines.get("target_str") or deadlines.get("d14_str") or ""
                        d_due = (t.get("dueDate") or "")[:10]
                        m_title_due = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", t_title)
                        if m_title_due and target_str:
                            t_due_formatted = f"{m_title_due.group(1)}.{m_title_due.group(2)}.{m_title_due.group(3)}"
                            if t_due_formatted != target_str:
                                continue
                        elif d_due and deadlines.get("due_iso"):
                            if d_due != deadlines["due_iso"][:10]:
                                continue
                    t_court_clean = clean_text(t_title + " " + t_cnt)
                    if not court_clean or (court_clean in t_court_clean or t_court_clean in court_clean):
                        return t, project_id

        # Inbox'ta Esas No ara
        inbox_pid = PROJECT_IDS.get("Inbox", "inbox")
        if inbox_pid != project_id:
            inbox_tasks = get_project_tasks_live(inbox_pid)
            for t in inbox_tasks:
                t_title = t.get("title") or ""
                t_cnt = t.get("content") or ""
                if "TEBLİGAT" in t_title.upper() or "📨" in t_title or "uets" in (t.get("tags") or []):
                    t_esas = extract_esas_from_text(t_title) or extract_esas_from_text(t_cnt)
                    if t_esas == esas_no:
                        t_bar = extract_barcode_from_text(t_cnt) or extract_barcode_from_text(t_title)
                        if barcode and t_bar and barcode != t_bar:
                            continue
                        if deadlines and not t_bar:
                            target_str = deadlines.get("target_str") or deadlines.get("d14_str") or ""
                            d_due = (t.get("dueDate") or "")[:10]
                            m_title_due = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", t_title)
                            if m_title_due and target_str:
                                t_due_formatted = f"{m_title_due.group(1)}.{m_title_due.group(2)}.{m_title_due.group(3)}"
                                if t_due_formatted != target_str:
                                    continue
                            elif d_due and deadlines.get("due_iso"):
                                if d_due != deadlines["due_iso"][:10]:
                                    continue
                        t_court_clean = clean_text(t_title + " " + t_cnt)
                        if not court_clean or (court_clean in t_court_clean or t_court_clean in court_clean):
                            return t, inbox_pid

    return None, project_id

def create_task_direct_api(title, project_id, parent_id, content, start_iso, due_iso, tags=None, priority=5):
    """TickTick REST API ile doğrudan görev açar."""
    if isinstance(parent_id, (tuple, list)):
        p_id = parent_id[0] if parent_id else None
        p_pid = parent_id[1] if len(parent_id) > 1 else project_id
        parent_id = p_id
        if p_pid:
            project_id = p_pid
    url = f"{CONFIG['TICKTICK_API_BASE']}/task"
    payload = {
        "title": title,
        "projectId": project_id,
        "content": content,
        "startDate": start_iso,
        "dueDate": due_iso,
        "isAllDay": False,
        "timeZone": "Europe/Istanbul",
        "priority": priority,
        "tags": tags or []
    }
    if parent_id:
        payload["parentId"] = parent_id
    if not gk.guard_create(payload, source="create_task_direct_api"):
        print(f"🛑 GATEKEEPER: Görev sözleşmeyi ihlal ettiği için engellendi: {title}")
        return None
    created = tt_post(url, payload, what="görev")
    return created if created and created.get("id") else None

def _tamamla_alt_gorev(project_id, task_id):
    """Kapalı (Tamamlandı/Yapılmayacak) tebligatın altına sonradan eklenen ek alt görevini kapatır."""
    if not (project_id and task_id):
        return
    try:
        requests.post(
            f"{CONFIG['TICKTICK_API_BASE']}/project/{project_id}/task/{task_id}/complete",
            headers=get_ticktick_headers(),
            timeout=8,
        )
    except Exception:
        pass


def _icerik_bolum_ekle(icerik, baslik_onek, blok):
    """İçeriğe eksik bir bölümü (TARAFLAR, EKLİ EVRAKLAR vb.) kullanıcı/asistan notlarını bozmadan ekler."""
    if not blok:
        return icerik
    if baslik_onek and baslik_onek in icerik:
        return icerik
    for ayirici in ("### YAPILACAK İŞLEM", "🧭 ASİSTAN NOTU"):
        idx = icerik.find(ayirici)
        if idx != -1:
            once = icerik[:idx].rstrip()
            sonra = icerik[idx:]
            return f"{once}\n\n{blok.strip()}\n\n{sonra}"
    return icerik.rstrip() + "\n\n" + blok.strip() + "\n"


def _format_taraflar_blok(parties):
    """Tekrarlayan taraf/vekil/bilirkişi satırlarını tekilleştirip kompakt özet bloğu üretir."""
    if not parties:
        return ""
    gorulen = set()
    ana_roller = {}      # rol -> [adlar]
    vekiller = []
    diger_sayac = {}     # rol -> count
    vekil_key = set()
    for p in parties:
        adi = re.sub(r"\s+", " ", str(p.get("adi") or "").replace("\\", "")).strip()
        rol = re.sub(r"\s+", " ", str(p.get("rol") or "").replace("\\", "")).strip()
        if not adi:
            continue
        k = (rol.casefold(), adi.casefold())
        if k in gorulen:
            continue
        gorulen.add(k)
        r_low = rol.lower()
        if "vekil" in r_low or "müdafi" in r_low or "mudafi" in r_low:
            if adi.casefold() not in vekil_key:
                vekil_key.add(adi.casefold())
                vekiller.append(adi)
        elif any(x in r_low for x in ("bilirkişi", "bilirkisi", "tanık", "tanik", "tercüman", "tercuman")):
            lbl = "Bilirkişi" if "bilir" in r_low else ("Tanık" if "tan" in r_low else rol or "Diğer")
            diger_sayac[lbl] = diger_sayac.get(lbl, 0) + 1
        else:
            r_goster = rol or "Taraf"
            ana_roller.setdefault(r_goster, [])
            if adi not in ana_roller[r_goster]:
                ana_roller[r_goster].append(adi)

    satirlar = ["👥 **TARAFLAR:**"]
    for rol, adlar in ana_roller.items():
        if len(adlar) <= 5:
            satirlar.append(f"- **{rol}:** {', '.join(adlar)}")
        else:
            satirlar.append(f"- **{rol} ({len(adlar)}):** {', '.join(adlar[:4])} (+{len(adlar) - 4})")
    if vekiller:
        if len(vekiller) <= 6:
            satirlar.append(f"- **Vekil:** {', '.join(vekiller)}")
        else:
            satirlar.append(f"- **Vekil ({len(vekiller)}):** {', '.join(vekiller[:5])} (+{len(vekiller) - 5})")
    if diger_sayac:
        ozet = ", ".join(f"{n} {lbl}" for lbl, n in diger_sayac.items())
        satirlar.append(f"- **Diğer:** {ozet}")
    return "\n".join(satirlar) if len(satirlar) > 1 else ""


def _format_drive_evrak_blok(drive_linkleri):
    if not drive_linkleri or not isinstance(drive_linkleri, dict):
        return ""
    satirlar = ["☁️ **Google Drive Evrakları:**"]
    for k in sorted(drive_linkleri.keys()):
        if k == "bilgi.json":
            continue
        url = drive_linkleri.get(k) or ""
        if not url:
            continue
        ad = os.path.basename(k)
        ikon = "📦" if ad.lower().endswith(".eyp") else "📄"
        satirlar.append(f"- {ikon} [{ad}]({url})")
    return "\n".join(satirlar) if len(satirlar) > 1 else ""


def _drive_linkleri_bul(tebligat):
    linkler = dict((tebligat or {}).get("drive_linkleri") or {})
    if linkler:
        return linkler
    barcode = (tebligat or {}).get("barcode") or ""
    uets_no = (tebligat or {}).get("uets_no") or ""
    if not barcode and not uets_no:
        return {}
    try:
        import drive_arsiv
        return drive_arsiv.drive_linkleri_getir(barcode, uets_no)
    except Exception:
        return {}


def _tebligat_icerigini_temizle(icerik):
    """
    Görev notundaki bozuk/tekrarlı bölümleri (tekrarlanan Vekil/Bilirkişi satırları,
    tekrarlanan Notion linkleri, eki zaten yüklenmişken kalan 'EYP ekleri henüz indirilmedi'
    uyarısı, gereksiz yerel/Drive dosya yolu blokları, tekrarlı ![file] satırları)
    kullanıcının kendi notlarına dokunmadan temizler.
    """
    if not icerik:
        return icerik

    yeni = icerik
    ek_var = "![file]" in yeni

    # 0. Görev gövdesindeki yerel cihaz yolu ve Drive link kalabalığını temizle (gerçek ek ![file] olarak yüklenir)
    yeni = re.sub(
        r"\n*📁\s*\\?\*?\\?\*?Cihazdaki Dosya Yolu:?\\?\*?\\?\*?\s*\n+`?[^`\n]*`?\n*",
        "\n\n",
        yeni,
    )
    yeni = re.sub(
        r"\n*☁️\s*\\?\*?\\?\*?Google Drive Evrakları:?\\?\*?\\?\*?\s*\n(?:[ \t]*[-•*][^\n]+\n?)*",
        "\n\n",
        yeni,
    )

    # 1. Ekler zaten geldiyse eski "henüz indirilmedi" / "SMTP düzeltilince" uyarısını sil
    if ek_var:
        yeni = re.sub(
            r"\n*⚠️\s*\\?\*?\\?\*?NOT:?\\?\*?\\?\*?\s*EYP ekleri (?:henüz indirilmedi|yerel diskte hazır)[^\n]*\n*",
            "\n\n",
            yeni,
            flags=re.IGNORECASE,
        )

    # 2. Tekrarlı TARAFLAR: bloğunu kompakt hale getir
    m_taraf = re.search(
        r"(?:👥\s*)?\\?\*?\\?\*?TARAFLAR:?\\?\*?\\?\*?\s*\n((?:[ \t]*[-•*][^\n]+\n?)+)",
        yeni,
    )
    if m_taraf:
        blok_satirlari = m_taraf.group(1).splitlines()
        okunan_taraflar = []
        for ln in blok_satirlari:
            temiz_ln = ln.replace("\\", "").strip()
            m_kv = re.match(r"^[-•*]\s*\*?\*?([^:*]+?):\*?\*?\s*(.+)$", temiz_ln)
            if not m_kv:
                continue
            r_raw, a_raw = m_kv.group(1).strip(), m_kv.group(2).strip()
            if r_raw.lower().startswith("diğer"):
                okunan_taraflar.append({"rol": "Diğer", "adi": a_raw})
                continue
            # Zaten kompaktlaştırılmış virgüllü listeyi (ör. "CAN KIZILYAR, HALİL ÖZYOLCU") tekil parçalara ayır
            if "," in a_raw and not re.search(r"(?:LTD|A\.Ş|ŞTİ|SANAYİ|TİCARET|ANONİM|LİMİTED)", a_raw, re.I):
                for parca in a_raw.split(","):
                    p_str = re.sub(r"\s*\(\+\d+\)$", "", parca).strip()
                    if p_str:
                        okunan_taraflar.append({"rol": r_raw.split("(")[0].strip(), "adi": p_str})
            else:
                okunan_taraflar.append({"rol": r_raw.split("(")[0].strip(), "adi": a_raw})
        if okunan_taraflar:
            kompakt = _format_taraflar_blok(okunan_taraflar)
            if kompakt:
                yeni = yeni[:m_taraf.start()] + kompakt + "\n" + yeni[m_taraf.end():].lstrip("\n")

    # 3. Tekrarlı Notion Dosyası ve tekrarlı ![file](...) satırlarını tekilleştir
    gorulen_notion = set()
    gorulen_file = set()
    temiz_satirlar = []
    for ln in yeni.splitlines():
        s_ln = ln.strip()
        if "Notion Dosyası:" in s_ln and "notion." in s_ln.lower():
            if s_ln in gorulen_notion:
                continue
            gorulen_notion.add(s_ln)
        elif s_ln.startswith("![file]("):
            if s_ln in gorulen_file:
                continue
            gorulen_file.add(s_ln)
        temiz_satirlar.append(ln)

    sonuc = "\n".join(temiz_satirlar)
    sonuc = re.sub(r"\n{3,}", "\n\n", sonuc).strip() + "\n"
    return sonuc


def _ekleri_ana_goreve_tasi(ana_gorev, ek_gorev, barcode=None):
    """
    E-postayla geçici açılan EK görevin içindeki `![file](...)` bağlantılarının
    tamamını doğrudan asıl görevin (`ana_gorev`) içeriğine taşır; ekler asıl görevde
    doğrulandıktan sonra geçici EK görevini siler (alt görev çöplüğü oluşmaz).
    """
    if not ana_gorev or not ek_gorev:
        return False
    ana_id = ana_gorev.get("id")
    ana_pid = ana_gorev.get("projectId") or ana_gorev.get("_pid")
    ek_id = ek_gorev.get("id")
    ek_pid = ek_gorev.get("projectId") or ek_gorev.get("_pid") or ana_pid
    if not ana_id or not ek_id or ana_id == ek_id:
        return False

    ek_icerik = ek_gorev.get("content") or ""
    dosya_baglari = re.findall(r"!\[file\]\([^\)]+\)", ek_icerik)
    if not dosya_baglari:
        return False

    guncel_ana = gorev_getir(ana_pid, ana_id) or ana_gorev
    mevcut_icerik = guncel_ana.get("content") or ""
    eklenecek = [d for d in dosya_baglari if d not in mevcut_icerik]
    if eklenecek or "EYP ekleri henüz indirilmedi" in mevcut_icerik:
        ham = mevcut_icerik.rstrip() + ("\n\n" if mevcut_icerik.strip() and eklenecek else "") + ("\n".join(eklenecek) + "\n" if eklenecek else "")
        yeni_icerik = _tebligat_icerigini_temizle(ham)
        update_task_details(ana_id, ana_pid, None, content=yeni_icerik)
        dogrulanan = gorev_getir(ana_pid, ana_id) or {}
        if "![file]" not in (dogrulanan.get("content") or yeni_icerik):
            return False
        guncel_ana["content"] = dogrulanan.get("content") or yeni_icerik

    try:
        requests.delete(
            f"{CONFIG['TICKTICK_API_BASE']}/project/{ek_pid}/task/{ek_id}",
            headers=get_ticktick_headers(),
            timeout=10,
        )
    except Exception:
        pass

    ana_gorev["content"] = guncel_ana.get("content") or mevcut_icerik
    if barcode:
        is_closed = guncel_ana.get("status", 0) != 0
        update_barcode_state(
            barcode, ana_id, has_eyp=True, project_id=ana_pid,
            status="completed" if is_closed else "active", ek_gorevi=""
        )
    return True


def _zenginlestir_tebligat_gorevi(task, tebligat, project_id, parent_id, tags, title, notion_url="", list_name="Inbox", is_cmk=False):
    """
    Açık (0), Tamamlandı (2) veya Yapılmayacak (-1) fark etmeksizin var olan tebligat görevini kontrol eder;
    eki, barkodu, etiketi, tarafı, Notion linki, kimlik satırı veya üst dava kartı eksikse tamamlar.
    Kullanıcının elle düzenlediği başlığı ve notları ASLA ezmez; kapalı görevin durumunu korur.
    """
    court = tebligat["court"]
    esas_no = tebligat["esas_no"]
    barcode = tebligat.get("barcode") or ""
    uets_no = tebligat.get("uets_no") or ""
    deadlines = tebligat["deadlines"]
    parties = tebligat.get("parties", [])
    documents = tebligat.get("documents", [])
    extracted_paths = tebligat.get("extracted_paths", [])
    target_due_iso = deadlines.get("due_iso")

    tid = task["id"]
    t_pid = task.get("projectId") or task.get("_pid") or project_id
    is_closed = task.get("status", 0) != 0
    eski_icerik = task.get("content") or ""
    yeni_icerik = eski_icerik

    # 1. Kimlik satırı (barkod/mahkeme/esas/uets_no eksikse tamamla)
    k = kimlik.oku(yeni_icerik)
    merged_mahkeme = court or k.get("mahkeme", "")
    merged_esas = esas_no or k.get("esas", "")
    merged_barkod = barcode or k.get("barkod", "")
    merged_uets = uets_no or k.get("uets_no", "")
    merged_gonderen = tebligat.get("gonderen") or k.get("gonderen", "")
    if (not k
            or (merged_barkod and not k.get("barkod"))
            or (merged_esas and not k.get("esas"))
            or (merged_mahkeme and not k.get("mahkeme"))
            or (merged_uets and not k.get("uets_no"))):
        yeni_k = kimlik.satir(
            "TEBLİGAT",
            mahkeme=merged_mahkeme,
            esas=merged_esas,
            barkod=merged_barkod,
            uets_no=merged_uets,
            gonderen=merged_gonderen,
        )
        yeni_icerik = kimlik.ekle(yeni_icerik, yeni_k)

    # 2. Gövdede Barkod, Notion Linki, Taraflar, Evraklar ve Yerel Yol eksiklerini tamamla
    if barcode and barcode not in yeni_icerik:
        yeni_icerik = _icerik_bolum_ekle(yeni_icerik, None, f"- **Barkod:** `{barcode}`")
    if notion_url and "notion." not in yeni_icerik.lower():
        satirlar = yeni_icerik.splitlines()
        satirlar.insert(1 if satirlar else 0, f"🔗 **Notion Dosyası:** {notion_url}")
        yeni_icerik = "\n".join(satirlar)
    if parties and "TARAFLAR:" not in yeni_icerik:
        taraf_blok = _format_taraflar_blok(parties)
        yeni_icerik = _icerik_bolum_ekle(yeni_icerik, "TARAFLAR:", taraf_blok)
    yeni_icerik = _tebligat_icerigini_temizle(yeni_icerik)
    if documents and "EKLİ EVRAKLAR" not in yeni_icerik:
        evrak_satirlari = ["📑 **EKLİ EVRAKLAR (EYP Paketi):**"]
        for doc in documents:
            line = f"- 📄 `{doc['name']}`"
            if doc.get("doc_type"):
                line += f" ({doc['doc_type']})"
            if doc.get("hearing_date"):
                line += f" ⚖️ **Duruşma: {doc['hearing_date']} {doc.get('hearing_time') or ''}**"
            evrak_satirlari.append(line)
        yeni_icerik = _icerik_bolum_ekle(yeni_icerik, "EKLİ EVRAKLAR", "\n".join(evrak_satirlari))

    # 3. Etiketleri tamamla ve normalize et
    mevcut_tags = list(task.get("tags") or [])
    birlesik_tags = normalize_tags(etiket_birlestir(mevcut_tags, tags), is_cmk=is_cmk, is_uets=True)
    degisti_tags = sorted(birlesik_tags) != sorted(mevcut_tags)

    # 4. Üst görev (Parent) kontrolü — yalnızca parentId yoksa
    hedef_parent = None
    if not task.get("parentId") and parent_id:
        if t_pid == project_id:
            hedef_parent = parent_id
        elif esas_no and t_pid != "inbox":
            for pt in get_project_tasks_live(t_pid):
                if is_case_card(pt) and esas_no in (pt.get("title") or ""):
                    hedef_parent = pt["id"]
                    break

    # 5. Başlık formatı (kullanıcının özel başlığı ASLA ezilmez!)
    cur_title = (task.get("title") or "").strip()
    hedef_title = None
    if not is_closed and not kimlik.kullanici_basligi_mi(cur_title):
        if cur_title.startswith("#") or "Son Gün:" not in cur_title:
            hedef_title = title

    # 6. Tarih kontrolü (yalnızca açık görevlerde eksikse veya eski saat dilimi hatası varsa)
    hedef_start = None
    hedef_due = None
    if not is_closed:
        cur_start = task.get("startDate") or ""
        cur_due = task.get("dueDate") or ""
        if not cur_start or not cur_due or re.search(r"T(14|20):00:00\+0300$", cur_due):
            hedef_start = deadlines["start_iso"]
            hedef_due = target_due_iso

    degisti_icerik = yeni_icerik != eski_icerik
    if degisti_icerik or degisti_tags or hedef_parent or hedef_title or hedef_start or hedef_due:
        update_task_details(
            tid,
            t_pid,
            hedef_parent,
            start_iso=hedef_start,
            due_iso=hedef_due,
            tags=birlesik_tags if degisti_tags else None,
            title=hedef_title,
            content=yeni_icerik if degisti_icerik else None,
        )
        eklenenler = []
        if degisti_icerik:
            eklenenler.append("kimlik/barkod/taraf")
        if degisti_tags:
            eklenenler.append("etiket")
        if hedef_parent:
            eklenenler.append("üst görev")
        if hedef_title:
            eklenenler.append("biçim")
        if hedef_start or hedef_due:
            eklenenler.append("tarih")
        print(f"   ✨ Mevcut görev tamamlandı ({', '.join(eklenenler)}): {court} [{esas_no}]")

    # 7. Eksik EYP Eki: e-postayla gelen ![file] dosyaları doğrudan ASIL görevin içine taşınır ve geçici görev silinir
    if barcode:
        st_ek = get_barcode_state(barcode) or {}
        if st_ek.get("ek_gonderildi") and "![file]" not in (task.get("content") or ""):
            bekleyen = kimlige_gore_bul("EK", barkod=barcode)
            if bekleyen and _ekleri_ana_goreve_tasi(task, bekleyen, barcode=barcode):
                print("   🔗 Önceki turda gönderilen ekler doğrudan asıl göreve taşındı (geçici ek görevi temizlendi).")

    has_real_attachment = gercek_ek_var(task, barcode)
    if extracted_paths and "![file]" not in (task.get("content") or ""):
        # Öncelik 1: ticktick.com/webapp oturumu hazırsa dosyaları DOĞRUDAN web API ile yükle
        web_yuklendi = False
        try:
            import ticktick_web
            if ticktick_web.oturum_hazir_mi():
                ok_w, n_w = ticktick_web.goreve_ekleri_yukle(task, extracted_paths, update_task_details)
                if ok_w:
                    print(f"   ✅ {n_w} adet EYP eki doğrudan TickTick Web üzerinden göreve eklendi.")
                    cleaned = _tebligat_icerigini_temizle(task.get("content") or "")
                    if cleaned != (task.get("content") or ""):
                        update_task_details(tid, t_pid, task.get("parentId"), content=cleaned)
                    has_real_attachment = True
                    web_yuklendi = True
        except Exception as e_w:
            print(f"   ⚠️ TickTick Web yükleme hatası: {e_w}")

        ek_kimlik = kimlik.satir("EK", mahkeme=court, esas=esas_no, barkod=barcode)
        onceki = None if web_yuklendi else (kimlige_gore_bul("EK", barkod=barcode) if barcode else None)
        if web_yuklendi:
            pass
        elif onceki and _ekleri_ana_goreve_tasi(task, onceki, barcode=barcode):
            print("   🔗 Önceki ek dosyasından ekler doğrudan asıl göreve taşındı.")
            has_real_attachment = True
        elif not has_real_attachment:
            print(f"   📎 Eksik EYP Eki Tamamlanıyor! Ekler doğrudan göreve yükleniyor ({court} - {esas_no})...")
            ek_konu = f"📎 EYP ekleri - {court} - {esas_no} Esas"
            ek_govde = ek_kimlik + "\n"
            inbox_pid = PROJECT_IDS.get("Inbox", "inbox")
            known_ids = {t["id"] for t in get_project_tasks_live(inbox_pid, force_refresh=True)}
            sent = send_task_via_email(ek_konu, ek_govde, extracted_paths)
            if sent and barcode:
                update_barcode_state(barcode, tid, has_eyp=True, project_id=t_pid,
                                     status="completed" if is_closed else "active", ek_gonderildi=time.time())
            if sent:
                print("   ⏳ TickTick ekleri işliyor (en çok 30 sn)...")
                baglandi = False
                for _ in range(6):
                    time.sleep(5)
                    for ct in get_project_tasks_live(inbox_pid, force_refresh=True):
                        if ct["id"] not in known_ids and kimlik.oku(ct.get("content") or "").get("tur") == "EK" \
                                and kimlik.oku(ct.get("content") or "").get("barkod") == barcode:
                            if _ekleri_ana_goreve_tasi(task, ct, barcode=barcode):
                                print("   ✅ Ekler doğrudan asıl görevin içine taşındı (ekstra alt görev bırakılmadı).")
                                baglandi = True
                                has_real_attachment = True
                            break
                    if baglandi:
                        break
                if not baglandi:
                    print("   ⏳ E-posta TickTick'e ulaştı; ekler gelince doğrudan asıl göreve taşınacak.")

    update_barcode_state(barcode, tid, has_eyp=has_real_attachment, project_id=t_pid,
                         status="completed" if is_closed else "active", ek_gorevi="")


def create_or_update_uets_subtask(tebligat, project_id, parent_id, client_tag="", notion_url="", list_name="Inbox", is_cmk=False, force=False):
    """
    UETS Tebligatı için alt görev oluşturur veya var olan görevi (açık, tamamlanmış, yapılmayacak)
    mükerrer yapmadan eksikleriyle (ek, barkod, etiket, taraf, üst görev) tamamlar.
    """
    if isinstance(parent_id, (tuple, list)):
        p_id = parent_id[0] if parent_id else None
        p_pid = parent_id[1] if len(parent_id) > 1 else project_id
        parent_id = p_id
        if p_pid:
            project_id = p_pid

    court = tebligat["court"]
    esas_no = tebligat["esas_no"]
    barcode = tebligat.get("barcode") or ""
    uets_no = tebligat.get("uets_no") or ""
    deadlines = tebligat["deadlines"]
    parties = tebligat.get("parties", [])
    documents = tebligat.get("documents", [])
    extracted_paths = tebligat.get("extracted_paths", [])

    target_deadline_str = deadlines.get("target_str") or deadlines["d14_str"]
    target_due_iso = deadlines.get("due_iso")
    target_label = deadlines.get("target_label") or "Yasal Süre"

    title = f"📨 TEBLİGAT - {court} - {esas_no} Esas (Son Gün: {target_deadline_str})"

    raw_tag = client_tag.replace("#", "").strip() if client_tag else ""
    initial_tags = ["uets"]
    if raw_tag:
        initial_tags.append(raw_tag)
    tags = normalize_tags(initial_tags, is_cmk=is_cmk)

    # -------------------------------------------------------------------------
    # ADIM 1: Tamamlanmış (status=2) veya Yapılmayacak (status=-1) Kontrolü & Eksik Tamamlama
    # -------------------------------------------------------------------------
    closed_task = find_existing_tebligat_closed(barcode, esas_no, court, project_id=project_id, deadlines=deadlines, uets_no=uets_no)
    if closed_task:
        c_status = closed_task.get("status")
        lbl = "Tamamlandı" if c_status == 2 else "Yapılmayacak"
        print(f"   🛡️ Bu tebligat daha önce '{lbl}' olarak kapatılmış ({court} - {esas_no}, Barkod: {barcode}). Eksikleri kontrol ediliyor...")
        _zenginlestir_tebligat_gorevi(closed_task, tebligat, project_id, parent_id, tags, title,
                                      notion_url=notion_url, list_name=list_name, is_cmk=is_cmk)
        return closed_task["id"], False, "completed"

    # -------------------------------------------------------------------------
    # ADIM 2: Aktif Görevler Arasında Mükerrer Kontrolü & Eksik Tamamlama
    # -------------------------------------------------------------------------
    existing_task, task_pid = find_existing_tebligat_in_active(barcode, esas_no, court, project_id, deadlines=deadlines)
    if existing_task:
        _zenginlestir_tebligat_gorevi(existing_task, tebligat, task_pid or project_id, parent_id, tags, title,
                                      notion_url=notion_url, list_name=list_name, is_cmk=is_cmk)
        return existing_task["id"], False, "updated"

    # -------------------------------------------------------------------------
    # ADIM 3: YEPYENİ Görev İçeriği Hazırla
    # -------------------------------------------------------------------------
    kimlik_s = kimlik.satir("TEBLİGAT", mahkeme=court, esas=esas_no, barkod=barcode,
                            uets_no=uets_no, gonderen=tebligat.get("gonderen", ""))
    content = kimlik_s + "\n\n🔔 **YENİ ELEKTRONİK TEBLİGAT**\n\n"
    if notion_url:
        content += f"🔗 **Notion Dosyası:** {notion_url}\n\n"

    content += f"- **Merci:** {court}\n"
    content += f"- **Dosya:** {esas_no} Esas\n"
    content += f"- **Barkod:** `{barcode}`\n"
    content += f"- **Geliş:** {deadlines['gelis_str']}\n"
    content += f"- **Tebliğ Sayılma (5. Gün):** {deadlines['teblig_str']}\n"
    content += f"- ⏳ **UYGULANAN YASAL SÜRE:** **{target_deadline_str} (17:00)** ✅ ({target_label})\n"
    content += f"- **7 Günlük Süre Sonu:** {deadlines['d7_str']}\n"
    content += f"- **14 Günlük Süre Sonu:** {deadlines['d14_str']} (17:00)\n\n"

    if parties:
        taraf_blok = _format_taraflar_blok(parties)
        if taraf_blok:
            content += taraf_blok + "\n\n"

    if documents:
        content += "📑 **EKLİ EVRAKLAR (EYP Paketi):**\n"
        for doc in documents:
            line = f"- 📄 `{doc['name']}`"
            if doc.get("doc_type"):
                line += f" ({doc['doc_type']})"
            if doc.get("hearing_date"):
                line += f" ⚖️ **Duruşma: {doc['hearing_date']} {doc.get('hearing_time') or ''}**"
            content += line + "\n"
        content += "\n"

    content += "### YAPILACAK İŞLEM & CEVAP NOTU:\n\n"

    guard_entry = {
        "title": title,
        "projectId": project_id,
        "parentId": parent_id,
        "content": content,
        "startDate": deadlines["start_iso"],
        "dueDate": target_due_iso,
        "tags": tags,
        "priority": 5
    }
    if not gk.guard_create(guard_entry, kind="tebligat", source="create_or_update_uets_subtask"):
        print(f"🛑 GATEKEEPER: Tebligat görevi sözleşmeyi ihlal ettiği için engellendi: {title}")
        return None, False, "quarantined"

    if extracted_paths:
        # Öncelik 1: TickTick Web oturumu hazırsa görevi REST API ile açıp dosyaları doğrudan yükle
        try:
            import ticktick_web
            if ticktick_web.oturum_hazir_mi():
                created_task = create_task_direct_api(
                    title=title,
                    project_id=project_id,
                    parent_id=parent_id,
                    content=content,
                    start_iso=deadlines["start_iso"],
                    due_iso=target_due_iso,
                    tags=tags,
                    priority=5,
                )
                if created_task and created_task.get("id"):
                    ok_w, n_w = ticktick_web.goreve_ekleri_yukle(created_task, extracted_paths, update_task_details)
                    if ok_w:
                        print(f"   ✅ Yeni görev açıldı ve {n_w} EYP eki doğrudan TickTick Web ile yüklendi.")
                    update_barcode_state(barcode, created_task["id"], has_eyp=ok_w, project_id=project_id)
                    return created_task["id"], True, "new"
        except Exception as e_w:
            print(f"   ⚠️ TickTick Web yeni görev yükleme uyarısı: {e_w}")

        print(f"   📎 EYP Ekleri E-posta ile TickTick'e Yükleniyor ({court} - {esas_no})...")
        list_tag = f" ~{list_name}" if list_name and list_name != "Inbox" else ""
        clean_email_subj = f"📨 TEBLİGAT - {court} - {esas_no} Esas{list_tag} #uets !high"
        if raw_tag:
            clean_email_subj += f" #{raw_tag}"

        proj_tasks = get_project_tasks_live(project_id, force_refresh=True)
        inbox_tasks = get_project_tasks_live(PROJECT_IDS.get("Inbox", "inbox"), force_refresh=True)
        known_ids = {t["id"] for t in (proj_tasks + inbox_tasks)}

        sent = send_task_via_email(clean_email_subj, content, extracted_paths)
        if sent and barcode:
            update_barcode_state(barcode, "pending_email", has_eyp=True, project_id=project_id, ek_gonderildi=time.time())
        if sent:
            print("   ⏳ TickTick ekleri işliyor, senkronize ediliyor (30 sn)...")
            new_task = None
            for _ in range(6):
                time.sleep(5)
                cur_tasks = get_project_tasks_live(project_id, force_refresh=True) + get_project_tasks_live(PROJECT_IDS.get("Inbox", "inbox"), force_refresh=True)
                for ct in cur_tasks:
                    if ct["id"] not in known_ids and (barcode in (ct.get("content") or "") or esas_no in (ct.get("title") or "")):
                        new_task = ct
                        break
                if new_task:
                    break

            if new_task:
                update_task_details(new_task["id"], project_id, parent_id, deadlines["start_iso"], target_due_iso, tags, title=title, priority=5)
                update_barcode_state(barcode, new_task["id"], has_eyp=True, project_id=project_id)
                return new_task["id"], True, "new"
            else:
                print("   ⏳ E-posta TickTick'e ulaştı, ekler işleniyor. Mükerrer açılmaması için API ile ikinci görev açılmadı.")
                update_barcode_state(barcode, "pending_email", has_eyp=True, project_id=project_id)
                return "pending_email", True, "new"
        else:
            # v4.9.3: e-posta gönderilemedi -> yasal süre kaçmasın diye REST API ile hemen aç; ek sonra tamamlanır
            force = True

    # -------------------------------------------------------------------------
    # SENARYO 4: Henüz EYP inmemiş -> KULLANICI KURALI / ZORLA EKLEME
    # -------------------------------------------------------------------------
    if not force:
        try:
            bekleme = float(CONFIG.get("EYP_BEKLEME_SAAT", 6))
            gelis = deadlines.get("gelis_dt")
            if bekleme >= 0 and gelis is not None:
                gecen_saat = (datetime.now(gelis.tzinfo) - gelis).total_seconds() / 3600
                if gecen_saat >= bekleme:
                    print(f"   ⚠️ EYP {gecen_saat:.0f} saattir indirilemedi; yasal süre kaçmasın diye görev eksiz açılıyor.")
                    force = True
        except Exception:
            pass

    if force:
        print(f"   ⚡ Görev REST API ile açılıyor ({court} - {esas_no})...")
        not_ek = "\n\n⚠️ **NOT:** EYP ekleri yerel diskte hazır; SMTP düzeltilince otomatik yüklenecektir." if extracted_paths else \
                 "\n\n⚠️ **NOT:** EYP ekleri henüz indirilmedi. UETS'den indirildiğinde ekler otomatik yüklenecektir."
        created_task = create_task_direct_api(
            title=title,
            project_id=project_id,
            parent_id=parent_id,
            content=content + not_ek,
            start_iso=deadlines["start_iso"],
            due_iso=target_due_iso,
            tags=tags,
            priority=5
        )
        if created_task:
            tid = created_task.get("id")
            update_barcode_state(barcode, tid, has_eyp=False, project_id=project_id)
            print(f"   ⭐ TickTick: GÖREV BAŞARIYLA OLUŞTURULDU (ID: {tid})")
            return tid, True, "new"

    print(f"   ⏳ EYP paketi henüz yerel arşivde mevcut değil ({court} - {esas_no}, Barkod: {barcode}).")
    print(f"   🛑 Standart akış gereği üstyazı ve ekleri olmayan eksiz görev açılmadı (EYP indirildiğinde eklenecek).")
    print(f"   💡 İpucu: Eksiz olarak hemen açmak için --force / -f parametresini veya GUI'deki 'Zorla Ekle' butonunu kullanabilirsiniz.")
    return None, False, "pending_eyp"

def update_task_details(task_id, project_id, parent_id, start_iso=None, due_iso=None, tags=None, title=None, content=None, priority=None):
    if isinstance(parent_id, (tuple, list)):
        p_id = parent_id[0] if parent_id else None
        p_pid = parent_id[1] if len(parent_id) > 1 else project_id
        parent_id = p_id
        if p_pid:
            project_id = p_pid
    url = f"{CONFIG['TICKTICK_API_BASE']}/task/{task_id}"
    # KULLANICI DÜZENİNE SAYGI: görevin ŞU ANKİ hâli okunur.
    #  - Liste: kullanıcı görevi başka listeye taşıdıysa geri taşınmaz (mevcut projectId kullanılır).
    #  - Üst görev: görevin zaten bir üstü varsa (kullanıcı kendi görevinin altına koymuş olabilir)
    #    DEĞİŞTİRİLMEZ; yalnızca üstü olmayan (yetim) görev, AYNI listedeki dava kartına bağlanır.
    #  - Alt görevler (childIds) ve kontrol listesi maddeleri (items) olduğu gibi korunur.
    mevcut = gorev_getir(project_id, task_id)
    if mevcut is None:
        for t in tum_aktif_gorevler():
            if t.get("id") == task_id:
                mevcut = t
                break
    if mevcut:
        project_id = mevcut.get("projectId") or project_id
        if mevcut.get("parentId"):
            parent_id = None
        elif parent_id:
            ust = gorev_getir(project_id, parent_id)
            if not ust:   # dava kartı başka listede: TickTick'te alt görev üstüyle aynı listede olmalı
                parent_id = None
    payload = {
        "id": task_id,
        "projectId": project_id,
    }
    if mevcut and mevcut.get("items"):
        payload["items"] = mevcut["items"]
    # Öncelik yalnızca açıkça istenirse yazılır (eskiden her güncelleme kullanıcının önceliğini 5'e çekiyordu)
    if priority is not None:
        payload["priority"] = priority
    if start_iso:
        payload["startDate"] = start_iso
    if due_iso:
        payload["dueDate"] = due_iso
        payload["isAllDay"] = False
        payload["timeZone"] = "Europe/Istanbul"
    if parent_id:
        payload["parentId"] = parent_id
    if tags is not None:
        payload["tags"] = tags
    if title:
        payload["title"] = title
    if content:
        payload["content"] = content
    tt_post(url, payload, what="görev güncelleme", timeout=8)

def create_or_update_esassiz_tebligat(item):
    """Barkodu/esas numarası olmayan tebligat (ör. noter AZİLNAME) için görev açar ya da var olanı korur.
    Tekil anahtar: UETS mesaj numarası (yoksa konu + geliş zamanı). Dava kartına bağlanmaz (dosyası yok).
    Döner: (görev_id, yeni_mi)."""
    uets_no = (item.get("uets_no") or "").strip()
    if not uets_no and not (item.get("konu_raw") or "").strip():
        # Yalnızca UETS listesinden gelen (konu satırı/UETS no taşıyan) kayıtlar görev açar; içi okunamayan
        # tek başına bir EYP dosyası boş "Tebligat" görevi açmamalı.
        return None, False
    konu = re.sub(r"\s+", " ", (item.get("konu_raw") or item.get("court") or "Tebligat")).strip()
    gonderen = (item.get("gonderen") or "").strip()
    deadlines = item["deadlines"]
    anahtar = f"UETS:{uets_no}" if uets_no else f"KONU:{clean_text(konu)}:{deadlines.get('gelis_str', '')}"
    print(f"\n📨 İşleniyor (esas nosuz): {konu[:70]} — {gonderen[:50]}")

    # 1) Daha önce açıldı mı? (durum dosyası -> kimlik satırı; başlık/liste değişse de bulunur)
    st = get_barcode_state(anahtar) or {}
    t0 = gorev_getir(st.get("project_id"), st.get("task_id"))
    if t0:
        if t0.get("status", 0) != 0:
            print("   🛡️ Bu tebligat daha önce kapatılmış. Yeniden açılmadı.")
            return t0["id"], False
        print("   🛡️ TickTick: Görev zaten mevcut (başlık/liste değişmiş olabilir).")
        return t0["id"], False
    if uets_no:
        t1 = kimlige_gore_bul("TEBLİGAT", uets_no=uets_no)
        if t1:
            update_barcode_state(anahtar, t1["id"], project_id=t1.get("projectId"))
            print("   🛡️ TickTick: Görev zaten mevcut.")
            return t1["id"], False
        for ct in get_completed_tasks_live():
            if kimlik.oku(ct.get("content") or "").get("uets_no") == uets_no:
                update_barcode_state(anahtar, ct["id"], project_id=ct.get("projectId"), status="completed")
                print("   🛡️ Bu tebligat daha önce kapatılmış. Yeniden açılmadı.")
                return ct["id"], False

    # 2) Yeni görev (eksiz de olsa açılır; hiçbir tebligat kaçırılmaz)
    pid = PROJECT_IDS.get("Inbox", "inbox")
    kimlik_s = kimlik.satir("TEBLİGAT", uets_no=uets_no, gonderen=gonderen, konu=konu)
    target = deadlines.get("target_str") or deadlines.get("d14_str")
    content = kimlik_s + "\n\n🔔 **YENİ ELEKTRONİK TEBLİGAT (esas numarası yok)**\n\n"
    content += f"- **Konu:** {konu}\n- **Gönderen:** {gonderen}\n"
    if uets_no:
        content += f"- **UETS No:** `{uets_no}`\n"
    content += f"- **Geliş:** {deadlines.get('gelis_str', '')}\n"
    content += f"- ⏳ **Hatırlatma / süre:** {target} (17:00) — {deadlines.get('target_label', '')}\n\n"
    eyp_yolu = None
    for d in CONFIG.get("DOWNLOAD_DIRS", []):
        aday = os.path.join(d, f"{uets_no}.eyp") if uets_no else ""
        if aday and os.path.exists(aday):
            eyp_yolu = aday
            break
    if eyp_yolu:
        content += f"📁 **EYP Paketi:** `{eyp_yolu}`\n\n"
    else:
        content += "⚠️ **NOT:** EYP paketi henüz indirilmedi.\n\n"
    content += "### YAPILACAK İŞLEM & CEVAP NOTU:\n\n"
    title = f"📨 TEBLİGAT - {konu[:80]} (Son Gün: {target})"
    created = create_task_direct_api(title=title, project_id=pid, parent_id=None, content=content,
                                     start_iso=deadlines["start_iso"], due_iso=deadlines["due_iso"],
                                     tags=["uets"], priority=5)
    if created:
        update_barcode_state(anahtar, created["id"], has_eyp=bool(eyp_yolu), project_id=created.get("projectId") or pid)
        print(f"   ⭐ TickTick: YENİ GÖREV OLUŞTURULDU (esas nosuz) (ID: {created['id']})")
        return created["id"], True
    return None, False


def create_or_update_durusma_subtask(court, esas_no, project_id, parent_id, hearing_date, hearing_time="", client_tag="", notion_url="", doc_name="", is_cmk=False):
    """
    Duruşma için TickTick'te ana dava dosyasının altına duruşma alt görevi oluşturur veya günceller.
    - Tarih ve saati tam olarak ayarlar (Europe/Istanbul UTC+3 duvar saati korunur).
    - Duruşma görevlerine ASLA 'uets' etiketi vermez.
    - Mükerrer açılmasını engeller (aynı esas ve aynı duruşma günü varsa tekrar açmaz).
    - Üst dava kartıyla aynı proje ID'sini garanti eder.
    """
    if isinstance(parent_id, (tuple, list)):
        p_id = parent_id[0] if parent_id else None
        p_pid = parent_id[1] if len(parent_id) > 1 else project_id
        parent_id = p_id
        if p_pid:
            project_id = p_pid

    from utils import parse_hearing_datetime
    dt, due_iso = parse_hearing_datetime(hearing_date, hearing_time)
    if not due_iso:
        try:
            parts = hearing_date.replace(".", "/").split("/")
            due_iso = f"{parts[2]}-{parts[1]}-{parts[0]}T09:00:00+0300"
        except Exception:
            due_iso = None

    proj_tasks = get_project_tasks_live(project_id)
    inbox_tasks = get_project_tasks_live(PROJECT_IDS.get("Inbox", "inbox"))
    # Önce kimlik satırıyla TÜM listelerde (başlık değişmiş/taşınmış olabilir)
    existing_durusma = kimlige_gore_bul("DURUŞMA", esas=esas_no, mahkeme=court, durusma=hearing_date)
    # Kimliksiz eski görevler (bulut betiği / elle açılan): TÜM listelerde; tarih notta YOKSA TickTick'in
    # tarih alanından (dueDate) karşılaştırılır. Eskiden yalnızca nottaki tarihe bakılıyordu: notunda tarih
    # yazmayan duruşma görevi tanınmıyor, takvimden aynı duruşma için ikinci görev açılıyordu.
    hd_gun = _gun_anahtari(hearing_date)
    for t in ([] if existing_durusma else tum_aktif_gorevler()):
        if not durusma_gorevi_mi(t):
            continue
        t_title = t.get("title") or ""
        t_cnt = t.get("content") or ""
        if esas_no in t_title or esas_no in t_cnt:
            clean_hd = hearing_date.replace(".", "/")
            if clean_hd in t_cnt.replace(".", "/") or clean_hd in t_title.replace(".", "/") \
                    or (hd_gun and _yerel_gun(t.get("dueDate")) == hd_gun):
                existing_durusma = t
                break

    if not existing_durusma:
        # Kullanıcı duruşma görevini TAMAMLADIYSA (duruşma geçtiği için) yeniden açılmaz. Eskiden yalnızca
        # aktif görevlere bakılıyordu: tamamlanan duruşma için ertesi turda aynı görev tekrar açılıyordu.
        gun = hearing_date.replace(".", "/").strip()[:10]
        for ct in get_completed_tasks_live():
            c_t, c_c = ct.get("title") or "", ct.get("content") or ""
            k_c = kimlik.oku(c_c)
            durusma_mi = k_c.get("tur") == "DURUŞMA" or "DURUŞMA" in c_t.upper() or "⚖️" in c_t
            if durusma_mi and (esas_no in c_t or esas_no in c_c or k_c.get("esas") == esas_no) \
                    and (gun in c_c.replace(".", "/") or gun in c_t.replace(".", "/") or (k_c.get("durusma") or "").replace(".", "/").startswith(gun)):
                print(f"   🛡️ Duruşma görevi daha önce kapatılmış ({hearing_date}). Yeniden açılmadı.")
                return ct["id"], False
        # Tarihi geçmiş duruşma için yeni görev açılmaz (yalnızca var olan güncellenir)
        if dt is not None:
            from config import TZ_TURKEY as _TZ
            from datetime import datetime as _dt
            if dt.date() < _dt.now(_TZ).date():
                print(f"   ⏭️ Duruşma tarihi geçmiş ({hearing_date}); yeni görev açılmadı.")
                return None, False

    raw_tag = client_tag.replace("#", "").strip() if client_tag else ""
    initial_tags = ["duruşma"]
    if raw_tag:
        initial_tags.append(raw_tag)
    # Duruşma görevlerine ASLA 'uets' etiketi verilmez!
    tags = normalize_tags(initial_tags, is_cmk=is_cmk, is_uets=False)
    tags = [tg for tg in tags if tg != "uets"]

    title = f"⚖️ DURUŞMA - {court} - {esas_no} Esas"
    if hearing_time:
        title += f" (Saat: {hearing_time})"

    kimlik_d = kimlik.satir("DURUŞMA", mahkeme=court, esas=esas_no,
                            durusma=f"{hearing_date} {hearing_time}".strip())
    content = kimlik_d + "\n\n⚖️ **DURUŞMA BİLGİSİ**\n\n"
    if notion_url:
        content += f"🔗 **Notion Dosyası:** {notion_url}\n\n"
    content += f"- **Merci:** {court}\n"
    content += f"- **Dosya:** {esas_no} Esas\n"
    content += f"- **Duruşma Tarihi:** {hearing_date}\n"
    if hearing_time:
        content += f"- **Duruşma Saati:** {hearing_time}\n"
    if doc_name:
        content += f"- **Dayanak Belge:** `{doc_name}`\n"
    content += "\n### DURUŞMA NOTLARI & HAZIRLIK:\n"

    if existing_durusma:
        # KULLANICI KURALI: Duruşma görevi zaten mevcutsa başlığı ezme (title=None)
        eski_icerik = existing_durusma.get("content") or ""
        update_task_details(existing_durusma["id"], existing_durusma.get("projectId") or project_id, parent_id,
                            due_iso=due_iso, tags=etiket_birlestir(existing_durusma.get("tags"), tags), title=None,
                            content=None if kimlik.var_mi(eski_icerik) else kimlik.ekle(eski_icerik, kimlik_d))
        return existing_durusma["id"], False

    url = f"{CONFIG['TICKTICK_API_BASE']}/task"
    payload = {
        "title": title,
        "projectId": project_id,
        "content": content,
        "startDate": due_iso,
        "dueDate": due_iso,
        "timeZone": "Europe/Istanbul",
        "isAllDay": False,
        "priority": 5,
        "tags": tags,
        "parentId": parent_id
    }

    if not gk.guard_create(payload, kind="durusma", source="create_or_update_durusma_subtask"):
        print(f"🛑 GATEKEEPER: Duruşma görevi sözleşmeyi ihlal ettiği için engellendi: {title}")
        return None, False

    created = tt_post(url, payload, what="duruşma görevi")
    if created and created.get("id"):
        proj_tasks.append(created)
        return created.get("id"), True

    return None, False

def _gorev_notlarini_birlestir(master, duplicates):
    """Mükerrer kopyalardaki ekstra not satırlarını, etiketleri, kimliği ve parentId'yi ana göreve birleştirir."""
    master_content = master.get("content") or ""
    master_tags = list(master.get("tags") or [])
    extra_lines = []
    parent_from_dup = None

    for d in duplicates:
        d_content = d.get("content") or ""
        for tg in d.get("tags") or []:
            if tg not in master_tags:
                master_tags.append(tg)
        if not master.get("parentId") and d.get("parentId") and d.get("projectId") == master.get("projectId"):
            parent_from_dup = d["parentId"]
        if not kimlik.var_mi(master_content) and kimlik.var_mi(d_content):
            d_k = kimlik.oku(d_content)
            master_content = kimlik.ekle(
                master_content,
                kimlik.satir(d_k.get("tur", "TEBLİGAT"), mahkeme=d_k.get("mahkeme", ""), esas=d_k.get("esas", ""),
                             barkod=d_k.get("barkod", ""), uets_no=d_k.get("uets_no", ""),
                             durusma=d_k.get("durusma", ""), gonderen=d_k.get("gonderen", ""), konu=d_k.get("konu", "")),
            )
        for line in d_content.splitlines():
            l_str = line.strip()
            if l_str and "YENİ ELEKTRONİK TEBLİGAT" not in l_str and not kimlik.var_mi(l_str) and \
               "- **Merci:**" not in l_str and "- **Barkod:**" not in l_str and \
               "### YAPILACAK İŞLEM" not in l_str and l_str not in master_content and l_str not in extra_lines:
                extra_lines.append(l_str)

    if extra_lines:
        master_content += "\n\n📌 **BİRLEŞTİRİLEN EK NOTLAR (Mükerrer Görevden):**\n" + "\n".join(extra_lines)
    return master_content, master_tags, parent_from_dup


def clean_and_merge_duplicates():
    """
    Tüm projelerdeki (ve Inbox'taki) aktif ve kapalı/yapılmayacak arası mükerrer görevleri tarar,
    elle girilmiş notları ve etiketleri birleştirir, bozulmuş başlık ve süreleri düzeltir, fazlalıkları siler.
    """
    print("🧹 TickTick mükerrer görev taraması ve birleştirme başlıyor...")
    birlestirilen = 0
    silinen = 0

    all_projects = list(PROJECT_IDS.items())
    all_tasks = []
    seen_pids = set()

    for pname, pid in all_projects:
        if pid in seen_pids:
            continue
        seen_pids.add(pid)
        tasks = get_project_tasks_live(pid, force_refresh=True)
        for t in tasks:
            t["_list_name"] = pname
            t["_actual_pid"] = pid
            all_tasks.append(t)

    # Çapraz durum kontrolü: kapalı (Tamamlandı / Yapılmayacak) bir görev barkod/uets_no ile zaten varsa
    # aynı barkodlu açık kopyayı kapalı göreve birleştirip sil (alt görevi yoksa).
    closed_by_key = {}
    kapali_liste = get_completed_tasks_live(force_refresh=True)
    for ct in kapali_liste:
        ck = kimlik.oku(ct.get("content") or "")
        cb = ck.get("barkod") or extract_barcode_from_text(ct.get("content") or "") or extract_barcode_from_text(ct.get("title") or "")
        if cb:
            closed_by_key[f"BAR_{cb}"] = ct
        elif ck.get("uets_no"):
            closed_by_key[f"UETS_{ck['uets_no']}"] = ct

    # Daha önce oluşturulmuş "📎 EYP ekleri" (tur == "EK") alt görevlerinin eklerini doğrudan asıl göreve taşı ve EK görevini temizle
    by_id_tum = {t.get("id"): t for t in all_tasks + kapali_liste if t.get("id")}
    by_bar_teb = {}
    for g in all_tasks + kapali_liste:
        gk = kimlik.oku(g.get("content") or "")
        if gk.get("tur") == "EK" or (g.get("title") or "").startswith("📎 EYP ekleri"):
            continue
        gb = gk.get("barkod") or extract_barcode_from_text(g.get("content") or "") or extract_barcode_from_text(g.get("title") or "")
        if gb and gb not in by_bar_teb:
            by_bar_teb[gb] = g
    for ek_g in list(all_tasks + kapali_liste):
        ek_k = kimlik.oku(ek_g.get("content") or "")
        ek_t = (ek_g.get("title") or "").strip()
        if not (ek_k.get("tur") == "EK" or "EYP ekleri" in ek_t):
            continue
        ek_b = ek_k.get("barkod") or extract_barcode_from_text(ek_g.get("content") or "")
        hedef = by_id_tum.get(ek_g.get("parentId")) or (by_bar_teb.get(ek_b) if ek_b else None)
        if hedef and hedef.get("id") != ek_g.get("id") and _ekleri_ana_goreve_tasi(hedef, ek_g, barcode=ek_b):
            print(f"   🧹 Ek alt görevi temizlendi, dosyalar doğrudan asıl göreve taşındı: {(hedef.get('title') or '')[:60]}")
            if ek_g in all_tasks:
                all_tasks.remove(ek_g)
        elif "![file]" not in (ek_g.get("content") or ""):
            # Eski sürümlerden kalmış boş (dosyasız) EK alt görevi: 10 dk'dan eskiyse çöplüğü temizle
            c_ts = ek_g.get("createdTime") or ""
            eski_mi = True
            if c_ts:
                try:
                    dt_c = datetime.strptime(c_ts[:19], "%Y-%m-%dT%H:%M:%S")
                    eski_mi = (datetime.utcnow() - dt_c).total_seconds() > 600
                except Exception:
                    pass
            if eski_mi:
                try:
                    ek_pid = ek_g.get("projectId") or ek_g.get("_pid")
                    requests.delete(f"{CONFIG['TICKTICK_API_BASE']}/project/{ek_pid}/task/{ek_g['id']}",
                                    headers=get_ticktick_headers(), timeout=8)
                    if ek_b:
                        update_barcode_state(ek_b, (hedef or {}).get("id", ""), has_eyp=False, project_id=(hedef or {}).get("projectId"), ek_gonderildi=0, ek_gorevi="")
                    print(f"   🗑️ Boş eski ek alt görevi silindi (ekler tekrar yüklenecek): {ek_t[:55]}")
                    if ek_g in all_tasks:
                        all_tasks.remove(ek_g)
                except Exception:
                    pass

    groups = {}
    for t in all_tasks:
        if t.get("status", 0) != 0:
            continue

        title = t.get("title") or ""
        content = t.get("content") or ""
        tags = t.get("tags") or []

        # Tür ve dosya bilgisi önce KİMLİK satırından okunur: kullanıcı başlığı değiştirse de görev tanınır.
        k = kimlik.oku(content)
        if k:
            if k.get("tur") != "TEBLİGAT":
                continue
        elif not ("TEBLİGAT" in title.upper() or "uets" in tags or "📨" in title):
            continue

        barcode = k.get("barkod") or extract_barcode_from_text(content) or extract_barcode_from_text(title)
        esas_no = k.get("esas") or extract_esas_from_text(content) or extract_esas_from_text(title)

        court_part = clean_text(k["mahkeme"]) if k.get("mahkeme") else ""
        if not court_part and " - " in title and not kimlik.kullanici_basligi_mi(title):
            parts = title.split(" - ")
            if len(parts) >= 2:
                court_part = clean_text(parts[1].split("(")[0])

        group_key = None
        # 1. Barkod varsa tekil anahtar KESİNLİKLE barkoddur! Farklı barkodlar ASLA birleştirilemez!
        if barcode:
            group_key = f"BAR_{barcode}"
        elif k.get("uets_no"):
            group_key = f"UETS_{k['uets_no']}"
        # 2. Barkod yoksa aynı dosya ve aynı son gün tarihi eşleşiyorsa mükerrerdir:
        elif esas_no and court_part:
            m_due = re.search(r"\(Son Gün:[^\)]*\)", title)
            due_str = m_due.group(0) if m_due else ((t.get("dueDate") or "")[:10])
            if due_str:
                group_key = f"CASE_{court_part}_{esas_no}_{due_str}"
        elif esas_no:
            m_due = re.search(r"\(Son Gün:[^\)]*\)", title)
            due_str = m_due.group(0) if m_due else ((t.get("dueDate") or "")[:10])
            if due_str:
                group_key = f"ESAS_{esas_no}_{due_str}_{t.get('projectId')}"

        if group_key and group_key not in closed_by_key and barcode:
            st = get_barcode_state(barcode) or {}
            if st.get("task_id") and st.get("project_id") and st["task_id"] != t.get("id"):
                t_closed = gorev_getir(st["project_id"], st["task_id"])
                if t_closed and t_closed.get("status", 0) != 0:
                    closed_by_key[group_key] = t_closed

        if group_key:
            groups.setdefault(group_key, []).append(t)

    for g_key, dup_list in groups.items():
        if g_key in closed_by_key:
            closed_master = closed_by_key[g_key]
            canli_kapali = gorev_getir(closed_master.get("projectId"), closed_master["id"])
            if canli_kapali and canli_kapali.get("status", 0) != 0:
                closed_master = canli_kapali
                m_content, m_tags, p_dup = _gorev_notlarini_birlestir(closed_master, dup_list)
                m_tags = normalize_tags(m_tags, is_uets=True)
                update_task_details(
                    closed_master["id"],
                    closed_master.get("projectId"),
                    p_dup if not closed_master.get("parentId") else None,
                    tags=m_tags if sorted(m_tags) != sorted(closed_master.get("tags") or []) else None,
                    content=m_content if m_content != (closed_master.get("content") or "") else None,
                )
                for d in dup_list:
                    if d.get("childIds"):
                        print(f"   🛡️ Açık kopya silinmedi (alt görevleri var, kapalı kopya mevcut): {(d.get('title') or '')[:60]}")
                        continue
                    try:
                        del_resp = requests.delete(f"{CONFIG['TICKTICK_API_BASE']}/project/{d['projectId']}/task/{d['id']}",
                                                   headers=get_ticktick_headers(), timeout=8)
                        if del_resp.status_code == 200:
                            silinen += 1
                    except Exception as e:
                        print(f"Silme hatası ({d['id']}): {e}")
                birlestirilen += 1
                continue

        if len(dup_list) <= 1:
            continue

        def score(x):
            cnt = x.get("content") or ""
            s = x.get("startDate") or ""
            sc = 0
            if x.get("childIds"):
                sc += 100000   # alt görevleri olan kopya ANA görev olur (alt görevler kaybolmasın)
            if "![file]" in cnt:
                sc += 5000
            if x.get("parentId"):
                sc += 500
            if s and ("2025" in s or "2026" in s) and not ("2003" in s or "2024" in s):
                sc += 300
            if x.get("projectId") != "inbox" and not str(x.get("projectId", "")).startswith("inbox"):
                sc += 400
            sc += len(cnt)
            return sc

        dup_list.sort(key=score, reverse=True)
        master = dup_list[0]
        duplicates = dup_list[1:]
        # KULLANICI BAŞLIĞI KAZANIR: kopyalardan birini kullanıcı yeniden adlandırdıysa (standart biçim dışı),
        # kalan görev o başlığı alır. Birden çoksa en son değiştirileni.
        ozel = [x for x in dup_list if kimlik.kullanici_basligi_mi(x.get("title"))]
        ozel_baslik = None
        if ozel:
            ozel.sort(key=lambda x: x.get("modifiedTime") or "", reverse=True)
            ozel_baslik = ozel[0].get("title")

        master_content, master_tags, parent_from_dup = _gorev_notlarini_birlestir(master, duplicates)
        if parent_from_dup:
            master["parentId"] = parent_from_dup
            master["_ust_kopyadan"] = True

        for d in duplicates:
            if d.get("childIds"):
                print(f"   🛡️ Mükerrer silinmedi (alt görevleri var): {(d.get('title') or '')[:60]}")
                continue
            try:
                del_url = f"{CONFIG['TICKTICK_API_BASE']}/project/{d['projectId']}/task/{d['id']}"
                del_resp = requests.delete(del_url, headers=get_ticktick_headers(), timeout=8)
                if del_resp.status_code == 200:
                    silinen += 1
            except Exception as e:
                print(f"Silme hatası ({d['id']}): {e}")

        is_tebligat = (master.get("title") or "").startswith("📨") or "TEBLİGAT" in (master.get("title") or "").upper()
        master_tags = normalize_tags(master_tags, is_uets=True if is_tebligat else False)
        if not is_tebligat:
            master_tags = [tg for tg in master_tags if tg != "uets"]

        try:
            up_url = f"{CONFIG['TICKTICK_API_BASE']}/task/{master['id']}"
            update_payload = {
                "id": master["id"],
                "projectId": master["projectId"],
                "content": master_content,
                "tags": master_tags
            }
            if master.get("parentId") and master.get("_ust_kopyadan"):
                update_payload["parentId"] = master["parentId"]
            m_title = master.get("title") or ""
            if ozel_baslik and ozel_baslik != m_title:
                update_payload["title"] = ozel_baslik
                print(f"   ✏️ Kullanıcı başlığı korundu: {ozel_baslik[:60]}")
            elif ("Son Gün: 26)" in m_title or "(Son Gün: 26.10)" in m_title) and not kimlik.kullanici_basligi_mi(m_title):
                m_fixed = re.sub(r"\(Son Gün:[^\)]*\)", "", m_title).strip()
                m_due14 = re.search(r"14 Günlük Süre Sonu:\*\*?\s*([^\s\(]+)", master_content)
                m_due7 = re.search(r"7 Günlük Süre Sonu:\*\*?\s*([^\s\(]+)", master_content)
                is_short = any(k in m_fixed.lower() for k in ["icra", "ceza", "soruşturma"])
                date_to_use = (m_due7.group(1) if is_short and m_due7 else None) or (m_due14.group(1) if m_due14 else None)
                if date_to_use:
                    m_fixed += f" (Son Gün: {date_to_use})"
                update_payload["title"] = m_fixed

            requests.post(up_url, headers=get_ticktick_headers(), json=update_payload, timeout=8)
            birlestirilen += 1
        except Exception:
            pass

    try:
        d_b, d_s = durusma_mukerrerlerini_birlestir()
        birlestirilen += d_b
        silinen += d_s
    except Exception as e:
        print(f"⚠️ Duruşma mükerrer kontrolü yapılamadı: {e}")
    print(f"✅ Mükerrer temizlik tamamlandı: {birlestirilen} grup birleştirildi, {silinen} fazla kopya silindi.")
    return birlestirilen, silinen

def clean_completed_duplicates(max_passes=5):
    """
    Tamamlanmış/yapılmayacak görevler arasındaki mükerrer tebligat, duruşma ve aynı gün tamamlanan
    görevleri not, etiket, kimlik ve üst görev bağını ana göreve birleştirerek temizler.
    """
    print("\n🧹 TickTick tamamlanmış görevler mükerrer taraması ve temizliği başlıyor...")
    headers = get_ticktick_headers()
    base = CONFIG["TICKTICK_API_BASE"]

    def normalize_date(d_str):
        if not d_str: return ""
        m = re.search(r"(\d{2})[./](\d{2})[./](\d{4})", d_str)
        if m:
            return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
        m2 = re.search(r"(\d{4})-(\d{2})-(\d{2})", d_str)
        if m2:
            return m2.group(0)
        return ""

    total_deleted = 0

    for pass_num in range(1, max_passes + 1):
        try:
            tasks = get_completed_tasks_live(force_refresh=True)
            if not tasks:
                break
        except Exception as e:
            print(f"⚠️ Tamamlanmış görevler çekilemedi: {e}")
            break

        to_delete = []
        masters_to_merge = {}
        seen_ids = set()

        # 1. Tebligat Mükerrerleri
        teb_groups = {}
        for t in tasks:
            title = t.get("title") or ""
            cnt = t.get("content") or ""
            tags = t.get("tags") or []
            if not ("📨" in title or "TEBLİGAT" in title.upper() or "uets" in tags):
                continue
            k_t = kimlik.oku(cnt)
            esas = k_t.get("esas") or extract_esas_from_text(title) or extract_esas_from_text(cnt)
            bar = k_t.get("barkod") or extract_barcode_from_text(cnt) or extract_barcode_from_text(title)
            court = clean_text(k_t.get("mahkeme", ""))
            if not court and " - " in title:
                parts = title.split(" - ")
                if len(parts) >= 2:
                    court = clean_text(parts[1].split("(")[0])
            m_due = re.search(r"\(Son Gün:[^\)]*\)", title)
            due_str = m_due.group(0) if m_due else ((t.get("dueDate") or "")[:10])
            key = f"BAR_{bar}" if bar else (f"UETS_{k_t['uets_no']}" if k_t.get("uets_no") else (f"{court}_{esas}_{due_str}" if (esas and court and due_str) else None))
            if key:
                teb_groups.setdefault(key, []).append(t)

        for k, group in teb_groups.items():
            if len(group) > 1:
                def score(x):
                    sc = 0
                    c = x.get("content") or ""
                    if x.get("childIds"): sc += 100000
                    if "![file]" in c: sc += 10000
                    if x.get("parentId"): sc += 500
                    sc += len(c)
                    return sc
                group.sort(key=score, reverse=True)
                master = group[0]
                dups = group[1:]
                masters_to_merge[master["id"]] = (master, dups, True)
                for dup in dups:
                    if dup["id"] not in seen_ids:
                        seen_ids.add(dup["id"])
                        to_delete.append((dup, master, f"Tebligat mükerreri ({k})"))

        # 2. Duruşma Mükerrerleri
        hearing_groups = {}
        for t in tasks:
            title = t.get("title") or ""
            if not ("#DURUŞMA" in title.upper() or "DURUŞMA" in title.upper() or "⚖️" in title):
                continue
            esas = extract_esas_from_text(title)
            court = ""
            if " - " in title:
                parts = title.split(" - ")
                if len(parts) >= 2:
                    court = clean_text(parts[1].split("(")[0])
            h_date = normalize_date(title) or normalize_date(t.get("dueDate") or "") or normalize_date(t.get("startDate") or "")
            if esas and court and h_date:
                key = f"{court}_{esas}_{h_date}"
                hearing_groups.setdefault(key, []).append(t)

        for k, group in hearing_groups.items():
            if len(group) > 1:
                def score(x):
                    sc = 0
                    tit = x.get("title") or ""
                    if x.get("childIds"): sc += 100000
                    if re.search(r"\d{2}:\d{2}", tit): sc += 500
                    if x.get("parentId"): sc += 200
                    sc += len(x.get("content") or "")
                    return sc
                group.sort(key=score, reverse=True)
                master = group[0]
                dups = group[1:]
                masters_to_merge[master["id"]] = (master, dups, False)
                for dup in dups:
                    if dup["id"] not in seen_ids:
                        seen_ids.add(dup["id"])
                        to_delete.append((dup, master, f"Duruşma mükerreri ({k})"))

        # 3. Aynı projede aynı gün tamamlanan birebir aynı görevler
        identical_groups = {}
        for t in tasks:
            if t["id"] in seen_ids:
                continue
            title = (t.get("title") or "").strip().lower()
            if not title or title in ["alışveriş", "ödenecek", "google gemini 359,99"]:
                continue
            pid = t.get("projectId") or ""
            c_time = (t.get("completedTime") or "")[:10]
            key = f"{pid}_{title}_{c_time}"
            identical_groups.setdefault(key, []).append(t)

        for k, group in identical_groups.items():
            if len(group) > 1:
                group.sort(key=lambda x: (1 if x.get("childIds") else 0, len(x.get("content") or ""), 1 if x.get("parentId") else 0), reverse=True)
                master = group[0]
                dups = group[1:]
                masters_to_merge[master["id"]] = (master, dups, False)
                for dup in dups:
                    if dup["id"] not in seen_ids:
                        seen_ids.add(dup["id"])
                        to_delete.append((dup, master, f"Aynı gün mükerrer ({k[:40]})"))

        if not to_delete:
            break

        for mid, (master, dups, is_teb) in masters_to_merge.items():
            m_content, m_tags, p_dup = _gorev_notlarini_birlestir(master, dups)
            if is_teb:
                m_tags = normalize_tags(m_tags, is_uets=True)
            if m_content != (master.get("content") or "") or sorted(m_tags) != sorted(master.get("tags") or []) or p_dup:
                update_task_details(
                    master["id"],
                    master.get("projectId"),
                    p_dup if not master.get("parentId") else None,
                    tags=m_tags if sorted(m_tags) != sorted(master.get("tags") or []) else None,
                    content=m_content if m_content != (master.get("content") or "") else None,
                )

        silinecek_var = False
        for dup, master, reason in to_delete:
            d_pid = dup.get("projectId")
            d_id = dup.get("id")
            if dup.get("childIds"):
                # Alt görevi olan görev silinirse alt görevleri de gider: ASLA silinmez.
                print(f"   🛡️ Silinmedi (alt görevleri var): \"{(dup.get('title') or '')[:50]}\"")
                continue
            silinecek_var = True
            try:
                del_r = requests.delete(f"{base}/project/{d_pid}/task/{d_id}", headers=headers, timeout=8)
                if del_r.status_code == 200:
                    print(f"   🗑️ Silindi (Tamamlanmış Mükerrer): \"{(dup.get('title') or '')[:50]}\" ({reason})")
                    total_deleted += 1
            except Exception as e:
                print(f"   ⚠️ Silme hatası ({d_id}): {e}")
            time.sleep(0.15)
        if not silinecek_var:
            break

    print(f"✅ Tamamlanmış mükerrer temizliği bitti: Toplam {total_deleted} gereksiz kopya silindi.")
    return total_deleted

def audit_and_heal_all_tasks():
    """
    TickTick'teki tüm aktif tebligat görevlerini denetler ve otomatik iyileştirir:
    1. Parent kartı eksik olan görevleri tespit edip üst dava kartını bulur ve bağlar.
    2. Hatalı etiketleri normalize eder (#atmacamadencilik -> #erolatmaca, #ardadogan -> #cmk_ardadogan vb.).
    3. Mükerrerleri birleştirip temizler.
    Dönüş olarak yapılan tüm düzeltmelerin raporunu verir.
    """
    print("\n🔍 TickTick Sağlık ve Bütünlük Denetimi (Audit & Self-Heal) Başlıyor...")
    healed_parents = []
    healed_tags = []
    
    all_projects = list(PROJECT_IDS.items())
    seen_pids = set()
    
    for pname, pid in all_projects:
        if pid in seen_pids:
            continue
        seen_pids.add(pid)
        tasks = get_project_tasks_live(pid, force_refresh=True)
        
        for t in tasks:
            title = t.get("title") or ""
            content = t.get("content") or ""
            tags = list(t.get("tags") or [])
            
            k = kimlik.oku(content)
            if k:
                is_durusma = k.get("tur") == "DURUŞMA"
                is_tebligat = k.get("tur") == "TEBLİGAT"
            else:
                is_durusma = "DURUŞMA" in title.upper() or "⚖️" in title
                is_tebligat = "TEBLİGAT" in title.upper() or "uets" in tags or "📨" in title
            
            if not is_durusma and not is_tebligat:
                continue
                
            parent_id = t.get("parentId")
            # Esas no ve mahkeme: önce kimlik satırı, sonra not (Merci/Dosya satırları), en son STANDART başlık.
            # Kullanıcının yeniden adlandırdığı başlıktan bilgi okunmaz.
            standart = not kimlik.kullanici_basligi_mi(title)
            m_esas = k.get("esas") or extract_esas_from_text(content) or (extract_esas_from_text(title) if standart else None)
            court = k.get("mahkeme") or ""
            if not court:
                m_merci = re.search(r"Merci:\**\s*([^\n]+)", content.replace("\\", ""))
                if m_merci:
                    court = m_merci.group(1).strip()
            if not court and standart and " - " in title:
                parts = title.split(" - ")
                if len(parts) >= 2:
                    court = parts[1].split("(")[0].strip()

            # 0. KİMLİK satırı yoksa ekle (başlık değişse de mahkeme/esas/barkod görevde kalsın)
            if not k and (m_esas or extract_barcode_from_text(content)):
                m_tarih = re.search(r"Duruşma Tarihi:\**\s*([0-9./]+)", content.replace("\\", ""))
                m_saat = re.search(r"Duruşma Saati:\**\s*([0-9:]+)", content.replace("\\", ""))
                yeni_k = kimlik.satir("DURUŞMA" if is_durusma else "TEBLİGAT", mahkeme=court, esas=m_esas or "",
                                      barkod="" if is_durusma else (extract_barcode_from_text(content) or ""),
                                      durusma=(f"{m_tarih.group(1)} {m_saat.group(1) if m_saat else ''}".strip() if (is_durusma and m_tarih) else ""))
                update_task_details(t["id"], pid, parent_id, content=kimlik.ekle(content, yeni_k))
                content = kimlik.ekle(content, yeni_k)
                print(f"   🔖 Kimlik satırı eklendi: {title[:50]}")
                    
            # 1. Parent Kontrolü ve Onarımı
            if not parent_id and m_esas:
                p_res = find_or_create_parent_task(court, m_esas, pid)
                p_id = p_res[0] if isinstance(p_res, (tuple, list)) else p_res
                target_pid = p_res[1] if isinstance(p_res, (tuple, list)) and len(p_res) > 1 else pid
                if p_id:
                    update_task_details(t["id"], target_pid, p_id)
                    parent_id = p_id
                    healed_parents.append(f"{court} [{m_esas}] -> Parent bağlandı")
                    print(f"   🔧 Parent Kartı Bağlandı: {title[:40]}")
                    
            # 2. Etiket Kontrolü ve Onarımı
            is_cmk_task = any("cmk" in tg.lower() for tg in tags) or any(k in title.lower() for k in ["ceza", "soruşturma"])
            if is_durusma:
                # Duruşma görevinden 'uets' KESİNLİKLE kaldırılır
                norm_tags = normalize_tags(tags, is_cmk=is_cmk_task, is_uets=False)
                norm_tags = [tg for tg in norm_tags if tg != "uets"]
            else:
                norm_tags = normalize_tags(tags, is_cmk=is_cmk_task, is_uets=True)
                
            if sorted(tags) != sorted(norm_tags):
                update_task_details(t["id"], pid, parent_id, tags=norm_tags)
                healed_tags.append(f"{title[:35]}: {tags} ➔ {norm_tags}")
                print(f"   🏷️ Etiket Düzeltildi: {tags} ➔ {norm_tags}")
                
            # 3. Saat Dilimi Onarımı (14:00 yerine 17:00, veya duruşma saati 06:xx/08:xx yerine tam saat)
            d_due = t.get("dueDate") or ""
            # TickTick tarihleri kullanıcı saat diliminde (+0300) döndürür. Eski sürüm yerel saati "+0000" ile yazdığı
            # için son gün 20:00+0300 görünüyordu; 14:00 (eski hata) ve 20:00 (saat dilimi hatası) 17:00'ye çekilir.
            if is_tebligat and d_due and re.search(r"T(14|20):00:00\+0300$", d_due):
                fixed_due = re.sub(r"T(14|20):00:00\+0300$", "T17:00:00+0300", d_due)
                update_task_details(t["id"], pid, parent_id, due_iso=fixed_due)
            elif is_durusma and "Saat:" in title:
                m_saat = re.search(r"Saat:\s*(\d{2}:\d{2})", title)
                if m_saat and d_due:
                    exact_time = m_saat.group(1)
                    date_part = d_due.split("T")[0]
                    fixed_hearing_iso = f"{date_part}T{exact_time}:00+0300"
                    if not d_due.startswith(f"{date_part}T{exact_time}:00"):
                        update_task_details(t["id"], pid, parent_id, start_iso=fixed_hearing_iso, due_iso=fixed_hearing_iso)
                
            # 3.b İçerik Düzeni (Tekrarlı TARAFLAR / Notion satırları ve eki gelmiş görevdeki bayat EYP uyarısı)
            if is_tebligat and content:
                temiz_content = _tebligat_icerigini_temizle(content)
                if temiz_content != content:
                    update_task_details(t["id"], pid, parent_id, content=temiz_content)
                    content = temiz_content

    # Kapalı/Yapılmayacak görevlerdeki dağınık TARAFLAR / bayat uyarıları da temizle (durumları korunur)
    try:
        for ct in get_completed_tasks_live() or []:
            c_txt = ct.get("content") or ""
            if "TEBLİGAT" not in c_txt and "TARAFLAR:" not in c_txt:
                continue
            temiz_c = _tebligat_icerigini_temizle(c_txt)
            if temiz_c != c_txt and ct.get("id") and ct.get("projectId"):
                update_task_details(ct["id"], ct["projectId"], None, content=temiz_c)
    except Exception:
        pass

    # 3. Mükerrer Temizliği (Aktif ve Tamamlanmış)
    merged_cnt, deleted_cnt = clean_and_merge_duplicates()
    completed_deleted = clean_completed_duplicates()
    
    return {
        "healed_parents": healed_parents,
        "healed_tags": healed_tags,
        "merged_duplicates": merged_cnt,
        "deleted_duplicates": deleted_cnt + completed_deleted
    }
