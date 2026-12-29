{
  system,
  inputs,
  config,
  pkgs,
  ...
}:
{

  imports = [
    ../../lib/desktop/wayland/hyprland
    ../../lib/power-mode
    ../../lib/kvasir
    ./programs
    ./dev
    ./locale.nix
    ./theme.nix
  ];

  dotfiles.username = "eksno";

  users.users.eksno = {
    isNormalUser = true;
    description = "Jonas Lindberg";
    extraGroups = [
      "networkmanager"
      "wheel"
      "docker"
      "input" # pilot reads evdev for takeover detection, double-Esc and the global hotkey
      "ydotool" # access to /run/ydotoold/socket for keystroke injection
      "dialout" # rw on /dev/ttyACM* — ZMK Studio (WebSerial) talks to the Corne over USB
    ];
  };

  services.displayManager.sddm.settings.Autologin.User = "eksno";
  services.openssh.enable = true;
  programs.ssh.extraConfig = ''
    Host 144.76.155.176
      StrictHostKeyChecking no
      UserKnownHostsFile /dev/null

    IdentityAgent ~/.bitwarden-ssh-agent.sock
  '';
  services.xserver.xkb.layout = "us";
  console.useXkbConfig = true;
  virtualisation.docker.enable = true;
  security.polkit.enable = true;

  # ydotool injects keystrokes via /dev/uinput so Electron/Chromium apps
  # (which ignore virtual_keyboard_unstable_v1 that wtype uses) receive them.
  programs.ydotool.enable = true;
  environment.sessionVariables.YDOTOOL_SOCKET = "/run/ydotoold/socket";
}
