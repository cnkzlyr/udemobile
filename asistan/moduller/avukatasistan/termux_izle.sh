#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

APP_DIR="/data/data/com.termux/files/home/avukatasistan"
LOCK_FILE="/data/data/com.termux/files/home/.avukat_izleyici.lock"
PAUSE_FILE="/data/data/com.termux/files/home/.avukat_izleyici_duraklatildi"
LOG_FILE="$APP_DIR/izleyici.log"
OUT_LOG="$APP_DIR/izleyici_stderr.log"
PY_BIN="${PY_BIN:-python3}"

_is_running() {
  if command -v flock >/dev/null 2>&1 && [ -f "$LOCK_FILE" ]; then
    if flock -n "$LOCK_FILE" true 2>/dev/null; then
      return 1
    fi
    return 0
  fi
  pgrep -f "$APP_DIR/izleyici.py" >/dev/null 2>&1
}

_start() {
  rm -f "$PAUSE_FILE"
  if _is_running; then
    echo "🛰️ Avukat Asistanı izleyici zaten çalışıyor (30 dk UETS / 120 dk denetim)."
    return 0
  fi
  cd "$APP_DIR"
  command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock || true
  if command -v setsid >/dev/null 2>&1; then
    setsid "$PY_BIN" -u "$APP_DIR/izleyici.py" --headless --uets-dk 30 --denetim-dk 120 >> "$OUT_LOG" 2>&1 < /dev/null &
  else
    nohup "$PY_BIN" -u "$APP_DIR/izleyici.py" --headless --uets-dk 30 --denetim-dk 120 >> "$OUT_LOG" 2>&1 < /dev/null &
  fi
  sleep 1
  if _is_running; then
    echo "✅ 30 dakikalık Termux izleyici başlatıldı (kayıt: $LOG_FILE)"
  else
    echo "❌ İzleyici başlatılamadı; son satırlar:"
    tail -n 20 "$OUT_LOG" "$LOG_FILE" 2>/dev/null || true
    return 1
  fi
}

_stop() {
  touch "$PAUSE_FILE"
  local pids
  pids=$(pgrep -f "$APP_DIR/izleyici.py" || true)
  if [ -n "$pids" ]; then
    kill $pids 2>/dev/null || true
    sleep 2
    pkill -9 -f "$APP_DIR/izleyici.py" 2>/dev/null || true
    echo "🛑 İzleyici durduruldu (PID: $pids)."
  else
    echo "ℹ️ Çalışan izleyici yok."
  fi
  pkill -f -- "--user-data-dir=/data/data/com.termux/files/home/.uets_browser_profile" 2>/dev/null || true
  rm -f /data/data/com.termux/files/home/.uets_browser_profile/Singleton* 2>/dev/null || true
  command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock || true
}

_status() {
  if _is_running; then
    local pids
    pids=$(pgrep -f "$APP_DIR/izleyici.py" | tr '\n' ' ' || true)
    if [ -f "$PAUSE_FILE" ]; then
      echo "⏸️ İzleyici DURDURULDU (Telegram bot dinlemede, TickTick/UETS yazma kapalı) [PID: ${pids:-kilitli}]"
    else
      echo "✅ İzleyici AKTİF (her 30 dk UETS + her 120 dk TickTick/Notion denetim) [PID: ${pids:-kilitli}]"
    fi
  else
    echo "⏸️ İzleyici ÇALIŞMIYOR (başlatmak için: avukat-izle start)"
  fi
  if [ -f "$LOG_FILE" ]; then
    echo "--- Son kayıtlar ($LOG_FILE) ---"
    tail -n 15 "$LOG_FILE"
  fi
}

case "${1:-status}" in
  ensure)
    if [ ! -f "$PAUSE_FILE" ] && ! _is_running; then
      _start >/dev/null 2>&1 || true
    fi
    ;;
  start)
    _start
    ;;
  stop)
    _stop
    ;;
  restart)
    _stop
    _start
    ;;
  status)
    _status
    ;;
  log|logs)
    touch "$LOG_FILE"
    tail -n 50 -f "$LOG_FILE"
    ;;
  *)
    echo "Kullanım: avukat-izle {start|stop|restart|status|log|ensure}"
    exit 2
    ;;
esac
