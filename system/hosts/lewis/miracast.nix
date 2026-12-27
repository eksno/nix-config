{ pkgs, ... }:
{
  # Miracast source ("cast this screen to a wireless display"), used for the
  # Yaber L1 Pro projector. GNOME Network Displays works outside GNOME: it grabs
  # the screen via xdg-desktop-portal (hyprland backend) and drives Wi-Fi Direct
  # through NetworkManager's p2p-dev-wlo1 device.
  environment.systemPackages = [ pkgs.gnome-network-displays ];

  # Without avahi the app logs "Failed to create avahi client: Daemon not
  # running" and only finds Wi-Fi Direct sinks; mDNS is how it discovers
  # sinks that sit on the same Wi-Fi (Miracast-over-infrastructure, Chromecast).
  services.avahi.enable = true;

  # --- Two nixpkgs bugs break Wi-Fi Direct with the hardened wpa_supplicant ---
  # Both workarounds can go once the pinned nixpkgs carries the upstream fixes.
  #
  # 1. NixOS/nixpkgs#599682 (fix PR #605052, unmerged as of 2026-12-27):
  #    wpa_supplicant now runs as its own user, and NetworkManager's D-Bus
  #    policy only lets root send to it. The bus applies that to signals, so
  #    wpa_supplicant's P2P DeviceFound signals never arrive: wpa_supplicant
  #    logs P2P-DEVICE-FOUND while NM's Peers stays `ao 0` and the cast app
  #    lists nothing. Allow just those signals (same rule as the upstream PR,
  #    instead of `networking.wireless.enableHardening = false`).
  services.dbus.packages = [
    (pkgs.writeTextDir "share/dbus-1/system.d/wpa-supplicant-nm-signals.conf" ''
      <!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN"
       "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
      <busconfig>
        <policy user="wpa_supplicant">
          <allow send_destination="org.freedesktop.NetworkManager" send_type="signal"/>
        </policy>
      </busconfig>
    '')
  ];

  # 2. NixOS/nixpkgs#599681 (fixed by #605054, merged 2026-12-21, newer than
  #    our 2026-12-01 pin): the wpa_supplicant module's udev rule restarts the
  #    service whenever a wlan netdev appears, including the p2p-wlo1-N group
  #    interface wpa_supplicant itself creates, which tears the cast down the
  #    moment it pairs. Sorts before 99-local.rules; `:=` makes RUN final so
  #    the later `RUN+=... try-restart` is ignored for p2p interfaces.
  services.udev.packages = [
    (pkgs.writeTextDir "lib/udev/rules.d/90-p2p-no-wpa-supplicant-restart.rules" ''
      ACTION=="add|remove", SUBSYSTEM=="net", KERNEL=="p2p-*", RUN:="${pkgs.coreutils}/bin/true"
    '')
  ];

  # The sink dials BACK to us for the RTSP session (TCP 7236), so the default
  # drop-inbound firewall kills the cast right after pairing unless opened.
  networking.firewall = {
    # Wi-Fi Direct group interfaces (p2p-wlo1-0, p2p-wlo1-1, ...): a private
    # two-device link, nothing else can be on it.
    trustedInterfaces = [ "p2p-wl+" ];
    # Miracast-over-infrastructure (projector on the same Wi-Fi as us) and
    # mDNS replies for discovering it.
    interfaces.wlo1 = {
      allowedTCPPorts = [ 7236 ];
      allowedUDPPorts = [ 5353 ];
    };
  };
}
