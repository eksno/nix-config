---
type: project
title: Waybar process is named .waybar-wrapped
created: 2026-12-12
---

On NixOS the waybar binary is wrapped, so `/proc/<pid>/comm` is `.waybar-wrapped`.
`pkill -x waybar` / `pgrep -x waybar` match nothing and fail silently (rc=1).

- Substring match works: `pkill -SIGUSR1 waybar` (what the Super+B bind uses).
- Exact match needs: `pkill --signal USR2 -x '\.?waybar(-wrapped)?'`.
- `SIGUSR2` reloads config + style in place; `RTMIN+N` refreshes a custom module with `"signal": N`.

Found 2026-12-12 while adding `dotfiles/default/waybar/scripts/recorder.sh`: a reload
"succeeded" with no effect because the signal never reached the process. Confirm a reload
by checking the module scripts' start times (`ps -o lstart --ppid <waybar pid>`).
