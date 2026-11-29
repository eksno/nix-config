#!/usr/bin/env bash
# Keep the Rayneo glasses mirrored cleanly across hotplug/reboot.
#
# Static monitor= rules can't express "mirror VG258 if present, else mirror
# glasses": Hyprland is last-match-wins, and a mirror rule whose target is
# ABSENT clobbers the output to standalone rather than falling through to an
# earlier rule (verified 2026-05-24). So topology selection has to be
# imperative. This script listens on Hyprland's socket2 event stream and
# re-applies the correct mirror layout whenever a monitor is added/removed.
#
# Aspect handling: the glasses are 1920x1080 (16:9), the laptop eDP-1 is
# 2880x1800 (16:10). We make the SMALLER-aspect source canonical and have the
# laptop mirror it — so the glasses render their native framebuffer with zero
# scaling and zero bars. The 16:9 image on the 16:10 laptop panel looks off,
# but you're wearing the glasses, not staring at the laptop.
#
#   VG258 + glasses present    -> VG258 source @60; eDP-1 + glasses mirror it.
#   VG258 present (no glasses)  -> VG258 source @119.98; eDP-1 mirrors it.
#   glasses present (no VG258)  -> glasses are source; eDP-1 mirrors glasses.
#   neither                     -> eDP-1 native.
#
# Refresh split: 120 Hz across eDP-1 + HDMI + glasses (the 3-way chain) exceeds
# the Intel CDCLK budget and trips Hyprland's page-flip watchdog, so the VG258 is
# capped to 60 Hz ONLY when the glasses are also in the chain. Two-way eDP-1 +
# HDMI @120 is within budget (verified working, FIXES.md 2026-05-05), so the
# VG258 runs at its native 119.98 Hz whenever the glasses are absent.
#
# Side effect to undo (FIXES.md 2026-10-24): when eDP-1 flips to a mirror,
# Hyprland destroys its workspaces but keeps it as the "last monitor" until the
# next input event; every window created meanwhile is refused with
# "mapWindow: no valid monitor/workspace". After each apply we therefore focus
# the first ACTIVE (non-mirror) monitor so new windows have somewhere to map.
#
# Side effect to undo (FIXES.md 2026-11-02): unplugging the source of a mirror
# strands everything. CMonitor::onDisconnect picks its backup monitor BEFORE it
# un-mirrors eDP-1, finds none, so it neither moves the workspaces nor keeps a
# focused monitor. eDP-1 comes back on an empty workspace, the real workspaces
# sit on the dead output, and every workspace bind fails with "Bad workspace".
# rescue_orphaned_workspaces moves them over and restores focus.

set -uo pipefail

: "${HYPRLAND_INSTANCE_SIGNATURE:?must be set in a Hyprland session}"
: "${XDG_RUNTIME_DIR:?XDG_RUNTIME_DIR must be set}"

socket="$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock"

# Match the glasses by EDID description, not connector name: the Rayneo comes
# up as DP-1 or DP-2 unpredictably across replugs.
glasses_desc="desc:Technical Concepts Ltd SmartGlasses"
glasses_re="SmartGlasses"

# Bind the external profile to THIS exact monitor by EDID make+model+serial,
# not the bare HDMI-A-1 connector — so the topology can't misfire on some other
# HDMI display and stays correct if the connector name ever shifts.
vg258_desc="desc:ASUSTek COMPUTER INC VG258 JCLMQS018649"
vg258_re="VG258 JCLMQS018649"

# Under the Lua config manager `hyprctl keyword` is rejected ("keyword can't work
# with non-legacy parsers. Use eval."), so monitor rules go through `hyprctl eval`
# with hl.monitor(). The descriptions contain no quotes, so plain double-quoted
# Lua literals are safe.
mon() {
    # mon OUTPUT MODE POSITION SCALE [MIRROR]
    local lua="output = \"$1\", mode = \"$2\", position = \"$3\", scale = $4"
    [[ -n "${5:-}" ]] && lua+=", mirror = \"$5\""
    printf 'hl.monitor({ %s }); ' "$lua"
}

# Re-point Hyprland's "last monitor" at a real output. `hyprctl monitors`
# (without `all`) lists only active, non-mirror monitors.
#
# hl.dsp.focus({ monitor }) is a no-op when NO monitor is focused, which is the
# state a disconnect leaves behind. A cursor warp goes through input handling,
# which does set the focused monitor, so use it in that case.
refocus_active_monitor() {
    local mons m target
    mons="$(hyprctl monitors -j 2>/dev/null)" || return 0
    m="$(jq -r '.[0].name // empty' <<<"$mons" 2>/dev/null)"
    [[ -n "$m" ]] || return 0
    if [[ "$(jq -r 'any(.[]; .focused)' <<<"$mons" 2>/dev/null)" == "true" ]]; then
        hyprctl dispatch "hl.dsp.focus({ monitor = '$m' })" >/dev/null 2>&1
    else
        target="$(jq -r '.[0] | "x = \(.x + (.width / .scale / 2 | floor)), y = \(.y + (.height / .scale / 2 | floor))"' <<<"$mons" 2>/dev/null)"
        hyprctl dispatch "hl.dsp.cursor.move({ $target })" >/dev/null 2>&1
    fi
}

