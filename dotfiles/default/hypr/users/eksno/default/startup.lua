-- Matches the keymap in shared/workflow/default/binds/dvp.lua.
local mainMod = "SUPER"

-- Toggle waybar
hl.bind(mainMod .. " + b", hl.dsp.exec_cmd("pkill -SIGUSR1 waybar || waybar &"))

-- Stop karaoke on key press, including while the screen is locked.
hl.bind(mainMod .. " + Escape", hl.dsp.exec_cmd("systemctl --user stop karaoke.service"), { locked = true })

-- Live vocal effects. --live prevents these shortcuts from starting karaoke.
for key, preset in pairs({ F6 = "vocal-notch", F7 = "megaphone", F8 = "radio" }) do
  hl.bind(mainMod .. " + " .. key, hl.dsp.exec_cmd("karaoke eq " .. preset .. " --live"))
end

hl.on("hyprland.start", function()
  -- System
  hl.exec_cmd("waybar")

  -- Programs
  hl.exec_cmd("kitty", { workspace = "9" })
  hl.exec_cmd("discord")
  hl.exec_cmd("beeper")
  hl.exec_cmd("protonvpn-app", { workspace = "16 silent" })
end)

-- Window rules
hl.window_rule({
  name  = "discord-to-ws2",
  match = { class = "discord" },
  workspace = "2 silent",
})
hl.window_rule({
  name  = "beeper-to-ws2",
  match = { class = "Beeper" },
  workspace = "2 silent",
})
