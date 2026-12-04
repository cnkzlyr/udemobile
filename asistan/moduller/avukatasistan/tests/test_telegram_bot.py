#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import telegram_bot


class TelegramBotTest(unittest.TestCase):
    def test_yetkili_komutlar_ve_otp(self):
        gonderilen = []
        with patch.object(telegram_bot, "gonder", side_effect=lambda m: gonderilen.append(m) or True):
            self.assertEqual(telegram_bot.mesaj_isle("/yardim"), {"uets": False, "denetim": False, "takvim": False})
            self.assertIn("/kontrol", gonderilen[-1])
            self.assertEqual(telegram_bot.mesaj_isle("/commands"), {"uets": False, "denetim": False, "takvim": False})
            self.assertIn("/durum", gonderilen[-1])

            self.assertEqual(telegram_bot.mesaj_isle("/kontrol"), {"uets": True, "denetim": False, "takvim": False})
            self.assertEqual(telegram_bot.mesaj_isle("/denetim"), {"uets": False, "denetim": True, "takvim": False})
            self.assertEqual(telegram_bot.mesaj_isle("/takvim"), {"uets": False, "denetim": False, "takvim": True})

            telegram_bot.mesaj_isle("/durum")
            self.assertIn("Defter:", gonderilen[-1])

    def test_yetkisiz_sohbet_yok_sayilir(self):
        class _SahteResp:
            status_code = 200
            def json(self):
                return {
                    "result": [
                        {"update_id": 10, "message": {"chat": {"id": 999999}, "text": "/kontrol"}},
                        {"update_id": 11, "message": {"chat": {"id": 123456}, "text": "/denetim"}},
                    ]
                }

        eski_token = telegram_bot.CONFIG.get("TELEGRAM_BOT_TOKEN")
        eski_chat = telegram_bot.CONFIG.get("TELEGRAM_CHAT_ID")
        try:
            telegram_bot.CONFIG["TELEGRAM_BOT_TOKEN"] = "tok"
            telegram_bot.CONFIG["TELEGRAM_CHAT_ID"] = "123456"
            telegram_bot._BASLADI = True
            with patch.object(telegram_bot.requests, "get", return_value=_SahteResp()), \
                 patch.object(telegram_bot, "gonder", return_value=True):
                eylem = telegram_bot.komutlari_bekle_ve_isle(sure_sn=1)
                self.assertEqual(eylem, {"uets": False, "denetim": True, "takvim": False})
                self.assertEqual(telegram_bot.guncel_offset_al(), 12)
        finally:
            telegram_bot.CONFIG["TELEGRAM_BOT_TOKEN"] = eski_token
            telegram_bot.CONFIG["TELEGRAM_CHAT_ID"] = eski_chat


if __name__ == "__main__":
    unittest.main()
