#!/usr/bin/env bash
set -euo pipefail

repo_path="$1"
config_path="$2"
source_path="$repo_path/themes/ports/tmux/dist"
plugin_path="$config_path/tmux/plugins/tmux"

# Check every dependency before changing the live theme links.
for flavor in mercury mars jupiter neptune; do
    if [[ ! -r "$source_path/catppuccin_${flavor}_tmux.conf" ]]; then
        echo "Theme deployment failed. The $flavor theme file is missing. Run ./scripts/prepare-dotfiles.sh from the repository." >&2
        exit 1
    fi
done
if [[ ! -r "$repo_path/themes/ports/kitty/dist/startino-neptune.conf" ]] || \
   [[ ! -f "$plugin_path/catppuccin.tmux" ]] || \
   [[ ! -d "$plugin_path/themes" ]] || \
   [[ ! -f "$config_path/tmux/plugins/tpm/tpm" ]]; then
    echo "Theme deployment failed. A theme or tmux plugin is missing. Run ./scripts/prepare-dotfiles.sh from the repository." >&2
    exit 1
fi

for flavor in mercury mars jupiter neptune; do
    ln -sfnT "$source_path/catppuccin_${flavor}_tmux.conf" \
        "$plugin_path/themes/catppuccin_${flavor}_tmux.conf"
done
