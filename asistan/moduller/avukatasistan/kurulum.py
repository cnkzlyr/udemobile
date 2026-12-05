#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🧭 Avukat Asistanı — tek komutluk kurulum sihirbazı (Android/Termux · Windows · Linux · macOS)

    python3 kurulum.py            # sihirbaz: bağımlılık + anahtarlar + doğrulama + arka plan servisi
    python3 kurulum.py --dogrula  # yalnızca bağlantıları sına
    python3 kurulum.py --servis   # yalnızca arka plan servisini (yeniden) kur
    python3 kurulum.py --kaldir   # arka plan servisini kaldır

- Anahtarlar ekrana yazdırılmadan (getpass) sorulur, .env dosyasına (izin 600) yazılır.
- E-imza PIN'i .env'e DEĞİL işletim sistemi kasasına (keyring) yazılır; kasa yoksa sorulmaz.
- Telegram sohbet kimliği elle aranmaz: bota /start yazmanız yeterli, sihirbaz kendisi bulur.
- Arka plan: Termux → ~/.termux/boot, Linux → systemd --user, macOS → launchd, Windows → Görev Zamanlayıcı.
"""
from __future__ import annotations

import argparse
import getpass
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

# Windows cp125x konsolunda emojili print() çökmesin
for _akis in (sys.stdout, sys.stderr):
    try:
        if _akis is not None and (getattr(_akis, "encoding", "") or "").lower().replace("-", "") != "utf8":
            _akis.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

KOK = Path(__file__).resolve().parent
ENV = KOK / ".env"
TERMUX = os.environ.get("PREFIX", "").startswith("/data/data/com.termux")
WINDOWS = os.name == "nt"
MAC = platform.system() == "Darwin"
SERVIS_ADI = "avukat-asistani"

ALANLAR = [  # (anahtar, açıklama, gizli mi, zorunlu mu)
    ("TICKTICK_TOKEN", "TickTick API token'ı (TickTick → Ayarlar → Hesap → API)", True, True),
    ("NOTION_TOKEN", "Notion entegrasyon anahtarı (notion.so/my-integrations)", True, False),
    ("TELEGRAM_BOT_TOKEN", "Telegram bot token'ı (@BotFather → /newbot)", True, True),
    ("GMAIL_USER", "UETS bildirimlerinin geldiği Gmail adresi", False, False),
    ("GMAIL_APP_PASS", "Gmail uygulama şifresi (myaccount.google.com/apppasswords)", True, False),
    ("UYAP_TC", "UYAP / UETS T.C. kimlik no", False, False),
    ("UYAP_GSM", "Mobil imza GSM (5XXXXXXXXX)", False, False),
    ("UYAP_OPERATOR", "Mobil imza operatörü (turkcell / vodafone / turktelekom)", False, False),
]


def renk(k, m):
    return m if WINDOWS and not os.environ.get("WT_SESSION") else f"\033[{k}m{m}\033[0m"


def bilgi(m):
    print(renk("1;34", "==> ") + m)


def tamam(m):
    print(renk("32", "  ✓ ") + m)


def uyari(m):
    print(renk("33", "  ! ") + m)


# ---------------------------------------------------------------- .env
def env_oku() -> dict:
    d = {}
    if ENV.exists():
        for s in ENV.read_text(encoding="utf-8").splitlines():
            if s.strip() and not s.lstrip().startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                d[k.strip()] = v.strip().strip('"').strip("'")
    return d


def env_yaz(d: dict) -> None:
    satirlar = ["# Avukat Asistanı gizli ayarları — git'e girmez, paylaşmayın. kurulum.py ile güncelleyin."]
    satirlar += [f"{k}={v}" for k, v in d.items() if v]
    fd = os.open(ENV, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(satirlar) + "\n")
    if not WINDOWS:
        os.chmod(ENV, 0o600)


# ---------------------------------------------------------------- bağımlılıklar
def bagimliliklar() -> None:
    bilgi("Python bağımlılıkları kuruluyor")
    pip = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q"]
    if TERMUX:
        subprocess.run(["pkg", "install", "-y", "python", "libxml2", "libxslt", "clang", "make", "termux-api"],
                       check=False)
        subprocess.run(pip + ["--no-deps", "sqlalchemy>=2.0,<2.1", "typing-extensions"], check=False)
        istek = [s for s in (KOK / "requirements.txt").read_text().splitlines()
                 if s.strip() and not s.startswith("#") and not s.lower().startswith("sqlalchemy")]
        r = subprocess.run(pip + istek, check=False)
    else:
        ek = [] if (WINDOWS or os.environ.get("VIRTUAL_ENV")) else ["--user"]
        r = subprocess.run(pip + ek + ["-r", str(KOK / "requirements.txt"), "sqlalchemy", "keyring"], check=False)
        if r.returncode != 0 and not WINDOWS:
            r = subprocess.run(pip + ek + ["--break-system-packages", "-r", str(KOK / "requirements.txt"),
                                           "sqlalchemy", "keyring"], check=False)
    (tamam if r.returncode == 0 else uyari)("bağımlılıklar " + ("kuruldu" if r.returncode == 0 else
                                                               "tam kurulamadı; yukarıdaki hatayı inceleyin"))


# ---------------------------------------------------------------- sihirbaz
def sor(k, aciklama, gizli, mevcut):
    ipucu = " [kayıtlı, Enter = koru]" if mevcut else " [Enter = atla]"
    istem = f"  {aciklama}{ipucu}: "
    v = (getpass.getpass(istem) if gizli else input(istem)).strip()
    return v or mevcut


def telegram_sohbet_bul(token: str, bekle_sn: int = 120) -> str | None:
    import requests
    base = f"https://api.telegram.org/bot{token}"
    try:
        me = requests.get(f"{base}/getMe", timeout=10).json()
    except Exception as e:
        uyari(f"Telegram'a ulaşılamadı: {e}")
        return None
    if not me.get("ok"):
        uyari("Telegram bot token'ı geçersiz.")
        return None
    ad = me["result"].get("username")
    print(f"\n  📲 Telefonunuzda Telegram'ı açın → @{ad} → BAŞLAT'a (/start) dokunun. {bekle_sn} sn bekleniyor…")
    son = time.time() + bekle_sn
    while time.time() < son:
        try:
            for u in reversed(requests.get(f"{base}/getUpdates", params={"timeout": 10}, timeout=15).json()
                              .get("result", [])):
                m = u.get("message") or {}
                if m.get("chat", {}).get("type") == "private":
                    tamam(f"Sohbet bulundu: {m['chat'].get('first_name', '')}")
                    return str(m["chat"]["id"])
        except Exception:
            time.sleep(3)
    uyari("Mesaj gelmedi; sohbet kimliğini daha sonra 'python3 kurulum.py' ile ekleyebilirsiniz.")
    return None


def pin_kasaya() -> None:
    try:
        import keyring
        keyring.get_keyring()
    except Exception:
        uyari("İşletim sistemi kasası (keyring) yok; e-imza PIN'i kaydedilmedi. "
              "Gerekirse imza anında sorulur ya da EIMZA_PIN ortam değişkeni kullanılır.")
        return
    from config import KEYRING_SERVIS
    v = getpass.getpass("  E-imza PIN'i (yalnızca bu bilgisayarın kasasına yazılır) [Enter = atla]: ").strip()
    if v:
        keyring.set_password(KEYRING_SERVIS, "EIMZA_PIN", v)
        tamam("PIN işletim sistemi kasasına kaydedildi (.env'e yazılmadı).")


def sihirbaz() -> None:
    bilgi("Anahtarlar (yazdıklarınız ekranda görünmez)")
    d = env_oku()
    for k, aciklama, gizli, zorunlu in ALANLAR:
        d[k] = sor(k, aciklama + ("" if zorunlu else " (isteğe bağlı)"), gizli, d.get(k, ""))
    if d.get("TELEGRAM_BOT_TOKEN") and not d.get("TELEGRAM_CHAT_ID"):
        d["TELEGRAM_CHAT_ID"] = telegram_sohbet_bul(d["TELEGRAM_BOT_TOKEN"]) or ""
    env_yaz(d)
    tamam(f"Ayarlar kaydedildi: {ENV}")
    if not TERMUX:
        pin_kasaya()


# ---------------------------------------------------------------- doğrulama
def dogrula() -> bool:
    import requests
    bilgi("Bağlantılar sınanıyor")
    d = {**env_oku(), **{k: v for k, v in os.environ.items() if k in dict((a[0], 1) for a in ALANLAR)}}
    ok = True

    def dene(ad, fn):
        nonlocal ok
        try:
            sonuc = fn()
            tamam(f"{ad}: {sonuc}")
        except Exception as e:
            ok = False
            uyari(f"{ad}: {e}")

    def tt():
        r = requests.get("https://api.ticktick.com/open/v1/project",
                         headers={"Authorization": f"Bearer {d['TICKTICK_TOKEN']}"}, timeout=15)
        r.raise_for_status()
        return f"{len(r.json())} liste"

    def nt():
        r = requests.get("https://api.notion.com/v1/users/me", timeout=15,
                         headers={"Authorization": f"Bearer {d['NOTION_TOKEN']}", "Notion-Version": "2022-06-28"})
        r.raise_for_status()
        return r.json().get("name") or "bağlı"

    def tg():
        r = requests.post(f"https://api.telegram.org/bot{d['TELEGRAM_BOT_TOKEN']}/sendMessage", timeout=15,
                          json={"chat_id": d["TELEGRAM_CHAT_ID"],
                                "text": "✅ Avukat Asistanı kuruldu. Komutlar için /yardim, süre özeti için /bugun."})
        r.raise_for_status()
        return "deneme mesajı gönderildi"

    def gm():
        import imaplib
        m = imaplib.IMAP4_SSL("imap.gmail.com")
        m.login(d["GMAIL_USER"], d["GMAIL_APP_PASS"])
        m.logout()
        return "IMAP girişi başarılı"

    if d.get("TICKTICK_TOKEN"):
        dene("TickTick", tt)
    if d.get("NOTION_TOKEN"):
        dene("Notion", nt)
    if d.get("TELEGRAM_BOT_TOKEN") and d.get("TELEGRAM_CHAT_ID"):
        dene("Telegram", tg)
    if d.get("GMAIL_USER") and d.get("GMAIL_APP_PASS"):
        dene("Gmail", gm)
    return ok


# ---------------------------------------------------------------- arka plan servisi
def _komut() -> list[str]:
    py = sys.executable
    if WINDOWS:
        pyw = Path(py).with_name("pythonw.exe")
        py = str(pyw) if pyw.exists() else py
    return [py, "-u", str(KOK / "izleyici.py"), "--headless"]


def servis_kur() -> None:
    bilgi("Arka plan servisi kuruluyor (açılışta kendiliğinden başlar)")
    komut = _komut()
    if TERMUX:
        boot = Path.home() / ".termux" / "boot"
        boot.mkdir(parents=True, exist_ok=True)
        f = boot / SERVIS_ADI
        f.write_text("#!/data/data/com.termux/files/usr/bin/sh\ntermux-wake-lock\n"
                     f"cd '{KOK}' && nohup {' '.join(komut)} >> '{KOK}/izleyici_stderr.log' 2>&1 &\n")
        f.chmod(0o755)
        subprocess.Popen(["sh", str(f)])
        tamam("Termux:Boot betiği yazıldı ve izleyici başlatıldı. Telefon açılışında başlaması için "
              "F-Droid'den 'Termux:Boot' uygulamasını kurup bir kez açın; pil optimizasyonunu Termux için kapatın.")
    elif WINDOWS:
        tr = subprocess.list2cmdline(komut)
        r = subprocess.run(["schtasks", "/Create", "/F", "/TN", SERVIS_ADI, "/SC", "ONLOGON", "/RL", "LIMITED",
                            "/TR", tr], capture_output=True, text=True)
        if r.returncode == 0:
            subprocess.run(["schtasks", "/Run", "/TN", SERVIS_ADI], capture_output=True)
            tamam("Görev Zamanlayıcı: oturum açılışında başlar (görev adı: avukat-asistani) ve şimdi başlatıldı.")
        else:
            uyari(f"Görev oluşturulamadı: {r.stderr.strip() or r.stdout.strip()}")
    elif MAC:
        plist = Path.home() / "Library/LaunchAgents/tr.avukat.asistan.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        args = "".join(f"<string>{a}</string>" for a in komut)
        plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>tr.avukat.asistan</string>
<key>ProgramArguments</key><array>{args}</array><key>WorkingDirectory</key><string>{KOK}</string>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardErrorPath</key><string>{KOK}/izleyici_stderr.log</string></dict></plist>""")
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        subprocess.run(["launchctl", "load", str(plist)], check=False)
        tamam("launchd ajanı kuruldu ve başlatıldı.")
    else:
        unit = Path.home() / ".config/systemd/user" / f"{SERVIS_ADI}.service"
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text(f"""[Unit]
Description=Avukat Asistanı (UETS/UYAP/TickTick/Notion/Telegram)
After=network-online.target

[Service]
WorkingDirectory={KOK}
ExecStart={' '.join(komut)}
Restart=on-failure
RestartSec=60

[Install]
WantedBy=default.target
""")
        if shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
            r = subprocess.run(["systemctl", "--user", "enable", "--now", SERVIS_ADI], check=False)
            subprocess.run(["loginctl", "enable-linger", getpass.getuser()], capture_output=True)
            (tamam if r.returncode == 0 else uyari)(
                "systemd kullanıcı servisi " + ("etkin" if r.returncode == 0 else "kurulamadı") +
                f" — durum: systemctl --user status {SERVIS_ADI}")
        else:
            uyari(f"systemd yok; servis dosyası yazıldı ({unit}). Elle: {' '.join(komut)}")


