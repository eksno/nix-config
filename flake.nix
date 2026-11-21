{
  description = "Chronoverse Flake Config";

  inputs = {
    zen-browser.url = "github:0xc000022070/zen-browser-flake";
    phonetic.url = "github:startino/phonetic";
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    # nixpkgs dropped the ags/astal ecosystem (2026-11). Pinned to v2.3.0
    # because the toucan cheatsheet (dotfiles/default/ags) uses the v2
    # `astal/gtk4` import API; v3 moved to gnim. Deliberately NOT following
    # our nixpkgs: v2.3.0's nix code uses `wrapGAppsHook`, which current
    # nixpkgs turned into a throw. ags-nixpkgs is pinned by rev to the one in
    # ags v2.3.0's own flake.lock — a bare url would be re-resolved to today's
    # unstable on every `nix flake update`.
    ags-nixpkgs.url = "github:nixos/nixpkgs/9e4d5190a9482a1fb9d18adf0bdb83c6e506eaab";
    ags = {
      url = "github:aylur/ags/v2.3.0";
      inputs.nixpkgs.follows = "ags-nixpkgs";
    };
  };

  outputs =
    inputs:
    let
      sources = import ./npins;
      nixpkgs = inputs.nixpkgs;
      system = "x86_64-linux";
      pkgs = import inputs.nixpkgs {
        inherit system;
        config = {
          allowUnfree = true;
          # electron 39.8.10 is EOL upstream but still pinned by obsidian /
          # bitwarden-desktop / discord etc. — allow it so those apps build.
          permittedInsecurePackages = [ "electron-39.8.10" ];
          packageOverrides = pkgs: {
            intel-vaapi-driver = pkgs.intel-vaapi-driver.override { enableHybridCodec = true; };
          };
        };
        overlays = [
          # scipy's hypothesis-fuzzed test_support_moments_sample is flaky
          # (1 failure in 87k, float-tolerance); it breaks the whole system
          # build via phonetic -> pynput -> ...lint checkInputs -> scipy
          # (python 3.12 set, so no Hydra binary cache). Skip just that test.
          (final: prev: {
            pythonPackagesExtensions = (prev.pythonPackagesExtensions or [ ]) ++ [
              (pyfinal: pyprev: {
                scipy = pyprev.scipy.overridePythonAttrs (old: {
                  disabledTests = (old.disabledTests or [ ]) ++ [ "test_support_moments_sample" ];
                });
              })
            ];
          })
        ];
      };
    in
    {
      nixosConfigurations = {
        # Teto's Work PC
        chuu = nixpkgs.lib.nixosSystem {
          inherit system;
          specialArgs = { inherit inputs pkgs; };
          modules = [
            ./system/users/nabi
            ./system/hosts/chuu
          ];
        };

        # Lucy's Laptop
        lappy = nixpkgs.lib.nixosSystem {
          inherit system;
          specialArgs = { inherit inputs pkgs; };
          modules = [
            ./system/users/teto
            ./system/hosts/lappy
          ];
        };

        # Lucy's Desktop
        chrono = nixpkgs.lib.nixosSystem {
          inherit system;
          specialArgs = { inherit inputs pkgs; };
          modules = [
            ./system/users/teto
            ./system/hosts/chrono
          ];
        };

        # Biwas' Main
        ace = nixpkgs.lib.nixosSystem {
          inherit system;
          specialArgs = { inherit inputs pkgs; };
          modules = [
            ./system/users/biwas
            ./system/hosts/ace
          ];
        };
        # Jorge Lewis (jorge@lewis)
        lewis = nixpkgs.lib.nixosSystem {
          system = "x86_64-linux";
          specialArgs = {
            inherit
              system
              inputs
              ;
          };
          pkgs = pkgs;
          modules = [
            (sources.catppuccin + "/modules/nixos")
            inputs.phonetic.nixosModules.default
            ./system/users/jorge
            ./system/hosts/lewis
          ];
        };

        # Jonas Lindberg (eksno@verse)
        verse = nixpkgs.lib.nixosSystem {
          system = "x86_64-linux";
          specialArgs = {
            inherit
              system
              inputs
              ;
          };
          pkgs = pkgs;
          modules = [
            (sources.catppuccin + "/modules/nixos")
            inputs.phonetic.nixosModules.default
            ./system/users/eksno
            ./system/hosts/verse
          ];
        };
      };
    };
}
