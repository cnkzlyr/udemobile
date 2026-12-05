#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Google Drive kalıcı tebligat arşivi, geçmiş 100 tebligat ve master CSV testleri."""

import csv
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import csv_parser
import drive_arsiv
import telegram_bot


class _FakeResp:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data or {"status": "success", "url": "https://drive.google.com/file/d/test123/view"}

    def json(self):
        return self._data


class DriveArsivTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.arsiv_dir = os.path.join(self._tmp.name, "Tebligat_Arsivi")
        self._env = patch.dict(
            os.environ,
            {
                "UETS_ARSIV_DIR": self.arsiv_dir,
                "DRIVE_WEBHOOK": "https://script.google.com/macros/s/test/exec",
                "GOOGLE_DRIVE_DIR": "",
            },
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _ornek_tebligat(self, barcode="5003329990001", eyp=None, ekler=None):
        return {
            "barcode": barcode,
            "uets_no": "uets-test-1",
            "court": "Ankara 1. Asliye Hukuk Mahkemesi",
            "esas_no": "2026/101",
            "gonderen": "ADALET BAKANLIĞI",
            "konu_raw": "Tebligat Konusu",
            "deadlines": {
                "gelis_str": "01.11.2026 10:15",
                "teblig_str": "06.11.2026",
                "target_str": "20.11.2026",
                "target_label": "14 Günlük Yasal Süre",
                "d7_str": "13.11.2026",
                "d14_str": "20.11.2026",
            },
            "parties": [
                {"rol": "DAVACI", "adi": "ALİ YILMAZ"},
                {"rol": "DAVALI", "adi": "ABC A.Ş."},
                {"rol": "Vekil", "adi": "CAN KIZILYAR"},
                {"rol": "Vekil", "adi": "CAN KIZILYAR"},
            ],
            "documents": [
                {"name": "ustyazi.pdf", "doc_type": "Üst Yazı", "hearing_date": "15.01.2027", "hearing_time": "09:30"},
                {"name": "Ek_1.pdf", "doc_type": "Dilekçe", "hearing_date": "", "hearing_time": ""},
            ],
            "extracted_paths": ekler or [],
            "eyp_path": eyp or "",
            "client_tag": "aliyilmaz",
            "notion_url": "https://www.notion.so/test-card",
            "ticktick_id": "tt-task-123",
        }

    def test_webhook_bul_ortam_degiskeni(self):
        wh, ldir = drive_arsiv.webhook_bul()
        self.assertEqual(wh, "https://script.google.com/macros/s/test/exec")
        self.assertEqual(ldir, "")

    def test_tebligat_arsivle_eyp_ek_bilgi_csv_ve_mukerrer_yuklemeyi_onler(self):
        eyp_src = os.path.join(self._tmp.name, "paket.eyp")
        pdf1 = os.path.join(self._tmp.name, "ustyazi.pdf")
        pdf2 = os.path.join(self._tmp.name, "Ek_1.pdf")
        for p, body in ((eyp_src, b"EYP_ZIP_BYTES"), (pdf1, b"%PDF-1"), (pdf2, b"%PDF-2")):
            Path(p).write_bytes(body)

        calls = []

        def fake_post(url, json=None, timeout=None):
            calls.append((url, json["folder_path"], json["filename"]))
            return _FakeResp()

        with patch("drive_arsiv.requests.post", side_effect=fake_post):
            res1 = drive_arsiv.tebligat_arsivle(
                self._ornek_tebligat(eyp=eyp_src, ekler=[pdf1, pdf2]),
                eyp_path=eyp_src,
                drive_gonder=True,
                csv_guncelle=True,
            )

        self.assertTrue(res1["tamam"])
        self.assertTrue(res1["drive_tamam"])
        kl = Path(res1["yerel_klasor"])
        self.assertTrue((kl / "5003329990001.eyp").is_file())
        self.assertTrue((kl / "ekler" / "ustyazi.pdf").is_file())
        self.assertTrue((kl / "ekler" / "Ek_1.pdf").is_file())
        self.assertTrue((kl / "bilgi.json").is_file())

        bilgi = json.loads((kl / "bilgi.json").read_text(encoding="utf-8"))
        self.assertEqual(bilgi["barkod"], "5003329990001")
        self.assertEqual(bilgi["ticktick_id"], "tt-task-123")
        self.assertIn("ekler/ustyazi.pdf", res1.get("drive_linkleri", {}))
        self.assertIn("ekler/ustyazi.pdf", drive_arsiv.drive_linkleri_getir("5003329990001"))

        import ticktick_sync
        import ticktick_web
        kirli = (
            "🔖 KİMLİK · TEBLİGAT\n\n"
            "📁 **Cihazdaki Dosya Yolu:**\n`/sdcard/Download/UETS_Arsivi/x`\n\n"
            "☁️ **Google Drive Evrakları:**\n- 📄 [ustyazi.pdf](https://drive.google.com/file/d/test123/view)\n\n"
            "![file](abc/ustyazi.pdf)\n\n"
            "⚠️ **NOT:** EYP ekleri henüz indirilmedi.\n"
        )
        temiz = ticktick_sync._tebligat_icerigini_temizle(kirli)
        self.assertNotIn("Cihazdaki Dosya Yolu", temiz)
        self.assertNotIn("Google Drive Evrakları", temiz)
        self.assertNotIn("EYP ekleri henüz indirilmedi", temiz)
        self.assertIn("![file](abc/ustyazi.pdf)", temiz)

        # ticktick_web doğrudan yükleme mock testi
        with patch.object(ticktick_web, "oturum_cerez_al", return_value="fake_cookie"), \
             patch("ticktick_web.requests.post", return_value=_FakeResp(data={"id": "att999", "fileName": "ustyazi.pdf"})):
            task = {"id": "t1", "projectId": "p1", "parentId": None, "content": "🔖 KİMLİK\n"}
            guncellenen = []
            ok_w, n_w = ticktick_web.goreve_ekleri_yukle(task, [pdf1], lambda *a, **kw: guncellenen.append(kw.get("content")))
            self.assertTrue(ok_w)
            self.assertEqual(n_w, 1)
            self.assertIn("![file](att999/ustyazi.pdf)", task["content"])

        # Drive'a 4 dosya + 1 master CSV yüklenmiş olmalı
        yuklenen_adlar = [c[2] for c in calls]
        self.assertIn("5003329990001.eyp", yuklenen_adlar)
        self.assertIn("ustyazi.pdf", yuklenen_adlar)
        self.assertIn("Ek_1.pdf", yuklenen_adlar)
        self.assertIn("bilgi.json", yuklenen_adlar)
        self.assertIn("UETS_Tum_Tebligatlar_Detay.csv", yuklenen_adlar)

        # CSV 24 sütun, tekrarlı Vekil tekleştirilmiş
        csv_p = Path(self.arsiv_dir) / "UETS_Tum_Tebligatlar_Detay.csv"
        with open(csv_p, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]), 24)
        self.assertEqual(rows[0]["Vekiller"], "CAN KIZILYAR")
        self.assertEqual(rows[0]["Drive_Tamam"], "Evet")
        self.assertEqual(rows[0]["Notion_URL"], "https://www.notion.so/test-card")

        self.assertTrue(drive_arsiv.arsivde_mevcut_mu("5003329990001", drive_kontrol=True))

        # İkinci çalışmada mevcut dosyalar tekrar yüklenmemeli (yalnız CSV güncellenebilir veya atlanır)
        calls.clear()
        with patch("drive_arsiv.requests.post", side_effect=fake_post):
            drive_arsiv.tebligat_arsivle(
                self._ornek_tebligat(eyp=eyp_src, ekler=[pdf1, pdf2]),
                eyp_path=eyp_src,
                drive_gonder=True,
                csv_guncelle=False,
            )
        self.assertEqual(calls, [])

    def test_parse_csv_file_tumunu_al_30_gun_sinirini_asar(self):
        eski_tarih = (dt.date.today() - dt.timedelta(days=90)).strftime("%d.%m.%Y 10:00")
        csv_p = os.path.join(self._tmp.name, "eski_100.csv")
        with open(csv_p, "w", encoding="utf-8-sig", newline="") as f:
            f.write('"Alındı"\n')
            w = csv.writer(f, delimiter=";")
            w.writerow(["Gönderen", "Konu", "Durumu", "Teslim Tarihi", "Silineceği Tarih", "Boyut", "UETS No"])
            for i in range(105):
                w.writerow([
                    "ADALET BAKANLIĞI",
                    f"Ankara 1. Asliye Hukuk Mahkemesi [2025/{i+1}] [Ankara 1. Asliye Hukuk Mahkemesi-500332000{i:04d}-0-2025/{i+1}]",
                    "Okundu",
                    eski_tarih,
                    "",
                    "10 KB",
                    f"uets-{i}",
                ])

        sinirli = csv_parser.parse_csv_file(csv_p, tumunu_al=False)
        tumu = csv_parser.parse_csv_file(csv_p, tumunu_al=True)
        self.assertEqual(len(sinirli), 0)
        self.assertEqual(len(tumu), 105)

    def test_arsiv_100_senkronize_et_eksik_indirir_tekrar_atlar(self):
        eski_tarih = (dt.date.today() - dt.timedelta(days=45)).strftime("%d.%m.%Y 11:20")
        csv_p = os.path.join(self._tmp.name, "tebligatlar.csv")
        with open(csv_p, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Gönderen", "Konu", "Durumu", "Teslim Tarihi", "Silineceği Tarih", "Boyut", "UETS No"])
            w.writerow([
                "ADALET BAKANLIĞI",
                "İstanbul 2. İş Mahkemesi [2024/55] [İstanbul 2. İş Mahkemesi-5003328881111-0-2024/55]",
                "Okundu",
                eski_tarih,
                "",
                "12 KB",
                "uets-888",
            ])

        eyp_src = os.path.join(self._tmp.name, "888.eyp")
        pdf1 = os.path.join(self._tmp.name, "karar.pdf")
        Path(eyp_src).write_bytes(b"EYP")
        Path(pdf1).write_bytes(b"%PDF")

        indir_sayaci = []

        def fake_indir(item):
            indir_sayaci.append(item["barcode"])
            return eyp_src

        def fake_parse_eyp(yol, extract_files=True, **kwargs):
            return {
                "parties": [{"rol": "DAVACI", "adi": "VELİ KARA"}],
                "documents": [{"name": "karar.pdf", "doc_type": "Karar", "hearing_date": "", "hearing_time": ""}],
                "extracted_paths": [pdf1],
            }

        with patch("drive_arsiv.requests.post", return_value=_FakeResp()), \
             patch("eyp_parser.scan_all_eyp_files", return_value=[]), \
             patch("eyp_parser.parse_eyp_file", side_effect=fake_parse_eyp):
            s1 = drive_arsiv.arsiv_100_senkronize_et(csv_p, count=100, eyp_indir_fn=fake_indir, drive_gonder=True)
            s2 = drive_arsiv.arsiv_100_senkronize_et(csv_p, count=100, eyp_indir_fn=fake_indir, drive_gonder=True)

        self.assertEqual(indir_sayaci, ["5003328881111"])
        self.assertEqual(s1["arsivlenen"], 1)
        self.assertEqual(s1["drive_tamam"], 1)
        self.assertEqual(s2["atlanan_tam"], 1)
        self.assertEqual(s2["arsivlenen"], 0)
        self.assertEqual(drive_arsiv.ozet_durum()["drive_tamam"], 1)

    def test_telegram_arsiv_komut_ve_callback(self):
        with patch("telegram_bot.gonder"), \
             patch("telegram_bot._uyap_arka_planda_calistir") as mock_bg:
            e1 = telegram_bot.mesaj_isle("/arsiv")
            e2 = telegram_bot.callback_isle("uyap:arsiv")
        self.assertEqual(mock_bg.call_count, 2)
        self.assertFalse(e1["uets"])
        self.assertFalse(e2["uets"])


if __name__ == "__main__":
    unittest.main()
