# Images over Mosh

Run `mosh pluto` inside local tmux. Copy an image, then press `Ctrl+V` in
the remote Codex or Claude prompt. Add your message, then press Enter.

The shortcut reads the local Wayland clipboard with `wl-paste`. It uploads
the image through a separate SSH connection and pastes its remote file path.
Codex and Claude attach the pasted path as `[Image #1]`.
The clipboard contents stay unchanged.

The shortcut supports PNG, JPEG, WebP, and GIF images. It requires Python 3,
`wl-paste`, and noninteractive SSH access to the Mosh destination. It uses
the SSH host alias from the foreground Mosh process, including its configured
user, port, and identity. Put the host immediately after `mosh`; configure
SSH options in `~/.ssh/config`. Custom Mosh `--ssh` options are not copied.

Images stay in private `/tmp/mosh-clipboard.*` directories on the remote host
until its temporary-file cleanup removes them. You can remove these directories
when the conversations no longer need their images.

Other panes and non-image clipboard contents retain their usual `Ctrl+V`
behavior. Use the terminal's `Ctrl+Shift+V` shortcut to paste ordinary text.
This feature requires local tmux and does not forward the remote clipboard.
