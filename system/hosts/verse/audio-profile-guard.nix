{ pkgs, ... }:
let
  card = "alsa_card.pci-0000_00_1f.3-platform-skl_hda_dsp_generic";

  # Prints "<device-id> <state> <speaker-profile-index>" for the built-in card.
  #   state: ok | missing-speaker | inactive
  # "missing-speaker" = ACP did not enumerate the HiFi Speaker profile (needs a
  # re-probe); "inactive" = it exists but the card sits on off / an unavailable
  # profile (a set-profile is enough). Prints nothing until the card is present.
  probe = pkgs.writeShellScript "verse-audio-probe" ''
    ${pkgs.pipewire}/bin/pw-dump 2>/dev/null | ${pkgs.jq}/bin/jq -r --arg card "${card}" '
      .[] | select(.info.props["device.name"]? == $card) |
      (.info.params.EnumProfile // []) as $enum |
      ((.info.params.Profile // [])[0].index) as $cur |
      ([$enum[] | select(.name | test("^HiFi .*Speaker"))][0]) as $spk |
      ([$enum[] | select(.index == $cur)][0]) as $curp |
      "\(.id) " +
      (if $spk == null then "missing-speaker"
       elif $curp == null or $curp.name == "off" or $curp.available == "no" then "inactive"
       else "ok" end) +
      " \($spk.index // "-")"
    '
  '';

  guard = pkgs.writeShellScript "verse-audio-profile-guard" ''
    set -u
    wpctl=${pkgs.wireplumber}/bin/wpctl

    # Poll until the card shows up and WirePlumber has had time to elect a profile.
    wait_state() {
      for _ in $(seq 30); do
        out=$(${probe})
        [ -n "$out" ] && { sleep 2; ${probe}; return; }
        sleep 1
      done
    }

    for attempt in 1 2 3 4; do
      read -r id state spk <<<"$(wait_state)"
      case "''${state:-}" in
        ok)
          echo "built-in card healthy (device $id)"
          exit 0 ;;
        inactive)
          echo "card $id on off/unavailable profile -> selecting Speaker HiFi ($spk)"
          $wpctl set-profile "$id" "$spk"
          sleep 2 ;;
        missing-speaker)
          echo "card $id has no Speaker HiFi profile (attempt $attempt) -> restarting wireplumber"
          ${pkgs.systemd}/bin/systemctl --user restart wireplumber.service
          sleep 3 ;;
        *)
          echo "built-in card not found in PipeWire"
          exit 1 ;;
      esac
    done

    echo "built-in card still unhealthy after retries: $(${probe})"
    exit 1
  '';
in
{
  # The built-in card intermittently comes up with only `off` + an unavailable
  # HiFi (Headphones) profile, or no HiFi at all, so WirePlumber elects `off`.
  # A WirePlumber restart re-probes it correctly; the trigger is unknown.
  # See FIXES.md 2026-09-30 builtin-audio-profile-guard.
  systemd.user.services.verse-audio-profile-guard = {
    description = "Recover built-in audio when its card profile comes up off";
    after = [ "wireplumber.service" ];
    wants = [ "wireplumber.service" ];
    wantedBy = [ "default.target" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${guard}";
    };
  };
}
