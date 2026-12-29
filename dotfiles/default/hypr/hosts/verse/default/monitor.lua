-- 120hz
-- hl.monitor({ output = "eDP-1", mode = "modeline 934.00 2880 3136 3456 4032 1800 1803 1809 1931 -hsync +vsync", position = "0x0", scale = 1 })
-- 60hz
hl.monitor({
  output   = "eDP-1",
  mode     = "modeline 442.00 2880 3104 3416 3952 1800 1803 1809 1865 -hsync +vsync",
  position = "0x0",
  scale    = 2,
})

-- When the TV is connected it is the primary picture at native 4K60
-- (preferred/auto picks its broken 30Hz EDID default), and the laptop panel
-- mirrors it. The TV's 16:9 wins; the laptop gets the letterbox.
hl.monitor({ output = "HDMI-A-1", mode = "3840x2160@60", position = "auto", scale = 1.5 })
hl.monitor({ output = "eDP-1", mode = "2880x1800@60", position = "auto", scale = 2, mirror = "HDMI-A-1" })

-- Hyprland 0.56.2 mishandles this mirror layout in two ways. Both are worked
-- around here; see FIXES.md 2026-09-29.
--
-- 1. When eDP-1 starts mirroring the TV, CMonitor::setMirror moves focus to
--    monitors().front(), which is eDP-1: a mirror with no active workspace.
--    mapWindow() then aborts every new window ("no valid monitor/workspace")
--    and never retries, so apps opened at that time (Discord, kitty at login)
--    stay unmapped forever. Fix: move focus back to a monitor that owns a
--    workspace.
--
-- 2. When the TV disconnects, CMonitor::onDisconnect picks the backup monitor
--    for the TV's workspaces while eDP-1 is still a mirror. monitors() excludes
--    mirrors, so it finds none and leaves those workspaces without a monitor
--    (you cannot switch to them). Fix: move each orphaned workspace to a real
--    monitor.
local function real_monitor()
  local active = hl.get_active_monitor()
  if active and not active.is_mirror and active.active_workspace then
    return active
  end
  for _, mon in ipairs(hl.get_monitors()) do
    if not mon.is_mirror and mon.active_workspace then
      return mon
    end
  end
end

local function repair_mirror_state()
  local mon = real_monitor()
  if not mon then
    return
  end

  for _, ws in ipairs(hl.get_workspaces()) do
    if not ws.monitor and not ws.special then
      hl.dispatch(hl.dsp.workspace.move({ workspace = tostring(ws.id), monitor = mon.name }))
    end
  end

  local active = hl.get_active_monitor()
  if not active or active.name ~= mon.name then
    hl.dispatch(hl.dsp.focus({ monitor = mon.name }))
  end
end

hl.on("monitor.added", repair_mirror_state)
hl.on("monitor.removed", repair_mirror_state)
hl.on("monitor.layout_changed", repair_mirror_state)
hl.on("hyprland.start", repair_mirror_state)
