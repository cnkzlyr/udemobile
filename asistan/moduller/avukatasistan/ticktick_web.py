#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
📎 TickTick Doğrudan Web Dosya Yükleyici (ticktick.com/webapp API)

E-posta (`todo+@mail.ticktick.com`) sunucusunun ekleri düşürdüğü durumlarda,
`ticktick.com/webapp` oturum çerezi (`t`) ile doğrudan:
  POST https://api.ticktick.com/api/v1/attachment/upload/{projectId}/{taskId}/{attachmentId}
üzerinden PDF/UDF eklerini asıl görevin içine `![file](...)` olarak yükler.
"""

from __future__ import annotations

import json
import mimetypes
import os
import time
import urllib.parse
import uuid

import requests

from config import CONFIG


OTURUM_DOSYASI = os.path.expanduser("~/.ticktick_web_session.json")
CHROME_PROFIL = os.path.expanduser("~/.ticktick_chrome_profile")
WEB_BASE = "https://api.ticktick.com"
_WEB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Phone) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    ),
    "Origin": "https://ticktick.com",
    "Referer": "https://ticktick.com/webapp/",
    "x-device": json.dumps({
        "platform": "web",
        "os": "Linux armv8l",
        "device": "Chrome 120",
        "name": "",
        "version": 5300,
        "id": "avukatasistan_web",
        "channel": "website",
        "campaign": "",
        "websocket": "",
    }),
}


def _oturum_kaydet(cookie_t: str, kullanici: str = "") -> None:
    if not cookie_t:
        return
    veri = {"t": cookie_t.strip(), "kullanici": kullanici, "zaman": time.time()}
    with open(OTURUM_DOSYASI, "w", encoding="utf-8") as f:
        json.dump(veri, f, ensure_ascii=False)
    try:
        os.chmod(OTURUM_DOSYASI, 0o600)
    except OSError:
        pass


def oturum_temizle() -> None:
    try:
        if os.path.exists(OTURUM_DOSYASI):
            os.unlink(OTURUM_DOSYASI)
    except OSError:
        pass


def oturum_cerez_al() -> str:
    """Aktif TickTick web çerezini (`t`) ortam değişkeni veya yerel oturum dosyasından döner."""
    env_c = (os.environ.get("TICKTICK_WEB_COOKIE") or CONFIG.get("TICKTICK_WEB_COOKIE") or "").strip()
    if env_c:
        if env_c.startswith("t="):
            env_c = env_c[2:].split(";", 1)[0].strip()
        return env_c
    try:
        if os.path.isfile(OTURUM_DOSYASI):
            d = json.loads(open(OTURUM_DOSYASI, encoding="utf-8").read())
            return str(d.get("t") or "").strip()
    except Exception:
        pass
    return ""


def oturum_hazir_mi() -> bool:
    return bool(oturum_cerez_al())


def giris_sifre_ile(email: str = "", sifre: str = "") -> tuple[bool, str]:
    """E-posta ve TickTick şifresiyle web oturumu açıp `t` çerezini kaydeder."""
    email = (email or CONFIG.get("GMAIL_USER") or "").strip()
    sifre = (sifre or os.environ.get("TICKTICK_PASSWORD") or CONFIG.get("TICKTICK_PASSWORD") or "").strip()
    if not (email and sifre):
        return False, "TickTick e-posta veya şifre belirtilmedi."

    headers = dict(_WEB_HEADERS)
    headers["Content-Type"] = "application/json"
    try:
        r = requests.post(
            f"{WEB_BASE}/api/v2/user/signon?wc=true&remember=true",
            headers=headers,
            json={"username": email, "password": sifre},
            timeout=15,
        )
        t_val = r.cookies.get("t") or ""
        if not t_val:
            try:
                t_val = (r.json() or {}).get("token") or ""
            except ValueError:
                t_val = ""
        if r.status_code == 200 and t_val:
            _oturum_kaydet(t_val, email)
            return True, f"TickTick web oturumu açıldı ({email})."
        try:
            err = (r.json() or {}).get("errorMessage") or r.text[:140]
        except ValueError:
            err = r.text[:140]
        return False, f"TickTick giriş başarısız (HTTP {r.status_code}): {err}"
    except Exception as e:
        return False, f"TickTick web bağlantı hatası: {e}"


def giris_tarayici_ile(headless: bool = False, timeout_sn: int = 180) -> tuple[bool, str]:
    """ticktick.com/signin ekranını Chrome'da açıp oturum çerezi (`t`) yakalar."""
    try:
        from uets_downloader import setup_driver
    except Exception as e:
        return False, f"Tarayıcı yüklenemedi: {e}"

    driver = None
    try:
        driver = setup_driver(headless=headless, user_data_dir=CHROME_PROFIL)
        driver.get("https://ticktick.com/signin")
        bitis = time.time() + timeout_sn
        while time.time() < bitis:
            for c in driver.get_cookies() or []:
                if c.get("name") == "t" and c.get("value"):
                    _oturum_kaydet(c["value"], "chrome")
                    return True, "TickTick tarayıcı oturumu kaydedildi."
            time.sleep(2)
        return False, "TickTick giriş süresi doldu."
    except Exception as e:
        return False, f"Tarayıcı giriş hatası: {e}"
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass


