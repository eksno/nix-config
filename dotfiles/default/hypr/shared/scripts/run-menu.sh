#!/usr/bin/env bash
# Super-key run menu with a Google-style live calculator.
#
# One box: type a command and Enter runs it (as before), or type maths
# ("38/4", "sqrt(2)*pi", "5 ft to cm", "100 usd to mxn") and the answer shows
# live as the top row ("= 9.5"). Enter on that row copies it.
#
# Needs the patched rofi + rofi-calc from system/users/jorge/programs/rofi.nix
# (stock combi mode doesn't feed input to rofi-calc). Until that generation is
# switched in, fall back to the old plain tofi-run menu.

theme="$HOME/.config/rofi/run-menu.rasi"

if ! command -v rofi >/dev/null 2>&1 || [ ! -e "$theme" ]; then
  exec sh -c "$(tofi-run)"
fi

# Open on the focused monitor (rofi otherwise picks one itself).
mon=$(hyprctl -j activeworkspace | sed -n 's/.*"monitor": "\(.*\)",*/\1/p')

exec rofi -show combi -theme "$theme" ${mon:+-m "$mon"} \
  -no-history -no-show-match -no-sort \
  -calc-command "printf %s '{result}' | wl-copy && notify-send -t 1500 'Copied' '{result}'"
