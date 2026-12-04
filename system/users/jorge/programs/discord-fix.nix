{ lib, ... }:
# TEMPORARY: nixpkgs 2026-12-01 ships Discord 1.0.171, which dies on startup
# with "Cannot find module 'discord_desktop_core'" and sits on a blank splash
# window forever (NixOS/nixpkgs#587050). Discord's new updater only looks for
# modules in the `localModulesRoot` named by resources/build_info.json, and
# the package at that snapshot does not set it.
#
# This is the upstream fix (NixOS/nixpkgs#596428, merged 2026-12-02) applied
# locally. It switches itself off once the flake's nixpkgs contains that fix,
# so this file can then simply be deleted. See FIXES.md 2026-12-03.
{
  nixpkgs.overlays = [
    (final: prev: {
      discord =
        let
          unwrapped = prev.discord.unwrappedDiscord;
          alreadyFixed = lib.hasInfix "localModulesRoot" (unwrapped.postInstall or "");
        in
        if alreadyFixed then
          prev.discord
        else
          prev.discord.override {
            unwrappedDiscord = unwrapped.overrideAttrs (old: {
              nativeBuildInputs = old.nativeBuildInputs ++ [ prev.jq ];
              postInstall = ''
                for app in $out/opt/*/; do
                  jq --arg root "''${app}modules" '. + { disableUpdater: true, localModulesRoot: $root }' \
                    "$app/resources/build_info.json" > build_info.json
                  install -m444 build_info.json "$app/resources/build_info.json"
                done
              ''
              + (old.postInstall or "");
            });
          };
    })
  ];
}