def dosya_yukle(project_id: str, task_id: str, file_path: str) -> tuple[bool, str, str]:
    """
    Tek bir dosyayı `api.ticktick.com/api/v1/attachment/upload/{pid}/{tid}/{aid}` üzerinden yükler.
    Döner: (basarili, markdown_etiketi, hata_mesaji)
    """
    cookie_t = oturum_cerez_al()
    if not cookie_t:
        return False, "", "no_session"
    if not file_path or not os.path.isfile(file_path):
        return False, "", "file_missing"

    fname = os.path.basename(file_path)
    mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
    att_id = uuid.uuid4().hex[:24]
    url = f"{WEB_BASE}/api/v1/attachment/upload/{project_id}/{task_id}/{att_id}"

    headers = dict(_WEB_HEADERS)
    headers["Cookie"] = f"t={cookie_t}"
    try:
        with open(file_path, "rb") as f:
            resp = requests.post(
                url,
                headers=headers,
                files={"file": (fname, f, mime)},
                timeout=30,
            )
        if resp.status_code in (200, 201):
            real_id = att_id
            real_name = fname
            try:
                j = resp.json() or {}
                real_id = str(j.get("id") or real_id)
                real_name = str(j.get("fileName") or real_name)
            except ValueError:
                pass
            quoted = urllib.parse.quote(real_name, safe=".-_")
            return True, f"![file]({real_id}/{quoted})", ""
        if resp.status_code == 401 or "user_not_sign_on" in (resp.text or ""):
            oturum_temizle()
            return False, "", "user_not_sign_on"
        return False, "", f"HTTP {resp.status_code}: {(resp.text or '')[:120]}"
    except Exception as e:
        return False, "", str(e)


def goreve_ekleri_yukle(task: dict, file_paths: list[str], update_fn) -> tuple[bool, int]:
    """
    `file_paths` dosyalarını doğrudan `task` içine web API ile yükler ve içerikteki `![file]` satırlarını günceller.
    Döner: (en_az_bir_dosya_yuklendi_mi, yuklenen_sayi)
    """
    if not task or not file_paths or not oturum_hazir_mi():
        return False, 0

    tid = task.get("id")
    pid = task.get("projectId") or task.get("_pid")
    if not (tid and pid):
        return False, 0

    mevcut = task.get("content") or ""
    mevcut_adlar = set()
    for line in mevcut.splitlines():
        s = line.strip()
        if s.startswith("![file](") and "/" in s:
            raw_fn = s.rsplit("/", 1)[-1].rstrip(")")
            mevcut_adlar.add(urllib.parse.unquote(urllib.parse.unquote(raw_fn)).lower())

    eklenecek_md = []
    for fp in file_paths:
        if not fp or not os.path.isfile(fp):
            continue
        if os.path.basename(fp).lower() in mevcut_adlar:
            continue
        ok, md, err = dosya_yukle(pid, tid, fp)
        if ok and md:
            eklenecek_md.append(md)
        elif err == "user_not_sign_on":
            break

    if not eklenecek_md:
        return False, 0

    yeni_icerik = mevcut.rstrip() + "\n\n" + "\n".join(eklenecek_md) + "\n"
    update_fn(tid, pid, task.get("parentId"), content=yeni_icerik)
    task["content"] = yeni_icerik
    return True, len(eklenecek_md)
