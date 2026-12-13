# Main fish configuration file
# Author: Jonas Lindberg

# Disable default welcome message
set -g fish_greeting

# Path configuration
fish_add_path ~/.local/bin
fish_add_path ~/.cargo/bin
fish_add_path ~/.npm/bin

# Set editor
set -gx EDITOR nvim
set -gx VISUAL nvim

# Source all files from conf.d directory
for file in ~/.config/fish/conf.d/*.fish
    source $file
end

# Bitwarden SSH agent
set -gx SSH_AUTH_SOCK "$HOME/.bitwarden-ssh-agent.sock"

# Set GPG TTY for proper GPG agent operation
if status is-interactive
    set -gx GPG_TTY (tty)
    if type -q gpg-connect-agent
        gpg-connect-agent updatestartuptty /bye >/dev/null
    end
end

# Set terminal colors
if test -e ~/.dir_colors
    if type -q dircolors
        eval (dircolors -c ~/.dir_colors)
    end
end

# Custom user functions
function reload
    source ~/.config/fish/config.fish
    echo "Fish config reloaded!"
end

# NixOS specific settings
if test -e /etc/NIXOS
    # Add any NixOS-specific settings here
    set -gx NIX_PATH $HOME/.nix-defexpr/channels:/nix/var/nix/profiles/per-user/root/channels
end

# zoxide
zoxide init fish --cmd cd | source
fish_add_path $HOME/.local/bin

if type -q bun
    fish_add_path --global --move (bun pm bin -g)
end
