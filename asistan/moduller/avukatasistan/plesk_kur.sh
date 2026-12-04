#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "⚖️ Avukat Asistanı — Plesk / Linux Sunucu Kurulumu"
echo "Klasör: $APP_DIR"

if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ python3 bulunamadı. Lütfen Python 3.10+ kurun."
  exit 1
fi

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -r requirements.txt sqlalchemy pymysql

mkdir -p veri downloads

CHROME_BIN="$(command -v chromium || command -v chromium-browser || command -v google-chrome || true)"
if [ -z "$CHROME_BIN" ]; then
  echo "⚠️ Chromium/Chrome bulunamadı (UETS için gerekir). Ubuntu/Debian'da: sudo apt install -y chromium-browser chromium-chromedriver"
else
  echo "✅ Tarayıcı bulundu: $CHROME_BIN"
fi

if [ ! -f ".env" ]; then
  echo "⚠️ .env dosyası yok. Tabletteki .env dosyasını $APP_DIR/.env konumuna kopyalayın (chmod 600 .env)."
else
  chmod 600 .env
  .venv/bin/python asistan.py durum || true
fi

cat <<EOF

----------------------------------------------------------------------
Plesk > Zamanlanmış Görevler (Cron) komutu (ör. her 30 dk):
  cd $APP_DIR && .venv/bin/python asistan.py izle --bir-kez --headless >> $APP_DIR/izleyici.log 2>&1

Sürekli arka plan servisi (systemd --user veya root) ile 7/24 izleme (UETS oturumunu sıcak tutar):
  ExecStart=$APP_DIR/.venv/bin/python $APP_DIR/izleyici.py --headless --uets-dk 20 --denetim-dk 120
----------------------------------------------------------------------
EOF
