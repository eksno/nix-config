#!/usr/bin/env bash
# Waybar screen recorder (Loom stand-in) built on wl-screenrec.
#
#   recorder.sh status      JSON for the waybar module (polled every second)
#   recorder.sh toggle      start a full-screen recording of the focused
#                           monitor, or stop the one in progress
#   recorder.sh region      pick a region with slurp and record it, or stop
#   recorder.sh mic         toggle microphone capture for the next recording
#
# Recordings land in $SCREENREC_DIR (default ~/Videos/Recordings). On stop the
# file path is copied to the clipboard and shown in a notification.
#
# NOT `set -e`: status is polled forever and must never die on a stale pidfile.
set -uo pipefail

OUT_DIR="${SCREENREC_DIR:-$HOME/Videos/Recordings}"
RUN_DIR="${XDG_RUNTIME_DIR:-/tmp}/screenrec"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/screenrec"
PID_FILE="$RUN_DIR/pid"
FILE_FILE="$RUN_DIR/file"
START_FILE="$RUN_DIR/start"
LOG_FILE="$RUN_DIR/log"
MIC_FILE="$STATE_DIR/mic"
# Nix wraps the binary, so the process is named .waybar-wrapped, not waybar.
WAYBAR_SIGNAL=8

# Font Awesome glyphs (present in every Nerd Font)
ICON_CAM=$''
ICON_REC=$''
ICON_MIC=$''
ICON_MIC_OFF=$''

mkdir -p "$RUN_DIR" "$STATE_DIR"

refresh() { pkill --signal RTMIN+"$WAYBAR_SIGNAL" -x '\.?waybar(-wrapped)?' 2>/dev/null || true; }

mic_on() { [ "$(cat "$MIC_FILE" 2>/dev/null || echo on)" = "on" ]; }

recording_pid() {
  local pid
  pid=$(cat "$PID_FILE" 2>/dev/null) || return 1
  [ -n "$pid" ] && [ "$(cat "/proc/$pid/comm" 2>/dev/null)" = "wl-screenrec" ] || return 1
  echo "$pid"
}

status() {
  local mic="$ICON_MIC" mic_txt="on"
  mic_on || { mic="$ICON_MIC_OFF"; mic_txt="off"; }
  if recording_pid >/dev/null; then
    local start now secs
    start=$(cat "$START_FILE" 2>/dev/null || date +%s)
    now=$(date +%s)
    secs=$((now - start))
    printf '{"text": "%s %02d:%02d %s", "class": "recording", "tooltip": "Recording to %s\\nClick: stop and save"}\n' \
      "$ICON_REC" $((secs / 60)) $((secs % 60)) "$mic" "$(cat "$FILE_FILE" 2>/dev/null)"
  else
    printf '{"text": "%s %s", "class": "idle", "tooltip": "Screen recorder (mic %s)\\nClick: record screen\\nRight-click: record region\\nMiddle-click: toggle mic\\nSaves to %s"}\n' \
      "$ICON_CAM" "$mic" "$mic_txt" "$OUT_DIR"
  fi
}

stop() {
  local pid="$1" file
  file=$(cat "$FILE_FILE" 2>/dev/null)
  # SIGINT lets wl-screenrec flush and finalize the container.
  kill -INT "$pid" 2>/dev/null
  for _ in $(seq 100); do
    [ -d "/proc/$pid" ] || break
    sleep 0.1
  done
  rm -f "$PID_FILE" "$START_FILE"
  refresh
  if [ -s "$file" ]; then
    wl-copy -- "$file" 2>/dev/null || true
    notify-send -a "Screen recorder" "Recording saved" \
      "$file ($(du -h "$file" | cut -f1))\nPath copied to clipboard"
  else
    notify-send -u critical -a "Screen recorder" "Recording failed" \
      "$(tail -n 5 "$LOG_FILE" 2>/dev/null)"
  fi
}

start() {
  local mode="$1" target=() file audio=()
  if [ "$mode" = "region" ]; then
    local geom
    geom=$(slurp) || exit 0
    [ -n "$geom" ] || exit 0
    target=(-g "$geom")
  else
    local out
    out=$(hyprctl monitors -j | jq -r '.[] | select(.focused) | .name')
    [ -n "$out" ] && target=(-o "$out")
  fi

  mkdir -p "$OUT_DIR"
  file="$OUT_DIR/recording_$(date +%Y-%m-%d_%H-%M-%S).mp4"
  mic_on && audio=(--audio)

  # Fragmented MP4: a normal MP4 only becomes playable once the recorder exits
  # cleanly, so a compositor crash mid-recording would lose everything.
  setsid -f wl-screenrec "${target[@]}" "${audio[@]}" \
    --codec avc --low-power=off --max-fps 30 -b "1 MB" \
    --ffmpeg-muxer-options "movflags=frag_keyframe+empty_moov+default_base_moof" \
    -f "$file" >"$LOG_FILE" 2>&1 </dev/null

  # setsid -f forks, so find the recorder by the file it is writing.
  local pid=""
  for _ in $(seq 20); do
    pid=$(pgrep -n -u "$UID" -f -- "^wl-screenrec .*$file" 2>/dev/null) && break
    sleep 0.05
  done
  sleep 0.7
  if [ -z "$pid" ] || [ ! -d "/proc/$pid" ]; then
    notify-send -u critical -a "Screen recorder" "Could not start recording" \
      "$(tail -n 5 "$LOG_FILE" 2>/dev/null)"
    rm -f "$file"
    exit 1
  fi
  echo "$pid" >"$PID_FILE"
  echo "$file" >"$FILE_FILE"
  date +%s >"$START_FILE"
  refresh
}

case "${1:-status}" in
  status) status ;;
  toggle | region)
    if pid=$(recording_pid); then stop "$pid"; else start "$1"; fi
    ;;
  mic)
    if recording_pid >/dev/null; then
      notify-send -a "Screen recorder" "Mic setting is locked while recording"
    else
      if mic_on; then echo off >"$MIC_FILE"; else echo on >"$MIC_FILE"; fi
      refresh
    fi
    ;;
  *)
    echo "usage: $0 {status|toggle|region|mic}" >&2
    exit 2
    ;;
esac
