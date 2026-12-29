-- Palette is required directly by the files that use it, so it no longer
-- needs sourcing here the way startino-neptune.conf did.

-- shared/themes/default/**
require("shared/themes/default/animation")
require("shared/themes/default/border")
require("shared/themes/default/decoration")
require("shared/themes/default/env")
require("shared/themes/default/transparency")

-- shared/workflow/default/**  (the .conf `**` glob did NOT recurse into binds/)
require("shared/workflow/default/master")
require("shared/workflow/default/startup")

-- keymap
require("shared/workflow/default/binds/qwerty")

-- shared/utility/**
require("shared/utility/cursor")
require("shared/utility/dwindle")
require("shared/utility/general")
require("shared/utility/layerrules")
require("shared/utility/misc")
require("shared/utility/monitor")
require("shared/utility/workspace")

-- users/jorge/default/**
require("users/jorge/default/breezy")
require("users/jorge/default/debug")
require("users/jorge/default/monitor")
require("users/jorge/default/render")
require("users/jorge/default/startup")

-- Phonetic triggers: Clean, Raw, Message, Translate, Ask, History.
-- Letters must match the hotkeys in system/lib/phonetic-mistral/profiles.json.
hl.window_rule({
  name = "phonetic-history",
  match = { class = "^Tk$", title = "^Phonetic • Voice history$" },
  float = true,
  center = true,
})
hl.bind("CTRL + ALT + h", hl.dsp.exec_cmd("phonetic history"))
hl.bind("CTRL + ALT + escape", hl.dsp.exec_cmd("phonetic --trigger cancel"))
for _, profile in ipairs({ "c", "r", "m", "t", "a" }) do
  hl.bind("CTRL + ALT + " .. profile, hl.dsp.exec_cmd("phonetic --trigger " .. profile))
  hl.bind("CTRL + ALT + SHIFT + " .. profile, hl.dsp.exec_cmd("phonetic --trigger screen:" .. profile))
end
