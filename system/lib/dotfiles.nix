{ config, lib, pkgs, inputs, ... }:

let
  cfg = config.dotfiles;
  user = cfg.username;
  repoPath = "/home/${user}/nix-config";
  defaultPath = "${repoPath}/dotfiles/default";
  overridePath = "${repoPath}/dotfiles/users/${user}";

  # Resolve source: user override if present, otherwise default.
  # Matches the old symlink.sh link_config() logic.
  resolve = app: ''
    if [ -e "${overridePath}/${app}" ]; then
      _src="${overridePath}/${app}"
    else
      _src="${defaultPath}/${app}"
    fi
  '';

  # Symlink an entire directory (for read-only app configs).
  linkDir = app: target: ''
    ${resolve app}
    ln -sfn "$_src" "${target}"
  '';

  # Symlink individual files within a directory (for apps that write back).
  linkFiles = app: target: globs: ''
    ${resolve app}
    ${lib.concatMapStringsSep "\n" (g: ''
      for f in "$_src"/${g}; do
        [ -e "$f" ] && ln -sf "$f" "${target}/$(${pkgs.coreutils}/bin/basename "$f")"
      done
    '') globs}
  '';

in
{
  options.dotfiles.username = lib.mkOption {
    type = lib.types.str;
    description = "Primary user whose dotfiles are deployed by the activation script.";
  };

  config = lib.mkIf (cfg.username != "") {
    system.activationScripts.dotfiles = {
      text = ''
        # Guard: skip if repo isn't cloned yet (fresh install).
        [ -d "${repoPath}/dotfiles" ] || exit 0

        cfg="/home/${user}/.config"
        mkdir -p "$cfg"

        # ── Fish (file-level: fish writes fish_variables & completions) ──
        # If fish/tmux are old-style directory symlinks, replace with real dirs.
        [ -L "$cfg/fish" ] && rm -f "$cfg/fish"
        [ -L "$cfg/tmux" ] && rm -f "$cfg/tmux"
        mkdir -p "$cfg/fish/conf.d" "$cfg/fish/functions" "$cfg/fish/completions"
        ${resolve "fish"}
        ln -sf "$_src/config.fish" "$cfg/fish/config.fish"
        for f in "$_src/conf.d/"*.fish; do
          [ -e "$f" ] && ln -sf "$f" "$cfg/fish/conf.d/$(${pkgs.coreutils}/bin/basename "$f")"
        done
        for f in "$_src/functions/"*.fish; do
          [ -e "$f" ] && ln -sf "$f" "$cfg/fish/functions/$(${pkgs.coreutils}/bin/basename "$f")"
        done
        for f in "$_src/completions/"*.fish; do
          [ -e "$f" ] && ln -sf "$f" "$cfg/fish/completions/$(${pkgs.coreutils}/bin/basename "$f")"
        done
        chown -R ${user}:users "$cfg/fish" 2>/dev/null || true

        # ── Tmux (file-level: TPM writes to plugins/) ──
        mkdir -p "$cfg/tmux/plugins"
        ${resolve "tmux"}
        ln -sf "$_src/tmux.conf" "$cfg/tmux/tmux.conf"
        ln -sf "$_src/tmux-nerd-font-window-name.yml" "$cfg/tmux/tmux-nerd-font-window-name.yml"
        ln -sfn "$_src/scripts" "$cfg/tmux/scripts"
        # Bootstrap TPM if missing
        if [ ! -d "$cfg/tmux/plugins/tpm" ]; then
          ${pkgs.git}/bin/git clone --depth 1 \
            https://github.com/tmux-plugins/tpm \
            "$cfg/tmux/plugins/tpm" 2>/dev/null || true
        fi
        # Drop Startino flavors into the catppuccin/tmux plugin's themes/ dir
        # via symlink, so re-pulling ~/themes refreshes them automatically.
        # Guarded: only runs after TPM has installed catppuccin/tmux on first
        # tmux start, and only if the user's ~/themes clone is present.
        if [ -d "$cfg/tmux/plugins/tmux/themes" ] && \
           [ -d "/home/${user}/themes/ports/tmux/dist" ]; then
          for flavor in mercury mars jupiter neptune; do
            ln -sfn \
              "/home/${user}/themes/ports/tmux/dist/catppuccin_$flavor"_tmux.conf \
              "$cfg/tmux/plugins/tmux/themes/catppuccin_$flavor"_tmux.conf
          done
        fi
        chown -R ${user}:users "$cfg/tmux" 2>/dev/null || true

        # ── Read-only apps (directory-level symlinks) ──
        ${linkDir "nvim" "$cfg/nvim"}
        ${linkDir "kitty" "$cfg/kitty"}
        ${linkDir "mako" "$cfg/mako"}
        ${linkDir "btop" "$cfg/btop"}
        ${linkDir "tofi" "$cfg/tofi"}
        ${linkDir "rofi" "$cfg/rofi"}
        ${linkDir "waybar" "$cfg/waybar"}
        ${linkDir "eww" "$cfg/eww"}
        ${linkDir "xdg-desktop-portal" "$cfg/xdg-desktop-portal"}

        # ── ags (per-file symlinks + generated package.json) ──
        # ags v2 needs a package.json next to app.ts so its esbuild step
        # can resolve the `astal` import. The astal-gjs path lives in the
        # nix store and changes when ags upgrades, so we regenerate the
        # file each rebuild rather than commit a stale path.
        rm -rf "$cfg/ags"
        mkdir -p "$cfg/ags/widget"
        ${resolve "ags"}
        for f in "$_src"/*.ts "$_src"/*.tsx "$_src"/*.scss "$_src"/tsconfig.json; do
          [ -e "$f" ] && ln -sf "$f" "$cfg/ags/$(${pkgs.coreutils}/bin/basename "$f")"
        done
        for f in "$_src/widget/"*.tsx "$_src/widget/"*.ts; do
          [ -e "$f" ] && ln -sf "$f" "$cfg/ags/widget/$(${pkgs.coreutils}/bin/basename "$f")"
        done
        cat > "$cfg/ags/package.json" <<JSON
        {
          "name": "kbd-cheatsheet",
          "private": true,
          "dependencies": {
            "astal": "${inputs.ags.packages.${pkgs.stdenv.hostPlatform.system}.gjs}/share/astal/gjs"
          }
        }
        JSON
        chown -R ${user}:users "$cfg/ags" 2>/dev/null || true

        # ── Locals ──
        mkdir -p "/home/${user}/.local/share"
        ${linkDir "icons" "/home/${user}/.local/share/icons"}
        ln -sfn /run/current-system/sw/share/X11/fonts "/home/${user}/.local/share/fonts"

        # ── Hyprland (sub-dir symlinks + compose hyprland.lua) ──
        # Hyprland deprecated the hyprlang .conf format in 0.55 and removes it
        # entirely in 0.57, so the config is Lua. Hyprland prefers
        # hyprland.lua and only falls back to hyprland.conf when it is absent
        # — and it decides once, at startup, so switching needs a fresh
        # session, not `hyprctl reload`.
        #
        # require() paths are resolved relative to the directory holding
        # hyprland.lua (i.e. ~/.config/hypr), never relative to the requiring
        # file, so these stay root-relative all the way down.
        mkdir -p "$cfg/hypr"
        ln -sfn "${defaultPath}/hypr/hosts" "$cfg/hypr/hosts"
        ln -sfn "${defaultPath}/hypr/users" "$cfg/hypr/users"
        ln -sfn "${defaultPath}/hypr/shared" "$cfg/hypr/shared"
        # Write atomically. Hyprland hot-reloads on config change AND regenerates
        # a stub if its config file goes missing, so a plain rm-then-write leaves
        # a live session momentarily configless and it reloads that stub
        # ("This config is a STUB! This should never be generated."). Renaming
        # over the file means it is never absent.
        _hostname="$(${pkgs.hostname}/bin/hostname)"
        printf 'require("users/%s/default")\nrequire("hosts/%s/default")\n' \
          "${user}" "$_hostname" > "$cfg/hypr/.hyprland.lua.new"
        chown ${user}:users "$cfg/hypr/.hyprland.lua.new" 2>/dev/null || true
        mv -f "$cfg/hypr/.hyprland.lua.new" "$cfg/hypr/hyprland.lua"
        # Legacy hyprlang entrypoint is dead (removed upstream in 0.57). A
        # still-running .conf session will keep rewriting its stub until it is
        # restarted; that is harmless, since Hyprland prefers hyprland.lua.
        rm -f "$cfg/hypr/hyprland.conf"

        # ── Root config ──
        rm -rf /root/.config
        mkdir -p /root/.config
        ln -sfn /home/${user}/.config /root/.config
      '';
      deps = [ "users" ];
    };
  };
}
