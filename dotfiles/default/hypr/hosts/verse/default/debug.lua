-- TEMPORARY: diagnose windows lost when the TV (HDMI-A-1) drops.
-- See memory/verse-hdmi-mirror-drop-loses-windows.md. Remove once diagnosed.
-- Only takes effect at Hyprland start; a runtime change does not enable logs.
hl.config({
  debug = {
    disable_logs = false,
  },
})
