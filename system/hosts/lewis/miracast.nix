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
