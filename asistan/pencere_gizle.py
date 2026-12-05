# -*- coding: utf-8 -*-
"""Windows'ta arka plan alt süreçlerinin (python, java, chromedriver, cmd, powershell, taskkill…) SİYAH KONSOL
PENCERESİ açmasını tek yerden engeller.

Sorun: CanEditor sunucusu konsolsuz/gizli çalışır; konsolsuz bir süreç konsol programı başlatınca Windows ona
YENİ ve GÖRÜNÜR bir konsol açar. Her görev turunda (UETS, nöbetçi, Selenium sürücüsü, Java dönüştürücü) ekranda
terminaller beliriyordu. Burada subprocess.Popen'a CREATE_NO_WINDOW eklenir.

- Yalnızca Windows'ta ve süreç GÖRÜNÜR bir konsola bağlı DEĞİLKEN etkindir: kullanıcının kendi terminalinde
  çalışan `caneditor`/`asistan.py` çıktısı bozulmaz.
- Açıkça yeni konsol isteyen (CREATE_NEW_CONSOLE) ya da ayrık (DETACHED_PROCESS) çağrılara dokunulmaz.
- CANASISTAN_KONSOL=1 ile kapatılır (hata ayıklama).
- sitecustomize.py (PYTHONPATH'teki tüm alt süreçler) ve sunucu.py (paketli ikili) tarafından yüklenir.
"""
import os
import subprocess

CREATE_NO_WINDOW = 0x08000000
_YENI_KONSOL = 0x00000010 | 0x00000008  # CREATE_NEW_CONSOLE | DETACHED_PROCESS
_KURULDU = False


def gorunur_konsol_var() -> bool:
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        return bool(hwnd) and bool(ctypes.windll.user32.IsWindowVisible(hwnd))
    except Exception:
        return False


def kur(zorla: bool = False) -> bool:
    """Yamayı kurar; kurulduysa True. Windows dışında hiçbir şey yapmaz."""
    global _KURULDU
    if _KURULDU or os.name != "nt" or os.environ.get("CANASISTAN_KONSOL") == "1":
        return _KURULDU
    if not zorla and gorunur_konsol_var():
        return False
    asil = subprocess.Popen.__init__

    def _init(self, *a, **kw):
        bayrak = kw.get("creationflags", 0) or 0
        if not bayrak & _YENI_KONSOL:
            kw["creationflags"] = bayrak | CREATE_NO_WINDOW
        return asil(self, *a, **kw)

    subprocess.Popen.__init__ = _init
    # os.system / os.popen cmd.exe'yi doğrudan açar: subprocess üzerinden (gizli) yönlendirilir.
    os.system = lambda komut: subprocess.call(komut, shell=True)
    _KURULDU = True
    return True
