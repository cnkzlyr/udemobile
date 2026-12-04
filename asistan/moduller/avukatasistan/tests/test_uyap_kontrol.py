#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uyap_kontrol
import telegram_bot


class UyapKontrolTest(unittest.TestCase):
    def test_yapilan_islem_dilekceyi_tespit_eder_eskiyi_yok_sayar(self):
        gorev = {
            "id": "g1",
            "projectId": "p1",
            "title": "📨 TEBLİGAT - Konya 1. İş - 2022/812 Esas",
            "startDate": "2026-12-01T10:00:00+0300",
        }
        eski_evrak = [{"tarih": "15.10.2026", "tur": "Dilekçe", "aciklama": "Eski dilekçe"}]
        yeni_evrak = [{"tarih": "04.12.2026", "tur": "Cevap Dilekçesi", "aciklama": "Cevap dilekçesi gönderildi"}]
        self.assertIsNone(uyap_kontrol.yapilan_islem_tespiti(gorev, eski_evrak, []))
        bulgu = uyap_kontrol.yapilan_islem_tespiti(gorev, eski_evrak + yeni_evrak, [])
        self.assertIsNotNone(bulgu)
        self.assertIn("Cevap", bulgu["ozet"])

    def test_eimza_yoksa_onaysiz_mobil_imza_gonderilmez(self):
        class _SahteKopru:
            def is_logged_in(self):
                return False
            def kart_takili_mi(self):
                return False
            def login_with_mobil_imza(self, *a, **k):
                raise AssertionError("Onaysız mobil imza çağrılmamalı!")

        with patch.object(uyap_kontrol, "kopru_al", return_value=_SahteKopru()):
            ok, msj, br = uyap_kontrol.uyap_oturum_ac(onay_mobil=False)
            self.assertFalse(ok)
            self.assertIsNone(br)
            self.assertIn("onay", msj.lower())

    def test_eimza_takiliysa_otomatik_girer(self):
        class _SahteKopru:
            def is_logged_in(self):
                return False
            def kart_takili_mi(self):
                return True
            def auto_relogin(self, pin=""):
                return True, f"E-İmza ({len(pin)})"

        with patch.object(uyap_kontrol, "kopru_al", return_value=_SahteKopru()), \
             patch.object(uyap_kontrol, "imza_ayarlari", return_value={"pin": "1234", "tc": "", "gsm": "", "operator": "turkcell"}):
            ok, msj, br = uyap_kontrol.uyap_oturum_ac(onay_mobil=False)
            self.assertTrue(ok)
            self.assertIsNotNone(br)
            self.assertIn("E-İmza", msj)

    def test_acik_gorev_denetimi_butonlu_oneri_ve_erteleme(self):
        with tempfile.TemporaryDirectory() as td:
            eski_v = os.environ.get("UYAP_VERI_DIZINI")
            os.environ["UYAP_VERI_DIZINI"] = td
            try:
                class _SahteBridge:
                    def fetch_all_cases(self, include_closed=True, use_cache=True):
                        return [{"dosyaId": "d1", "birimAdi": "Konya 1. İş Mahkemesi", "dosyaNo": "2022/812", "dosyaDurum": "Açık"}]

                import kimlik
                gorevler = [{
                    "id": "t_1",
                    "projectId": "p_is",
                    "status": 0,
                    "title": "📨 TEBLİGAT - Konya 1. İş - 2022/812 Esas",
                    "startDate": "2026-12-01T10:00:00+0300",
                    "content": kimlik.satir("TEBLİGAT", mahkeme="Konya 1. İş Mahkemesi", esas="2022/812", barkod="5001"),
                }]
                gonderilen = []
                with patch.object(uyap_kontrol, "_uyap_dosya_detay_cek", return_value=(
                    [{"tarih": "04.12.2026", "tur": "İstinaf Dilekçesi", "aciklama": "İstinaf dilekçesi sunuldu"}],
                    [],
                )):
                    oneriler = uyap_kontrol.acik_gorevleri_uyapta_denetle(
                        bridge=_SahteBridge(),
                        gorevler=gorevler,
                        bildir_fn=lambda m, b=None: gonderilen.append((m, b)),
                    )
                self.assertEqual(len(oneriler), 1)
                self.assertEqual(len(gonderilen), 1)
                self.assertEqual(gonderilen[0][1][0][0]["callback_data"], "tt:done:p_is:t_1")

                # Erteleme 30 dk hatırlatmayı susturur
                self.assertTrue(uyap_kontrol.hatirlatma_gerekli_mi(0.0, esik_sn=1800))
                uyap_kontrol.ertele(30)
                self.assertFalse(uyap_kontrol.hatirlatma_gerekli_mi(0.0, esik_sn=1800))
            finally:
                if eski_v is None:
                    os.environ.pop("UYAP_VERI_DIZINI", None)
                else:
                    os.environ["UYAP_VERI_DIZINI"] = eski_v

    def test_telegram_callback_gorevi_tamamlar_ve_reddeder(self):
        with tempfile.TemporaryDirectory() as td:
            eski_v = os.environ.get("UYAP_VERI_DIZINI")
            os.environ["UYAP_VERI_DIZINI"] = td
            try:
                tamamlanan_url = []
                class _Resp:
                    status_code = 200
                with patch.object(telegram_bot, "gonder", return_value=True), \
                     patch.object(telegram_bot.requests, "post", side_effect=lambda u, **k: tamamlanan_url.append(u) or _Resp()):
                    telegram_bot.callback_isle("tt:done:projA:task99")
                    self.assertTrue(any("/project/projA/task/task99/complete" in u for u in tamamlanan_url))
                    telegram_bot.callback_isle("tt:keep:task77")
                    self.assertIn("task77", uyap_kontrol._durum_yukle().get("reddedilen", {}))
            finally:
                if eski_v is None:
                    os.environ.pop("UYAP_VERI_DIZINI", None)
                else:
                    os.environ["UYAP_VERI_DIZINI"] = eski_v


if __name__ == "__main__":
    unittest.main()
