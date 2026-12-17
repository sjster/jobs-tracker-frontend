#!/bin/bash
# Run Job Saver on this Mac as a launchd service, reachable from the local network only.
#
#   ./deploy.sh            install or update, then start
#   ./deploy.sh status     is it running?
#   ./deploy.sh logs       follow the log
#   ./deploy.sh stop       stop until next login or next ./deploy.sh
#   ./deploy.sh uninstall  stop and remove the service and the installed copy
#
# Options (environment variables): PORT=5055  BIND_IP=<detected LAN address>  APP_DIR=~/job-saver  DRY_RUN=1
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
LABEL="local.job-saver"
APP_DIR="${APP_DIR:-$HOME/job-saver}"   # not under Documents/Desktop/Downloads: macOS blocks services from reading those
PLIST="${PLIST:-$HOME/Library/LaunchAgents/$LABEL.plist}"
LOG="$APP_DIR/server.log"
PORT="${PORT:-5055}"
DOMAIN="gui/$(id -u)"

die() { echo "error: $*" >&2; exit 1; }

stop_service() {
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || return 0
    sleep 1
  done
}

case "${1:-install}" in
  status)
    launchctl print "$DOMAIN/$LABEL" 2>/dev/null | grep -E "state =|pid =|last exit" || echo "not running"
    exit 0 ;;
  logs)      exec tail -n 50 -f "$LOG" ;;
  stop)      stop_service; echo "stopped"; exit 0 ;;
  uninstall)
    [[ -f "$APP_DIR/.installed-by-deploy" ]] || die "$APP_DIR was not installed by this script; not removing it"
    stop_service; rm -f "$PLIST"; rm -rf "$APP_DIR"; echo "removed"; exit 0 ;;
  install)   ;;
  *)         die "unknown command: $1" ;;
esac

# ---- checks ----
[[ "$(uname)" == "Darwin" ]] || die "this script is for macOS"
UV="$(command -v uv)" || die "uv is not installed: https://docs.astral.sh/uv/"
[[ -f "$SRC/.env" ]] || die "no .env in $SRC (copy .env.example and fill it in)"
for key in SUPABASE_URL APP_USERNAME APP_PASSWORD_HASH SECRET_KEY OPENCODE_GO_API_KEY; do
  grep -qE "^$key=.+" "$SRC/.env" || die "$key is missing from .env"
done
grep -qE "^SUPABASE_(SECRET|SERVICE)_KEY=.+" "$SRC/.env" || die "SUPABASE_SECRET_KEY is missing from .env"
grep -qE "^COOKIE_SECURE=1" "$SRC/.env" && die "COOKIE_SECURE=1 needs HTTPS; set it to 0 or you cannot log in"

if [[ -z "${BIND_IP:-}" ]]; then
  iface="$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')"
  BIND_IP="$(ipconfig getifaddr "$iface" 2>/dev/null)" || die "no LAN address found; set BIND_IP=..."
fi
# only private (or loopback) addresses, never a public one or 0.0.0.0
[[ "$BIND_IP" =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.) ]] || die "$BIND_IP is not a private address"

[[ -d "$APP_DIR" && ! -f "$APP_DIR/.installed-by-deploy" && -n "$(ls -A "$APP_DIR")" ]] \
  && die "$APP_DIR exists and was not created by this script; choose another APP_DIR"

# ---- install ----
echo "Installing to $APP_DIR"
mkdir -p "$APP_DIR/templates" "$(dirname "$PLIST")"
touch "$APP_DIR/.installed-by-deploy"
cp "$SRC/app.py" "$SRC/vision.py" "$SRC/pyproject.toml" "$APP_DIR/"
[[ -f "$SRC/uv.lock" ]] && cp "$SRC/uv.lock" "$APP_DIR/"
cp "$SRC"/templates/*.html "$APP_DIR/templates/"
install -m 600 "$SRC/.env" "$APP_DIR/.env"
"$UV" sync --quiet --project "$APP_DIR"

# caffeinate -s stops the Mac from idle-sleeping while it is on mains power
cat > "$PLIST" <<PLIST_END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-s</string>
    <string>$APP_DIR/.venv/bin/gunicorn</string>
    <string>--workers</string><string>1</string>
    <string>--threads</string><string>8</string>
    <string>--timeout</string><string>90</string>
    <string>--bind</string><string>$BIND_IP:$PORT</string>
    <string>app:app</string>
  </array>
  <key>WorkingDirectory</key><string>$APP_DIR</string>
  <key>EnvironmentVariables</key><dict>
    <key>OBJC_DISABLE_INITIALIZE_FORK_SAFETY</key><string>YES</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
PLIST_END
plutil -lint "$PLIST" >/dev/null

if [[ "${DRY_RUN:-}" == "1" ]]; then
  echo "dry run: files and $PLIST written, service not started"; exit 0
fi

stop_service
launchctl bootstrap "$DOMAIN" "$PLIST"

for _ in $(seq 1 20); do
  if curl -fs -m 2 -o /dev/null "http://$BIND_IP:$PORT/login"; then
    echo "Running: http://$BIND_IP:$PORT"
    exit 0
  fi
  sleep 1
done
die "the service did not answer; see $LOG"
