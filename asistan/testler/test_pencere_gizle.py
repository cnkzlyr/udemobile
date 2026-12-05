# -*- coding: utf-8 -*-
"""Windows'ta arka plan alt süreçlerine CREATE_NO_WINDOW eklenir; kullanıcı terminalinde ve diğer OS'lerde dokunulmaz."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pencere_gizle  # noqa: E402


class PencereGizleTest(unittest.TestCase):
    def setUp(self):
        self.asil_init, self.asil_system = subprocess.Popen.__init__, os.system
        pencere_gizle._KURULDU = False

    def tearDown(self):
        subprocess.Popen.__init__, os.system = self.asil_init, self.asil_system
        pencere_gizle._KURULDU = False

    def _kaydedici(self):
        kayit = []
        subprocess.Popen.__init__ = lambda self_, *a, **kw: kayit.append(kw)
        return kayit

    def test_windows_gizli_konsolda_bayrak_eklenir(self):
        kayit = self._kaydedici()
        with mock.patch.object(pencere_gizle.os, "name", "nt"), \
                mock.patch.object(pencere_gizle, "gorunur_konsol_var", return_value=False):
            self.assertTrue(pencere_gizle.kur())
        subprocess.Popen(["x"])
        subprocess.Popen(["x"], creationflags=0x200)
        subprocess.Popen(["x"], creationflags=0x10)  # açıkça yeni konsol: dokunulmaz
        self.assertEqual([k.get("creationflags") for k in kayit], [0x08000000, 0x08000200, 0x10])

    def test_gorunur_terminalde_ve_diger_os_de_kurulmaz(self):
        with mock.patch.object(pencere_gizle.os, "name", "nt"), \
                mock.patch.object(pencere_gizle, "gorunur_konsol_var", return_value=True):
            self.assertFalse(pencere_gizle.kur())
        with mock.patch.object(pencere_gizle.os, "name", "posix"):
            self.assertFalse(pencere_gizle.kur())
        self.assertIs(subprocess.Popen.__init__, self.asil_init)


if __name__ == "__main__":
    unittest.main()
