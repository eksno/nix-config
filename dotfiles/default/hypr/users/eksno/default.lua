-- Palette is required directly by the files that use it
-- (shared/themes/default/border.lua, shared/utility/general.lua), so it does
-- not need sourcing here the way startino-neptune.conf did.

-- shared/themes/default/**
require("shared/themes/default/animation")
require("shared/themes/default/border")
require("shared/themes/default/decoration")
require("shared/themes/default/env")
require("shared/themes/default/transparency")

-- shared/workflow/default/**  (note: the .conf `**` glob did NOT recurse into
-- binds/, so only these two were ever loaded here)
require("shared/workflow/default/master")
require("shared/workflow/default/startup")

-- keymap
require("shared/workflow/default/binds/dvp")

-- shared/utility/**
require("shared/utility/cursor")
require("shared/utility/dwindle")
require("shared/utility/general")
require("shared/utility/layerrules")
require("shared/utility/misc")
require("shared/utility/monitor")
require("shared/utility/workspace")

-- users/eksno/default/**
require("users/eksno/default/brightness")
require("users/eksno/default/norwegian")
require("users/eksno/default/startup")

-- Phonetic triggers
hl.window_rule({
  name = "phonetic-history",
  match = { class = "^Tk$", title = "^Phonetic • Voice history$" },
  float = true,
  center = true,
})
hl.bind("CTRL + ALT + h", hl.dsp.exec_cmd("phonetic history"))
for _, profile in ipairs({ "f", "g", "c", "r", "l" }) do
  hl.bind("CTRL + ALT + " .. profile, hl.dsp.exec_cmd("phonetic --trigger " .. profile))
end

-- The left Escape thumb selects tools. Physical F13 through F16 use
-- XKB codes 191 through 194 even when XKB gives them media key names.
for code, profile in pairs({ [191] = "r", [192] = "c", [193] = "g" }) do
  hl.bind("code:" .. code, hl.dsp.exec_cmd("phonetic --trigger " .. profile))
end

local clipboard = "~/.config/hypr/users/eksno/default/clipboard.py"
hl.bind("code:194", hl.dsp.exec_cmd(clipboard))
hl.bind("SUPER + CTRL + v", hl.dsp.exec_cmd(clipboard))
hl.on("hyprland.start", function()
  hl.exec_cmd(clipboard .. " watch")
end)
