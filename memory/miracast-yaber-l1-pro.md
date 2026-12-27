---
type: project
title: Miracast casting from lewis to the Yaber L1 Pro projector
created: 2026-12-27
---

Working recipe and traps for casting lewis's screen to the Yaber L1 Pro. Config: `system/hosts/lewis/miracast.nix`. Full incident history: two `FIXES.md` entries dated 2026-12-27.

**Facts**
- The projector is a classic Wi-Fi Direct Miracast sink named `L1 Pro`, only while its **Screencast** page is open (not the Bluetooth page). It stops advertising after a few minutes on that page; leave and re-enter it. It exposes nothing on the LAN (no mDNS, all TCP filtered), so LAN scans say nothing.
- Sender is GNOME Network Displays (gnd) via NetworkManager `p2p-dev-wlo1` + xdg-desktop-portal-hyprland.
- 1920x1080 gives a black picture on this projector; 1280x720 works. The patched gnd defaults to 720p; `ND_WIDTH`/`ND_HEIGHT`/`ND_FPS`/`ND_NO_AUDIO` env vars override.
- The Wi-Fi Direct link lands on 2.4 GHz ch 1 while wlo1 is on 5 GHz ch 44, so the radio time-shares channels and the cast lags. ProtonVPN is not in the path and can stay on.

**Debug order when the projector does not list**
1. `journalctl -b -u wpa_supplicant | grep P2P-DEVICE-FOUND` — is `name='L1 Pro'` heard at all?
2. `busctl --system get-property org.freedesktop.NetworkManager /org/freedesktop/NetworkManager/Devices/<p2p-dev> org.freedesktop.NetworkManager.Device.WifiP2P Peers` — `ao 0` while step 1 hears it = the nixpkgs wpa_supplicant hardening bug (#599682).

**Rules**
- Never start gnd while an instance is running: check `pgrep -a -f network-displays`, kill by pid. A second launch adds a second scanner to the same process and every pairing times out with "Error".
- Rebuild with `./update.sh nolock`; a fresh nixpkgs fails evaluation (sphinx 9.2 / python3.12 via phonetic) as of 2026-12-27.
- The two wpa_supplicant workarounds in `miracast.nix` can be dropped once the pinned nixpkgs has PR #605052 and #605054.
