{ config, lib, pkgs, ... }:

{
  # Use Cloudflare DNS on every Wi-Fi/Ethernet uplink, except while a network
  # is holding us behind a captive portal (hotel/airport login page). Those
  # portals often only work through their own DHCP-provided resolver, so
  # forcing Cloudflare from the first packet would hide the login page.
  #
  # Flow per uplink:
  #   up                    -> DHCP DNS (portal-safe while connectivity unknown)
  #   connectivity FULL     -> switch to Cloudflare, then re-check in 10s
  #   connectivity PORTAL/  -> if on Cloudflare: back to DHCP DNS and stay
  #     LIMITED                there until the next reconnect (no flip-flop)
  #
  # `nmcli device modify` changes only the applied connection, never the saved
  # profile, so every reconnect starts from DHCP DNS again.

  # Without a [connectivity] section NM never probes and reports FULL for any
  # default route, so PORTAL/LIMITED would never fire.
  networking.networkmanager.settings.connectivity = {
    uri = "http://nmcheck.gnome.org/check_network_status.txt";
    response = "NetworkManager is online";
    interval = 300;
  };

  networking.networkmanager.dispatcherScripts = [
    {
      type = "basic";
      source = pkgs.writeShellScript "verse-cloudflare-dns" ''
        PATH=${lib.makeBinPath (with pkgs; [ systemd networkmanager gawk coreutils ])}

        CF4="1.1.1.1 1.0.0.1"
        CF6="2606:4700:4700::1111 2606:4700:4700::1001"
        state=/run/cloudflare-dns
        mkdir -p "$state"

        uplinks() {
          nmcli -t -f DEVICE,TYPE,STATE device \
            | awk -F: '($2 == "wifi" || $2 == "ethernet") && $3 == "connected" { print $1 }'
        }

        case "$2" in
          up|down)
            # Fresh connection: forget the previous network's verdict.
            rm -f "$state/$1".*
            ;;
          connectivity-change)
            case "$CONNECTIVITY_STATE" in
              FULL)
                switched=
                for dev in $(uplinks); do
                  [ -e "$state/$dev.cloudflare" ] || [ -e "$state/$dev.fallback" ] && continue
                  nmcli device modify "$dev" \
                    ipv4.ignore-auto-dns yes ipv4.dns "$CF4" \
                    ipv6.ignore-auto-dns yes ipv6.dns "$CF6" \
                    && touch "$state/$dev.cloudflare" && switched=1
                done
                # Prove Cloudflare is reachable here instead of waiting for
                # the 300s interval. --no-block: the dispatcher must not wait
                # on NM while NM waits on the dispatcher.
                [ -n "$switched" ] && systemd-run --no-block --on-active=10 \
                  nmcli networking connectivity check >/dev/null 2>&1
                ;;
              PORTAL|LIMITED)
                for dev in $(uplinks); do
                  [ -e "$state/$dev.cloudflare" ] || continue
                  nmcli device modify "$dev" \
                    ipv4.ignore-auto-dns no ipv4.dns "" \
                    ipv6.ignore-auto-dns no ipv6.dns ""
                  rm -f "$state/$dev.cloudflare"
                  touch "$state/$dev.fallback"
                done
                ;;
            esac
            ;;
        esac
        exit 0
      '';
    }
  ];
}