# Move workspaces stranded on a dead output onto the first active monitor, then
# bring back the window that had focus (or the first stranded window). Focusing
# it also switches eDP-1 off the empty workspace Hyprland gave it.
last_window=""
rescue_orphaned_workspaces() {
    local mons workspaces target orphans id lastwindow fallback="" addr
    mons="$(hyprctl monitors -j 2>/dev/null)" || return 0
    workspaces="$(hyprctl workspaces -j 2>/dev/null)" || return 0
    target="$(jq -r '.[0].name // empty' <<<"$mons" 2>/dev/null)"
    [[ -n "$target" ]] || return 0

    orphans="$(jq -r --argjson mons "$mons" \
        '($mons | map(.name)) as $active
         | .[] | select(.id > 0 and (.monitor as $m | $active | index($m) | not))
         | "\(.id) \(if .windows > 0 then .lastwindow else "" end)"' \
        <<<"$workspaces" 2>/dev/null)"
    [[ -n "$orphans" ]] || return 0

    while read -r id lastwindow; do
        hyprctl dispatch "hl.dsp.workspace.move({ workspace = '$id', monitor = '$target' })" >/dev/null 2>&1
        [[ -z "$fallback" && -n "${lastwindow:-}" ]] && fallback="$lastwindow"
    done <<<"$orphans"

    refocus_active_monitor
    addr="$fallback"
    if [[ -n "$last_window" ]] && hyprctl clients -j 2>/dev/null \
        | jq -e --arg a "$last_window" 'any(.[]; .address == $a)' >/dev/null 2>&1; then
        addr="$last_window"
    fi
    [[ -n "$addr" ]] && hyprctl dispatch "hl.dsp.focus({ window = 'address:$addr' })" >/dev/null 2>&1
    return 0
}

apply_topology() {
    local mons vg258 glasses lua
    mons="$(hyprctl monitors all -j 2>/dev/null)" || return 0
    [[ -n "$mons" ]] || return 0

    vg258="$(jq -r --arg re "$vg258_re" 'any(.[]; .description | test($re))' <<<"$mons" 2>/dev/null)"
    glasses="$(jq -r --arg re "$glasses_re" 'any(.[]; .description | test($re))' <<<"$mons" 2>/dev/null)"

    if [[ "$vg258" == "true" ]]; then
        if [[ "$glasses" == "true" ]]; then
            # Three-way chain: VG258 is the canonical 1920x1080 source; eDP-1 and
            # the glasses both mirror it. 60 Hz cap is mandatory — 120 Hz across
            # all three exceeds the Intel CDCLK budget and trips Hyprland's
            # page-flip watchdog (see header + FIXES.md 2026-05-24).
            lua="$(mon "$vg258_desc" 1920x1080@60 0x0 1)"
            lua+="$(mon eDP-1 2880x1800@120 0x0 1.25 "$vg258_desc")"
            lua+="$(mon "$glasses_desc" 1920x1080@120 auto 1 "$vg258_desc")"
        else
            # VG258 standalone (no glasses): run it at its native 119.98 Hz.
            # Two-way eDP-1 + HDMI @120 stays within the CDCLK budget; only the
            # three-way case above needs the 60 Hz cap.
            lua="$(mon "$vg258_desc" 1920x1080@119.98 0x0 1)"
            lua+="$(mon eDP-1 2880x1800@120 0x0 1.25 "$vg258_desc")"
        fi
    elif [[ "$glasses" == "true" ]]; then
        # Glasses are the canonical source; laptop mirrors them. Clean, no bars
        # on the glasses.
        lua="$(mon "$glasses_desc" 1920x1080@120 0x0 1)"
        lua+="$(mon eDP-1 2880x1800@120 0x0 1.25 "$glasses_desc")"
    else
        # Bare laptop.
        lua="$(mon eDP-1 2880x1800@120 0x0 1.25)"
    fi
    hyprctl eval "$lua" >/dev/null 2>&1
    sleep 1
    rescue_orphaned_workspaces
    refocus_active_monitor
    # mako binds its layer surface to whatever output is current when it starts
    # and never re-binds after eDP-1 becomes a mirror: it keeps owning the bus
    # and queueing notifications but draws nothing (FIXES.md 2026-08-27,
    # 2026-10-31). Bounce it after every topology change so it re-binds to the
    # surviving output. try-restart is a no-op when the unit isn't running.
    systemctl --user try-restart mako.service >/dev/null 2>&1 || true
}

# Apply at session start (covers monitors already plugged in at login). This
# runs from hl.on("hyprland.start"), before Hyprland has finished bringing up
# outputs, so a single early apply gets silently dropped (seen 2026-10-06:
# VG258 left at its 60 Hz default, extended). Wait for the IPC socket, then
# re-apply a few times while startup settles. Re-applying the same layout is
# harmless.
for _ in $(seq 50); do
    hyprctl monitors -j >/dev/null 2>&1 && break
    sleep 0.2
done
for delay in 0 2 5; do
    sleep "$delay"
    apply_topology
done &

# React to hotplug. monitoraddedv2 fires before the output is fully settled,
# so debounce briefly before re-applying.
socat -U - "UNIX-CONNECT:$socket" | while IFS= read -r line; do
    case "$line" in
        # Remember the focused window for rescue_orphaned_workspaces. A disconnect
        # reports an empty window, which must not overwrite it.
        activewindowv2\>\>?*)
            last_window="0x${line#activewindowv2>>}"
            ;;
        monitoradded*|monitorremoved*)
            sleep 1
            apply_topology
            ;;
        # A config reload (hyprctl reload, or Hyprland's auto-reload when a
        # rebuild rewrites hyprland.lua) drops the eval'd mirror rules and
        # falls back to the static ones: eDP-1 standalone, VG258 @60 extended
        # (FIXES.md 2026-11-21). Re-apply. `hyprctl eval` itself does not emit
        # configreloaded, so this cannot loop.
        configreloaded*)
            apply_topology
            ;;
    esac
done
