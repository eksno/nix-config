# nixpkgs removed the ags/astal ecosystem in 2026-10 ("use upstream flake
# instead"). Upstream ags is now v3 (gnim), a breaking API, and the kbd
# cheatsheet in dotfiles/default/ags is v2 code. The upstream v2.3.0 flake
# pins an astal rev too old to build against current nixpkgs. So astal/ and
# ags/ are verbatim copies of the last nixpkgs expressions (6774f7b,
# 2026-09-22), which build on current nixpkgs as-is.
final: prev: {
  astal = final.recurseIntoAttrs (final.lib.makeScope final.newScope (final.callPackage ./astal { }));
  ags = final.callPackage ./ags/package.nix { };
}
