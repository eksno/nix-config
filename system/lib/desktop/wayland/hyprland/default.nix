{ config, lib, pkgs, ... }:
{
  imports = [
    ./..
  ];

  programs.hyprland.enable = true;
  # nixpkgs (2026-11) only ships hyprland-uwsm.desktop when withUWSM is set;
  # programs.uwsm.enable alone no longer registers the session.
  programs.hyprland.withUWSM = true;
  programs.uwsm.enable = true;

  services.displayManager.sddm = {
    enable = true;
    package = pkgs.kdePackages.sddm;

    settings = {
      Autologin = {
        Session = "hyprland-uwsm.desktop";
      };
    };

    enableHidpi = true;

    wayland = {
      enable = true;
    };
  };

  xdg.portal.enable = true;
  xdg.portal.extraPortals = [
    pkgs.xdg-desktop-portal-gtk
    pkgs.xdg-desktop-portal-hyprland
  ];
}
