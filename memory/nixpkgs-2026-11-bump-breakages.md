---
type: project
title: nixpkgs bump past 2026-10-14 breaks lewis eval (pending migration)
created: 2026-11-15
---

`./update.sh` on 2026-11-15 bumped nixpkgs 55bfb4d (2026-10-14) → d5cc683 (2026-11-13)
and the lewis build failed. The lock bump was reverted; lewis is still pinned to 55bfb4d.
Breakages found, in order (there may be more after #3):

1. `defaultSession "hyprland-uwsm" not found` — the hyprland module now only ships
   `hyprland-uwsm.desktop` when `programs.hyprland.withUWSM = true`
   (`programs.uwsm.enable` alone no longer does). Fix: set withUWSM in
   `system/lib/desktop/wayland/hyprland/default.nix`.
2. nixpkgs dropped the `security.wrappers.Hyprland` cap_sys_nice wrapper. Our
   `security.wrappers.Hyprland.capabilities = lib.mkForce ""` override (FIXES.md
   "file-picker-window-never-opens") must be deleted on the new nixpkgs — the bug it
   worked around can no longer happen. Keep it while on the old pin.
3. `'ags' and 'astal' ecosystem is no longer packaged in nixpkgs, use upstream flake`
   — `pkgs.ags.override` in `system/users/jorge/programs/default.nix` (toucan keyboard
   cheatsheet, dotfiles/default/ags + ags block in system/lib/dotfiles.nix). Needs the
   upstream ags/astal flake as an input.

Lock diff saved at `.scratch/rofi/flake-lock-bump-2026-11-13.diff` (gitignored, may vanish).
Until migrated, rebuild without bumping: `sudo nixos-rebuild switch --flake ./#lewis --impure`.
