{ pkgs, ... }:
let
  # Starts the Kvasir game from the user's checkout, so the run menu
  # (tofi-run lists PATH) offers `kvasir`. The checkout is not managed by Nix:
  # it lives at ~/repos/eksno/kvasir unless KVASIR_HOME points elsewhere.
  kvasir = pkgs.writeShellScriptBin "kvasir" ''
    set -u

    root="''${KVASIR_HOME:-$HOME/repos/eksno/kvasir}"
    notify=${pkgs.libnotify}/bin/notify-send

    check_only=false
    if [ "''${1:-}" = "--check" ]; then
      check_only=true
      shift
    fi

    fail() {
      printf 'kvasir: %s\n' "$1" >&2
      # The run menu has no terminal, so show the reason on the desktop.
      [ -t 2 ] || "$notify" -u critical "Kvasir did not start" "$1" || true
      exit 1
    }

    [ -f "$root/game/project.godot" ] ||
      fail "no Kvasir checkout at $root. Clone the repository there or set KVASIR_HOME."
    [ -x "$root/tools/play" ] ||
      fail "$root/tools/play is missing or not executable."
    command -v godot >/dev/null 2>&1 || command -v godot4 >/dev/null 2>&1 ||
      fail "Godot is not on PATH."
    [ -f "$root/game/bin/libkvasir_bridge.so" ] || command -v cargo >/dev/null 2>&1 ||
      fail "the bridge library $root/game/bin/libkvasir_bridge.so is not built and cargo is not on PATH to build it."

    if "$check_only"; then
      printf 'kvasir: ready to start from %s\n' "$root"
      exit 0
    fi

    cd "$root" || fail "cannot enter $root."

    if [ -t 1 ]; then
      exec ./tools/play --fullscreen "$@"
    fi

    log_dir="''${XDG_STATE_HOME:-$HOME/.local/state}/kvasir"
    log="$log_dir/launcher.log"
    mkdir -p -- "$log_dir" || fail "cannot create $log_dir."
    ./tools/play --fullscreen "$@" >"$log" 2>&1
    status=$?
    [ "$status" -eq 0 ] ||
      fail "tools/play ended with status $status. Log: $log. $(tail -n 3 -- "$log")"
  '';
in
{
  environment.systemPackages = [ kvasir ];
}
