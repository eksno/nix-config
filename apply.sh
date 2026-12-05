#!/usr/bin/env bash
set -e

# Apply local configuration changes with the existing flake.lock.
# Run ./update.sh to update dependencies and apply the configuration.

# Verify not sudo
[[ -z $SUDO_USER ]] && echo "Running" || exit

repo_path="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$repo_path"

# ---- Parse args ----
reconfigure=false
for arg in "$@"; do
    case "$arg" in
        reconfigure) reconfigure=true ;;
        *) echo "Unknown arg: $arg" >&2; echo "Usage: $0 [reconfigure]" >&2; exit 1 ;;
    esac
done

# Prepare the pinned themes and tmux plugins before changing the system.
bash "$repo_path/scripts/prepare-dotfiles.sh"

# Use `sudo -A` when SUDO_ASKPASS is set (lets non-TTY callers like Claude Code
# authenticate via secure-askpass); fall back to plain `sudo` otherwise.
SUDO=("sudo")
[[ -n "$SUDO_ASKPASS" ]] && SUDO=("sudo" "-A")

"${SUDO[@]}" echo "Authenticated." || exit

# It won't find paths not staged, we git add .
git add .

# ---- Host selection ----
if [[ "$HOSTNAME" = "nixos" ]] || $reconfigure; then
    echo -n "Enter Host: "
    read -r host
else
    host=$HOSTNAME
fi

# ---- Nix rebuild (no flake update) ----
"${SUDO[@]}" nixos-rebuild switch --flake "./#$host" --impure

# It won't find paths not staged, we git add .
git add .

df -h /boot

# Apply theme and key binding changes to an existing local tmux server.
if command -v tmux >/dev/null 2>&1 && tmux has-session 2>/dev/null; then
    tmux source-file "$HOME/.config/tmux/tmux.conf"
fi

# Reload Hyprland so any new keybinds / windowrules in dotfiles take effect
# without dropping the user back onto a stock-default layout. Skipped on
# hosts without Hyprland (ace, chrono).
if command -v hyprctl >/dev/null 2>&1 && [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
    hyprctl reload
fi
