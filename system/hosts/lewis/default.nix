{ config, pkgs, ... }:
{
  imports = [
    # Do not import from ../../lib here. This is just hardware/device related.
    ./hardware-configuration.nix # Include the results of the hardware scan.
    ./boot.nix
    ./networking.nix
    ./bluetooth.nix
    ./caddy.nix
    ./nix-builds.nix
    ./keyring-prompt.nix
    ./gpu-irq-pin.nix # MTL i915 GuC TLB-timeout GPU hang workaround
    ./miracast.nix # wireless display casting (Yaber L1 Pro projector)
    ../../lib/device/intel
    # Forces the non-desktop bit on the Rayneo glasses' EDID so wlroots
    # advertises DP-2 via wp-drm-lease-v1 (Phase 3 of breezy-hyprland).
    ../../lib/xr/glasses-edid
  ];

  services.xserver.exportConfiguration = true;

  # Cap battery charge at 80% to reduce cell voltage stress and slow degradation
  systemd.services.battery-charge-threshold = {
    description = "Set battery charge threshold to 80%";
    after = [ "multi-user.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.bash}/bin/bash -c 'echo 85 > /sys/class/power_supply/BAT0/charge_control_end_threshold'";
      RemainAfterExit = true;
    };
  };

  networking.hostName = "lewis"; # Define your hostname.

  services.openssh = {
    enable = true;
    settings.PubkeyAuthentication = true;
  };
}