def servis_kaldir() -> None:
    if TERMUX:
        (Path.home() / ".termux/boot" / SERVIS_ADI).unlink(missing_ok=True)
        subprocess.run(["pkill", "-f", str(KOK / "izleyici.py")], check=False)
    elif WINDOWS:
        subprocess.run(["schtasks", "/End", "/TN", SERVIS_ADI], capture_output=True)
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", SERVIS_ADI], check=False)
    elif MAC:
        p = Path.home() / "Library/LaunchAgents/tr.avukat.asistan.plist"
        subprocess.run(["launchctl", "unload", str(p)], check=False)
        p.unlink(missing_ok=True)
    else:
        subprocess.run(["systemctl", "--user", "disable", "--now", SERVIS_ADI], check=False)
    tamam("Arka plan servisi kaldırıldı (ayarlar korunuyor).")


def main() -> int:
    ap = argparse.ArgumentParser(description="Avukat Asistanı kurulum sihirbazı")
    ap.add_argument("--dogrula", action="store_true", help="yalnızca bağlantıları sına")
    ap.add_argument("--servis", action="store_true", help="yalnızca arka plan servisini kur")
    ap.add_argument("--kaldir", action="store_true", help="arka plan servisini kaldır")
    ap.add_argument("--bagimlilik-yok", action="store_true", help="pip kurulumunu atla")
    a = ap.parse_args()
    os.chdir(KOK)
    sys.path.insert(0, str(KOK))
    if a.kaldir:
        servis_kaldir()
        return 0
    if a.dogrula:
        return 0 if dogrula() else 1
    if a.servis:
        servis_kur()
        return 0
    print(renk("1", "\n⚖️  Avukat Asistanı kurulumu — " + ("Android/Termux" if TERMUX else platform.system())))
    if not a.bagimlilik_yok:
        bagimliliklar()
    sihirbaz()
    dogrula()
    if input("\n  Arka planda sürekli çalışsın mı (açılışta başlar)? [E/h]: ").strip().lower() in ("", "e", "evet", "y"):
        servis_kur()
    print("\n🎉 Hazır. Telegram'da /yardim yazın. Ayarları değiştirmek için bu komutu yeniden çalıştırın.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
