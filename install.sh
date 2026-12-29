#!/usr/bin/env bash
set -e

# Verify not sudo
[[ -z $SUDO_USER ]] && echo "Running" || exit

repo_path="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bash "$repo_path/scripts/prepare-dotfiles.sh"

sudo mv /etc/nixos /etc/nixos.bak  # Backup the original configuration
sudo ln -s ~/nix-config/ /etc/nixos

echo "Done! Continue with installation by reading the README"
