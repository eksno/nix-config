{ pkgs, ... }:

{
  boot.loader.systemd-boot.enable = true;
  # /boot is only 511M and each kernel+initrd pair is ~50M: 10 generations
  # filled it to 94%. gc.sh keeps 10 system generations, so cap the boot
  # menu separately; older ones stay rollback-able via nixos-rebuild.
  boot.loader.systemd-boot.configurationLimit = 5;
  boot.loader.efi.canTouchEfiVariables = true;
  boot.kernelPackages = pkgs.linuxPackages_latest;
  # boot.extraModulePackages = with config.boot.kernelPackages; [ v4l2loopback ];
  boot.initrd.kernelModules = [
    "usbhid"
    "joydev"
    "xpad"
  ];
}
