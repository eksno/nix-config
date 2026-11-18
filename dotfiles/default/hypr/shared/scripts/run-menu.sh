#!/usr/bin/env bash
# Super-key run menu with a Google-style live calculator.
#
# One box: type a command and Enter runs it, or type maths ("38/4",
# "sqrt(2)*pi", "5 ft to cm", "100 usd to mxn") and the answer shows live as
# the top row ("= 9.5"). Enter on that row copies it.
#
# Needs the patched rofi + rofi-calc from system/users/jorge/programs/rofi.nix
# (stock combi mode doesn't feed input to rofi-calc).
#
# Toggle: pressing Super again closes it. Uses rofi's own pidfile instead of
# pkill, which costs ~120ms per call here (scans every /proc entry) and made
# the menu feel laggy.

pidfile="${XDG_RUNTIME_DIR:-/run/user/$UID}/rofi.pid"
# (rofi writes the pid without a trailing newline, so `read` would fail.)
pid=$(<"$pidfile") 2>/dev/null
if [ -n "$pid" ] && [ "$(<"/proc/$pid/comm")" = rofi ] 2>/dev/null; then
  kill "$pid"
  exit 0
fi

# Open on the focused monitor (rofi otherwise picks one itself).
mon=$(hyprctl -j activeworkspace | sed -n 's/.*"monitor": "\(.*\)",*/\1/p')

exec rofi -show combi -theme "$HOME/.config/rofi/run-menu.rasi" ${mon:+-m "$mon"} \
  -no-history -no-show-match -no-sort \
  -calc-command "printf %s '{result}' | wl-copy && notify-send -t 1500 'Copied' '{result}'"
