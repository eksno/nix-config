#!/usr/bin/env bash

# Verify not sudo
[[ -z $SUDO_USER ]] && echo "Running" || exit

repo_path="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$repo_path" || exit 1

# ---- Parse args ----
do_nix=false
reconfigure=false
no_lock=false
for arg in "$@"; do
    case "$arg" in
        nix) do_nix=true ;;
        reconfigure) reconfigure=true ;;
        nolock) no_lock=true ;;
        *) echo "Unknown arg: $arg" >&2; echo "Usage: $0 [nix] [reconfigure] [nolock]" >&2; exit 1 ;;
    esac
done

# `reconfigure` alone: prompt for host + rebuild
if $reconfigure && ! $do_nix; then
    do_nix=true
fi

# Bare invocation: nix only
if ! $do_nix; then
    do_nix=true
fi

# ---- Disk pressure guard ----
# Rebuilding on a nearly-full disk half-applies: `system.activationScripts.dotfiles`
# clears the ~/.config symlinks, then hits ENOSPC before writing them back, so the
# session lands on a stock-default Hyprland. A nixpkgs bump can add tens of GB of
# store paths, so check before building and offer to collect garbage instead.
# Silence with DISK_WARN_THRESHOLD=100. See FIXES.md.
: "${DISK_WARN_THRESHOLD:=85}"
if [[ -z "${NIXCFG_SKIP_DISK_CHECK:-}" ]]; then
    disk_mounts=("/")
    mountpoint -q /boot 2>/dev/null && disk_mounts+=("/boot")

    worst_pct=0
    worst_mount=""
    for mount in "${disk_mounts[@]}"; do
        pct=$(df --output=pcent "$mount" 2>/dev/null | tail -1 | tr -dc '0-9')
        [[ -z "$pct" ]] && continue
        if ((pct > worst_pct)); then
            worst_pct=$pct
            worst_mount=$mount
        fi
    done

    if ((worst_pct >= DISK_WARN_THRESHOLD)); then
        worst_avail=$(df -h "$worst_mount" | awk 'NR==2 {print $4}')
        echo
        echo "⚠  Disk usage on $worst_mount is at ${worst_pct}% (${worst_avail} free)."
        echo "   Rebuilding this full risks a half-applied activation (cleared dotfile symlinks)."
        if [[ -t 0 ]]; then
            read -r -p "   Running gc.sh instead is recommended. Run it? (Y/n) " gc_reply
            if [[ ! "$gc_reply" =~ ^[Nn] ]]; then
                echo "   Handing off to gc.sh — it runs update.sh itself once space is freed."
                # Guard the recursion: gc.sh ends by calling update.sh again.
                export NIXCFG_SKIP_DISK_CHECK=1
                # Forward our args: gc.sh re-runs update.sh, and dropping `nolock`
                # here turned a pinned rebuild into a nixpkgs bump. See FIXES.md.
                exec ./gc.sh "$@"
            fi
            echo "   Continuing without garbage collection."
        else
            echo "   Non-interactive shell — continuing anyway. Run ./gc.sh first if this fails."
        fi
    fi
fi

# Prepare the pinned themes and tmux plugins before changing the system.
bash "$repo_path/scripts/prepare-dotfiles.sh" || exit 1

# Use `sudo -A` when SUDO_ASKPASS is set (lets non-TTY callers like Claude Code
# authenticate via secure-askpass); fall back to plain `sudo` otherwise.
SUDO=("sudo")
[[ -n "$SUDO_ASKPASS" ]] && SUDO=("sudo" "-A")

"${SUDO[@]}" echo "Authenticated." || exit

# It won't find paths not staged, we git add .
git add .

# ---- Host selection (only needed for nix rebuild) ----
if $do_nix; then
    if [[ "$HOSTNAME" = "nixos" ]] || $reconfigure; then
        echo -n "Enter Host: "
        read -r host
    else
        host=$HOSTNAME
    fi
fi

# ---- Metered-connection guard (data saver) ----
# On the "verse" phone hotspot (or any metered uplink), skip `nix flake update`:
# repinning against unstable pulls multi-GB from cache.nixos.org. The rebuild
# then reuses the existing lock and is nearly download-free.
metered=false
if [[ -e /run/data-saver ]]; then
    metered=true
elif command -v nmcli >/dev/null 2>&1; then
    if nmcli -t -f NAME connection show --active 2>/dev/null | grep -qx "verse"; then
        metered=true
    else
        while IFS= read -r dev; do
            [[ -z "$dev" || "$dev" == "lo" ]] && continue
            if nmcli -t -f GENERAL.METERED device show "$dev" 2>/dev/null | grep -q 'METERED:yes'; then
                metered=true
                break
            fi
        done < <(nmcli -t -f DEVICE connection show --active 2>/dev/null)
    fi
fi
$metered && echo "⚠  Metered connection detected — skipping 'nix flake update' to save data."

# `nolock`: rebuild against the current flake.lock (no nixpkgs bump). Use when
# a fresh nixpkgs breaks eval and you just want to apply local changes.
if $no_lock; then
    echo "⚠  nolock: skipping 'nix flake update', building against the current flake.lock."
    metered=true
fi

# Refresh verse's coding tools from their release channels as the normal user.
if [[ "$host" == verse && "$USER" == eksno ]] && ! $metered; then
    bun add --global @openai/codex@latest ||
        echo "Codex update failed; continuing the system update." >&2
    if [[ -x "$HOME/.local/bin/claude" ]]; then
        "$HOME/.local/bin/claude" update ||
            echo "Claude Code update failed; continuing the system update." >&2
    fi
fi

# ---- Nix rebuild (dotfiles are deployed via system.activationScripts.dotfiles) ----
if $do_nix; then
    # Update flake.lock (make sure it's synced up, can fail but should be fine)
    $metered || "${SUDO[@]}" nix flake update

    # It won't find paths not staged, we git add .
    git add .

    # Apply the updates
    "${SUDO[@]}" nixos-rebuild switch --flake "./#$host" --impure || exit 1

    # It won't find paths not staged, we git add .
    git add .

    # Update flake.lock (required again to update after package install)
    $metered || nix flake update

    df -h /boot

    # Apply theme and key binding changes to an existing local tmux server.
    if command -v tmux >/dev/null 2>&1 && tmux has-session 2>/dev/null; then
        tmux source-file "$HOME/.config/tmux/tmux.conf"
    fi

    # Reload Hyprland so any new keybinds / windowrules in dotfiles take
    # effect without dropping the user back onto a stock-default layout.
    # Skipped on hosts without Hyprland (ace, chrono).
    if command -v hyprctl >/dev/null 2>&1 && [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
        hyprctl reload
    fi
fi

# ---- Proactively configure secure-askpass if missing ----
# Lets `sudo -A` work in non-TTY shells (Claude Code's `!`, scripts, etc.)
# without weakening sudoers. Prompts only when no encrypted password file exists.
askpass_manager="$HOME/.local/share/secure-askpass/askpass-manager"
if [[ -x "$askpass_manager" ]] \
   && [[ ! -e "$HOME/.sudo_askpass.age" ]] \
   && [[ ! -e "$HOME/.sudo_askpass.ssh" ]]; then
    echo
    echo "secure-askpass isn't configured yet — setting it up now so \`sudo -A\` works."
    "$askpass_manager" set
fi
