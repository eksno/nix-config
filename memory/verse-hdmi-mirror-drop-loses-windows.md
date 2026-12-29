---
type: project
title: verse — windows never map after eDP-1 starts mirroring the TV; hyprctl -a clients crashes Hyprland
created: 2026-09-26
---

# verse: mirror setup leaves focus on the mirror → new windows never map (fix landed 2026-09-29, pending a real TV test)

**Cause:** `CMonitor::setMirror` focuses `monitors().front()` = eDP-1, a mirror with no
workspace; `mapWindow` aborts ("no valid monitor/workspace") and never retries. Also: on TV disconnect, `onDisconnect` finds no backup
monitor (mirrors are excluded from `monitors()`), so the TV's workspaces lose their monitor
("Workspace has no monitor"). Both fixed by `repair_mirror_state` in
`hosts/verse/default/monitor.lua`. The HDMI drop only made it visible.
Full diagnosis: FIXES.md `2026-09-29 verse-mirror-focus-on-mirror-aborts-window-map`.

## Setup (intentional — do not flip)
`dotfiles/default/hypr/hosts/verse/default/monitor.lua`: HDMI-A-1 (TV, 4K60) is the mirror
**source**, eDP-1 mirrors it. The operator wants the letterbox on the laptop, not the TV.
So all workspaces live on HDMI-A-1 while it is connected.

## Symptom
When HDMI-A-1 disconnects (cable pull OR a spontaneous link drop shortly after login —
seen on 3 consecutive boots), every window that existed at that moment becomes
`mapped:false`, `workspace -1`, `monitor -1` in `hyprctl -a clients`. The process keeps
running with no window. Discord is single-instance, so relaunching does nothing.
Windows opened after the drop are fine. Waybar coredumps at the same moment
(`waybar::modules::hyprland::IPC::~IPC`) — a cheap marker for the drop time.

## Recovery
`pkill -i discord` (the process name is `.Discord-wrappe`; `pkill discord` matches
nothing), then relaunch. For kitty, the lost instance can be killed; tmux sessions survive.

## Established (Hyprland 0.56.2 source)
- Hyprland marks a window unmapped only from the xdg surface `unmap` event: a commit
  with no texture, or surface/role destruction (`protocols/XDGShell.cpp`,
  `protocols/core/Compositor.cpp`). Which one fires on the drop is **not established**.
- `destroyMonitorResources` only frees the monitor's background FB — not the cause.

## Anti-loop rules
- **Never run `hyprctl -a clients` (or `-a -j clients`) on this Hyprland.** It walks
  unmapped windows into `isWindowInhibiting → CWLSurfaceResource::breadthfirst` on a null
  surface and SEGVs the compositor. A 5 s polling loop did this on 2026-09-26 15:01:49
  and killed the whole session (crash report 22). Plain `hyprctl clients` is safe.
- `hyprctl eval 'hl.config({ debug = { disable_logs = false } })'` at runtime reports
  `set: true` but Hyprland writes **no** extra debug lines. Debug logging must be set in
  config before start.
- A nested Hyprland (wayland backend) + headless "TV" output does not reproduce: clients
  never map in it at all.

## If it comes back
Grep the Hyprland log for `aborting map`. If present, check which monitor had focus.
