{ pkgs, ... }:
let
  # The source is private. Fetch it as the signed-in user on first launch,
  # keeping both the checkout and GitHub authentication out of Nix builds.
  starpilot = pkgs.writeShellApplication {
    name = "starpilot";
    runtimeInputs = with pkgs; [
      gh
      git
      nix
      cargo
      rustc
      uv
      python312
      libnotify
      util-linux
    ];
    text = ''
      revision=d117bdf3cdec7e91b3abdf8eff7c87ddae4d04f1
      root="''${XDG_DATA_HOME:-$HOME/.local/share}/starpilot"
      install="$root/$revision"
      app="$install/.local/opt/ekspilot/ekspilot"
      umask 077
      mkdir -p "$root"

      setup() (
        exec 9>"$root/setup.lock"
        flock 9
        if [[ -x "$app" ]]; then return; fi
        gh auth status --hostname github.com >/dev/null 2>&1 || {
          echo "Sign in with gh auth login first." >&2
          notify-send -u critical Starpilot "Run gh auth login in a terminal, then launch Starpilot again." || true
          exit 1
        }
        trap 'notify-send -u critical Starpilot "Setup failed. Run starpilot in a terminal to see the error." || true' ERR
        echo "Building Starpilot. The first launch can take several minutes."
        notify-send Starpilot "Building for the first time. This can take several minutes." || true
        tmp=$(mktemp -d "$root/build.XXXXXXXX")
        trap 'rm -rf -- "$tmp"' EXIT
        cd "$tmp"
        git init -q
        GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c 'credential.helper=!gh auth git-credential' \
          fetch --quiet --depth=1 https://github.com/startino/starpilot.git "$revision"
        git checkout -q --detach "$revision"
        export STARPILOT_DEST="$tmp/installed"
        # Variables in the command belong to the project's build shell.
        # shellcheck disable=SC2016
        nix-shell -I nixpkgs=${pkgs.path} ekspilot.nix --run '
          set -eu
          cargo build --locked --bin ekspilot --bin freefall-rtc --bin freefall-wayland
          printf %s "$LD_LIBRARY_PATH" > target/libpath
          printf %s "$EKSPILOT_RUNTIME_PATH" > target/runtimepath
          scripts/setup-voice.sh
          HOME="$STARPILOT_DEST" XDG_DATA_HOME="$STARPILOT_DEST/share" scripts/install-ekspilot.sh
        '
        dest="$STARPILOT_DEST/.local/opt/ekspilot"
        "$dest/ekspilot" --help >/dev/null
        # Keep the runtime tools and shared libraries alive across Nix GC.
        mkdir -p "$root/roots/$revision"
        IFS=: read -ra paths <<<"$(cat "$dest/libpath"):$(cat "$dest/runtimepath")"
        for path in "''${paths[@]}"; do
          [[ "$path" == /nix/store/*/* ]] || continue
          store="''${path%/*}"
          nix-store --realise "$store" --add-root "$root/roots/$revision/''${store##*/}" >/dev/null
        done
        mv -T "$STARPILOT_DEST" "$install"
      )

      if [[ ! -x "$app" ]]; then
        setup
      fi
      exec "$app" "$@"
    '';
  };
in
{
  environment.systemPackages = [ starpilot ];
}
