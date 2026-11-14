#!/usr/bin/env bash
# Super-key run menu with Google-style calculator.
#
#   - Input whose first word is a command on $PATH  -> launched (old behaviour).
#   - Anything else (e.g. "38/4", "sqrt(2)*pi", "20% of 150", "5 ft to cm")
#     -> evaluated with qalc and shown back in tofi as "38/4 = 9.5".
#     Enter copies the result to the clipboard; Esc dismisses.
#
# Falls back to python3 for plain arithmetic if qalc isn't installed yet.

font=/usr/share/fonts/noto/NotoSansMono-Regular.ttf

input=$(tofi-run --font "$font" --require-match=false) || exit 0
[ -z "${input// }" ] && exit 0

first=${input%% *}
if command -v -- "$first" >/dev/null 2>&1; then
  exec setsid -f sh -c "$input"
fi

if command -v qalc >/dev/null 2>&1; then
  result=$(qalc -t -- "$input" 2>&1)
else
  result=$(python3 -I -c '
import math, sys
expr = sys.argv[1].replace("^", "**")
ns = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
try:
    r = eval(expr, {"__builtins__": {}}, ns)
    print(int(r) if isinstance(r, float) and r.is_integer() else r)
except Exception as e:
    print(f"error: {e}")
' "$input")
fi

[ -z "$result" ] && exit 0

sel=$(printf '%s\n' "$result" | tofi --font "$font" \
  --prompt-text "$input = " --require-match=false) || exit 0
[ -n "$sel" ] && printf '%s' "$sel" | wl-copy
