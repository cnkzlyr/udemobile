#!/usr/bin/env bash
# ⚖️ Avukat Asistanı — tek satır kurulum (Android/Termux · Linux · macOS)
#   curl -fsSL https://raw.githubusercontent.com/cnkzlyr/udemobile/main/avukat-kur.sh | bash
# Depo büyük (~3 GB) olduğundan yalnızca asistan klasörü indirilir (sparse checkout).
# Yeniden çalıştırmak günceller ve ayarları korur.
set -euo pipefail
HEDEF="${AVUKAT_DIZIN:-$HOME/udemobile}"
DAL="${AVUKAT_DAL:-main}"
ALT="asistan/moduller/avukatasistan"

if [ -n "${PREFIX:-}" ] && [ -d /data/data/com.termux ]; then
  pkg update -y >/dev/null 2>&1 || true
  pkg install -y git python >/dev/null
  [ -d "$HOME/storage" ] || termux-setup-storage || true
else
  for k in git python3; do command -v $k >/dev/null || { echo "Önce '$k' kurun (örn. sudo apt install git python3 python3-pip)"; exit 1; }; done
fi

if [ -d "$HEDEF/.git" ]; then
  git -C "$HEDEF" fetch --depth 1 origin "$DAL" && git -C "$HEDEF" checkout -q -B "$DAL" FETCH_HEAD
else
  git clone --depth 1 --filter=blob:none --sparse -b "$DAL" https://github.com/cnkzlyr/udemobile "$HEDEF"
  git -C "$HEDEF" sparse-checkout set "$ALT" asistan/moduller/evrak
fi

cd "$HEDEF/$ALT"
PY=python3; command -v python3 >/dev/null || PY=python
mkdir -p "$HOME/.local/bin" 2>/dev/null || true
BIN="${PREFIX:-$HOME/.local}/bin/avukat"
cat > "$BIN" <<SH
#!/usr/bin/env bash
cd "$HEDEF/$ALT" && exec $PY asistan.py "\$@"
SH
chmod +x "$BIN"
exec $PY kurulum.py < /dev/tty
