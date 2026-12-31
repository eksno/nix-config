{ pkgs, ... }:
let
  # Authenticate and build as the desktop user. Neither the private source
  # nor a GitHub token belongs in the public flake or a Nix derivation.
  starpilot = pkgs.writeShellApplication {
    name = "starpilot";
    runtimeInputs = with pkgs; [
      cargo
      coreutils
      findutils
      gh
      git
      libnotify
      nix
      rustc
      util-linux
    ];
    text = ''
      revision=7d7afe2e398bd06a22d73cb337631a80dec65b6b
      root="''${XDG_DATA_HOME:-$HOME/.local/share}/starpilot"
      install="$root/$revision"
      app="$install/starpilot"
      umask 077
      mkdir -p "$root"

      fail() {
        echo "starpilot: $1" >&2
        notify-send -u critical Starpilot "$1" || true
        exit 1
      }

      # Preserve the previous native build or the pre-migration launcher.
      previous() {
        for candidate in "$install/previous" "$root/current" \
          "$root/d117bdf3cdec7e91b3abdf8eff7c87ddae4d04f1/.local/opt/ekspilot/ekspilot" \
          "$HOME/.local/opt/ekspilot/ekspilot"; do
          if [[ -x "$candidate" && ! "$candidate" -ef "$app" ]]; then
            readlink -f "$candidate"
            return 0
          fi
        done
        return 1
      }

      setup() (
        gh auth status --hostname github.com >/dev/null 2>&1 ||
          fail "Run gh auth login in a terminal, then launch Starpilot again."
        trap 'notify-send -u critical Starpilot "Setup failed. Run starpilot in a terminal to see the error." || true' ERR
        echo "Building Starpilot. The first launch can take several minutes."
        notify-send Starpilot "Building for the first time. This can take several minutes." || true
        tmp=$(mktemp -d "$root/build.XXXXXXXX")
        trap 'if [[ "$tmp" == "$root"/build.???????? ]]; then find "$tmp" -depth -delete; fi' EXIT
        cd "$tmp"
        git init -q
        GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c 'credential.helper=!gh auth git-credential' \
          fetch --quiet --depth=1 https://github.com/startino/starpilot.git "$revision"
        git checkout -q --detach "$revision"
        export CARGO_TARGET_DIR="$tmp/target"
        export STARPILOT_DEST="$tmp/installed"
        export STARPILOT_ROOTS="$root/roots/$revision"
        nix-shell -I nixpkgs=${pkgs.path} starpilot.nix --run '
          set -eu
          cargo build --locked --bin freefall --bin freefall-rtc --bin freefall-wayland
          scripts/install-starpilot.sh
        '
        [[ "$(<"$STARPILOT_DEST/revision")" == "$revision" ]] ||
          fail "Starpilot build did not match the configured revision."
        "$STARPILOT_DEST/starpilot" --help >/dev/null
        if prior=$(previous); then
          ln -s "$prior" "$STARPILOT_DEST/previous"
        fi
        mv -T "$STARPILOT_DEST" "$install"
        # Install the private app icon alongside the user-owned release.
        icons="''${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/32x32/apps"
        if [[ ! -e "$icons/starpilot.png" && ! -L "$icons/starpilot.png" ]]; then
          install -Dm600 "$install/startino-icon.png" "$icons/starpilot.png" || true
        fi
      )

      # Serialize installs, but never hold the lock while the bar is running.
      # Rollback applies to this pin only and is available even after a failed build.
      exec 9>"$root/setup.lock"
      flock 9
      selection="$root/selected-$revision"
      case "''${1:-}" in
        --rollback)
          prior=$(previous) || fail "No previous Starpilot build is available."
          ln -sfnT "$prior" "$selection"
          echo "Selected $prior. Relaunch Starpilot to use it."
          exit 0
          ;;
        --restore)
          if [[ ! -x "$app" ]]; then setup; fi
          ln -sfnT "$app" "$selection"
          echo "Restored $revision. Relaunch Starpilot to use it."
          exit 0
          ;;
      esac
      if [[ -x "$selection" ]]; then
        app=$(readlink -f "$selection")
      elif [[ ! -x "$app" ]]; then
        setup
      fi
      ln -sfnT "$app" "$root/current"
      exec 9>&-
      exec "$app" "$@"
    '';
  };

  desktop = pkgs.makeDesktopItem {
    name = "starpilot";
    desktopName = "Starpilot";
    icon = "starpilot";
    exec = "${starpilot}/bin/starpilot";
    startupWMClass = "freefall-bar";
    categories = [ "Utility" ];
  };
in
{
  environment.systemPackages = [
    starpilot
    desktop
  ];
}
