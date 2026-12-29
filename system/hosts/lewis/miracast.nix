{ pkgs, ... }:
{
  # Miracast source ("cast this screen to a wireless display"), used for the
  # Yaber L1 Pro projector. GNOME Network Displays works outside GNOME: it grabs
  # the screen via xdg-desktop-portal (hyprland backend) and drives Wi-Fi Direct
  # through NetworkManager's p2p-dev-wlo1 device.
  environment.systemPackages = [
    # Patched for the L1 Pro (see FIXES.md 2026-12-27 miracast-black-picture):
    #  - The app ignores the sink's resolution list and always sends 1920x1080
    #    (the selection code is #if 0'd upstream). The L1 Pro accepts that
    #    session, acks every packet, and shows a black picture. 1280x720 works.
    #    ND_WIDTH / ND_HEIGHT / ND_FPS override the default for experiments.
    #  - Encoder order is forced to x264enc: that is the combination verified on
    #    the projector (vah264enc was only ever tried at 1080p, also black).
    #  - ND_NO_AUDIO=1 sends video only.
    (pkgs.gnome-network-displays.overrideAttrs (o: {
      postPatch = (o.postPatch or "") + ''
        sed -i \
          -e 's|selected_resolution->width = 1920;|selected_resolution->width = g_getenv ("ND_WIDTH") ? atoi (g_getenv ("ND_WIDTH")) : 1280;|' \
          -e 's|selected_resolution->height = 1080;|selected_resolution->height = g_getenv ("ND_HEIGHT") ? atoi (g_getenv ("ND_HEIGHT")) : 720;|' \
          -e 's|selected_resolution->refresh_rate = 30;|selected_resolution->refresh_rate = g_getenv ("ND_FPS") ? atoi (g_getenv ("ND_FPS")) : 30;|' \
          -e 's|if (codec->type == WFD_AUDIO_AAC \&\& codec->modes \& 0x1)|if (codec->type == WFD_AUDIO_AAC \&\& (codec->modes \& 0x1) \&\& !g_getenv ("ND_NO_AUDIO"))|' \
          src/wfd/wfd-client.c
        test "$(grep -c 'ND_WIDTH\|ND_HEIGHT\|ND_FPS\|ND_NO_AUDIO' src/wfd/wfd-client.c)" = 4
        sed -i -E '/\{PROFILE_HIGH_H264,/ s/ELEMENT_VA(API)?H264, +/ELEMENT_X264, /' src/wfd/wfd-media-factory.h
        # Rate control: upstream sets x264enc "pass" to 4, which is constant
        # quantizer, not the CBR its comment claims, so "bitrate" is ignored and
        # keyframes are unbounded bursts. Use real CBR with a VBV buffer.
        # ND_BITRATE (kbit/s), ND_VBV_MS and ND_X264_PASS override.
        sed -i \
          -e 's|bitrate_kbit = MIN (bitrate_kbit, 512 \* 8);|bitrate_kbit = g_getenv ("ND_BITRATE") ? (guint) atoi (g_getenv ("ND_BITRATE")) : MIN (bitrate_kbit, 6000);|' \
          -e 's|"pass", 4, /\* constant bit rate encoding \*/|"pass", g_getenv ("ND_X264_PASS") ? atoi (g_getenv ("ND_X264_PASS")) : 0,|' \
          -e 's|"vbv-buf-capacity", 50,|"vbv-buf-capacity", (guint) (g_getenv ("ND_VBV_MS") ? atoi (g_getenv ("ND_VBV_MS")) : 150),|' \
          src/wfd/wfd-media-factory.c
        test "$(grep -c 'ND_BITRATE\|ND_X264_PASS\|ND_VBV_MS' src/wfd/wfd-media-factory.c)" = 3
        ! grep -q '{PROFILE_HIGH_H264, *ELEMENT_VA' src/wfd/wfd-media-factory.h
      '';
    }))
  ];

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
