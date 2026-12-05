import datetime as dt, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sure_motoru as s
D = dt.date

def test_e_tebligat_iki_hafta():
    r = s.hesapla(D(2026, 12, 3), 2, "hafta")
    assert r["teblig"] == D(2026, 12, 8) and r["son_gun"] == D(2026, 12, 22) and r["ic_son_gun"] == D(2026, 12, 18)

def test_hafta_sonu_kaydirma():
    assert s.hesapla(D(2026, 11, 24), 7)["son_gun"] == D(2026, 12, 7)

def test_adli_tatil_hukuk_uzar_ceza_uzamaz():
    assert s.hesapla(D(2026, 7, 10), 2, "hafta", "hukuk")["son_gun"] == D(2026, 9, 7)
    assert s.hesapla(D(2026, 7, 10), 2, "hafta", "ceza")["son_gun"] == D(2026, 7, 29)

def test_bayram_ve_arife():
    r = s.hesapla(D(2026, 5, 14), 8, tur="ceza")  # son gün 27.05 bayram -> 31.05 Paz -> 01.06
    assert r["son_gun"] == D(2026, 6, 1)
    assert any("arife" in u for u in s.hesapla(D(2026, 5, 14), 7, tur="ceza")["uyarilar"])

def test_elden_ay():
    assert s.hesapla(D(2026, 1, 31), 1, "ay", e_tebligat=False)["son_gun"] == D(2026, 3, 2)

def test_komut():
    assert "Yasal son gün: 22.12.2026" in s.komut_coz("03.12.2026 2 hafta hukuk")
    assert "Kullanım" in s.komut_coz("")

def test_telegram_sure_komutu():
    from unittest.mock import patch
    import telegram_bot
    giden = []
    with patch.object(telegram_bot, "gonder", side_effect=lambda m, butonlar=None: giden.append(m) or True):
        telegram_bot.mesaj_isle("/sure 03.12.2026 2 hafta")
        telegram_bot.mesaj_isle("/sure dün")
        telegram_bot.mesaj_isle("/yardim")
    assert "22.12.2026" in giden[0] and "Kullanım" in giden[1] and "/bugun" in giden[2]

def test_izleyici_tek_ornek_kilidi(tmp_path, monkeypatch):
    import subprocess, textwrap
    kod = textwrap.dedent(f"""
        import sys; sys.path.insert(0, {repr(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))})
        import izleyici; izleyici.KILIT = {repr(str(tmp_path / 'k.lock'))}
        f = izleyici.kilit_al(); print('KILIT', flush=True); import time; time.sleep(3)
    """)
    p1 = subprocess.Popen([sys.executable, "-c", kod], stdout=subprocess.PIPE, text=True)
    assert p1.stdout.readline().strip() == "KILIT"
    p2 = subprocess.run([sys.executable, "-c", kod], capture_output=True, text=True, timeout=30)
    p1.wait(timeout=30)
    assert p2.returncode == 1 and "zaten" in p2.stdout
