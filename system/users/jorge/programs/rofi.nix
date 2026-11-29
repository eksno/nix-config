# rofi + rofi-calc as the Super run menu, with a Google-style live calculator.
#
# Stock rofi can't show rofi-calc results inside `-show combi`: combi never
# forwards the typed input to sub-modes' _preprocess_input, which is where
# rofi-calc spawns qalc. Two small patches fix that:
#   - rofi: combi forwards input to every enabled sub-mode
#   - rofi-calc: with -no-history, row 0 shows the live result ("= 9.5"),
#     and is hidden unless the input looks like maths (digit, no qalc error)
# Launcher script: dotfiles/default/hypr/shared/scripts/run-menu.sh
{ pkgs, ... }:
let
  rofi-unwrapped = pkgs.rofi-unwrapped.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      ../../../../patches/rofi-combi-forward-preprocess-input.patch
    ];
  });
  rofi-calc = (pkgs.rofi-calc.override { inherit rofi-unwrapped; }).overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      ../../../../patches/rofi-calc-inline-result-row.patch
    ];
  });
in
{
  environment.systemPackages = [
    (pkgs.rofi.override {
      inherit rofi-unwrapped;
      plugins = [ rofi-calc ];
    })
  ];
}
