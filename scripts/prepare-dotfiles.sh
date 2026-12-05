#!/usr/bin/env bash
set -euo pipefail

repo_path="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
config_path="${1:-$HOME/.config}"
catppuccin_version="v2.3.0"
plugin_path="$config_path/tmux/plugins/tmux"

# Use the revisions recorded by this checkout. Do not follow upstream branches.
if [[ -e "$repo_path/themes/.git" ]] && \
   [[ -n "$(git -C "$repo_path/themes" status --porcelain)" ]]; then
    echo "Theme preparation failed. themes/ has uncommitted changes. Commit or stash them, then retry." >&2
    exit 1
fi
git -C "$repo_path" submodule sync --recursive
if ! git -C "$repo_path" submodule update --init --recursive --checkout; then
    echo "Dotfile preparation failed. A submodule could not be checked out. Check repository access, then retry." >&2
    exit 1
fi

mkdir -p "$config_path/tmux/plugins"
if [[ ! -f "$config_path/tmux/plugins/tpm/tpm" ]]; then
    if ! git clone --quiet "$repo_path/dotfiles/default/tmux/plugins/tpm" "$config_path/tmux/plugins/tpm"; then
        echo "TPM installation failed. Its destination could not be populated. Check the tmux/plugins/tpm directory, then retry." >&2
        exit 1
    fi
fi
if [[ ! -f "$plugin_path/catppuccin.tmux" ]]; then
    if ! git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$catppuccin_version" \
        https://github.com/catppuccin/tmux "$plugin_path"; then
        echo "Theme plugin installation failed. Catppuccin could not be checked out. Check network access and tmux/plugins/tmux, then retry." >&2
        exit 1
    fi
fi

# Keep the theme renderer consistent across machines. Custom flavor links are
# untracked files, so they do not prevent switching a clean plugin checkout.
if [[ ! -e "$plugin_path/.git" ]] || \
   [[ -n "$(git -C "$plugin_path" status --porcelain --untracked-files=no)" ]]; then
    echo "Theme plugin preparation failed. Catppuccin is not a clean Git checkout. Preserve its edits, then restore its checkout." >&2
    exit 1
fi
if ! git -C "$plugin_path" rev-parse --verify --quiet "$catppuccin_version^{commit}" >/dev/null; then
    git -C "$plugin_path" fetch --depth 1 origin tag "$catppuccin_version"
fi
git -C "$plugin_path" checkout --quiet --detach "$catppuccin_version"

bash "$repo_path/scripts/link-tmux-themes.sh" "$repo_path" "$config_path"
