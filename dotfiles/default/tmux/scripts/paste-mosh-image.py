#!/usr/bin/env python3
"""Upload a Wayland clipboard image and paste its path into a Mosh pane."""

import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import uuid


IMAGE_TYPES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}


def run(*args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, timeout=10, **kwargs)


def mosh_target(tty):
    """Find the foreground Mosh process on this pane's terminal only."""
    rows = run("ps", "-t", tty, "-o", "pid=,pgid=,tpgid=,comm=").stdout.decode()
    for row in rows.splitlines():
        pid, group, foreground, name = row.split(maxsplit=3)
        if group != foreground or name != "mosh-client":
            continue
        try:
            process = Path("/proc") / pid
            argv = process.joinpath("cmdline").read_bytes().split(b"\0")
            # Mosh stores the original SSH destination in its process title.
            title = b" ".join(argv[1:]).decode()
            match = re.match(r"-# ([A-Za-z0-9_@.\[\]:-]+) (?=\S)", title)
            if match and not match[1].startswith("-"):
                # Include start time so PID reuse cannot redirect a late paste.
                start = process.joinpath("stat").read_text().rsplit(")", 1)[1].split()[19]
                return pid, start, match[1]
        except (OSError, UnicodeError):
            continue
    return None


def clipboard_image():
    types = run("wl-paste", "--list-types").stdout.decode().splitlines()
    for mime, suffix in IMAGE_TYPES.items():
        if mime in types:
            data = run("wl-paste", "--no-newline", "--type", mime).stdout
            if not data:
                raise ValueError("The clipboard image is empty. Copy the image again.")
            return data, suffix
    return None


def upload(host, data, suffix):
    if suffix not in IMAGE_TYPES.values():
        raise ValueError("The image type is unsupported. Copy a PNG, JPEG, WebP, or GIF image.")
    # One SSH connection carries the image on stdin. Clear configured forwards
    # so a paste does not compete with other tunnels (for example, Chrome CDP).
    script = f"""set -eu
umask 077
directory=$(mktemp -d /tmp/mosh-clipboard.XXXXXXXXXX)
trap 'rm -rf -- "$directory"' EXIT HUP INT TERM
cat > "$directory/clipboard.{suffix}"
test -s "$directory/clipboard.{suffix}"
printf 'MOSH_IMAGE=%s/clipboard.{suffix}\\n' "$directory"
trap - EXIT HUP INT TERM
"""
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
         "-o", "ClearAllForwardings=yes", "-o", "RequestTTY=no",
         "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2",
         "--", host, "sh -c " + shlex.quote(script)],
        input=data, capture_output=True, check=True, timeout=60,
    )
    paths = re.findall(
        rb"^MOSH_IMAGE=(/tmp/mosh-clipboard\.[A-Za-z0-9]+/clipboard\." + suffix.encode() + rb")$",
        result.stdout, re.MULTILINE,
    )
    if len(paths) != 1:
        raise ValueError("The upload returned no valid image path. Check SSH access and retry.")
    return paths[0]


def paste(socket, pane):
    def tmux(*args, **kwargs):
        return run("tmux", "-S", socket, *args, **kwargs)

    def notify(message):
        tmux("display-message", "-d", "6000", "-t", pane, message)

    try:
        tty = tmux("display-message", "-p", "-t", pane, "#{pane_tty}").stdout.decode().strip()
        target = mosh_target(tty)
        if target is None:
            tmux("send-keys", "-t", pane, "C-v")
            return
        # A reconnect can change the Wayland socket or SSH agent. Read only
        # these connection settings from the target session's environment.
        for name in ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK"):
            value = subprocess.run(
                ["tmux", "-S", socket, "show-environment", "-t", pane, name],
                capture_output=True, timeout=10,
            ).stdout.decode().strip()
            if value.startswith(name + "="):
                os.environ[name] = value.split("=", 1)[1]
            elif value == "-" + name:
                os.environ.pop(name, None)
        image = clipboard_image()
        if image is None:
            tmux("send-keys", "-t", pane, "C-v")
            return
        notify("Uploading clipboard image...")
        path = upload(target[2], *image)
        if mosh_target(tty) != target:
            raise ValueError("The Mosh session changed during upload. Copy the image and paste again.")
        buffer = "mosh-image-" + uuid.uuid4().hex
        tmux("load-buffer", "-b", buffer, "-", input=path)
        try:
            # Bracketed paste lets Codex recognize an image path, and prevents
            # the path from being executed if the remote foreground is a shell.
            tmux("paste-buffer", "-d", "-p", "-b", buffer, "-t", pane)
        finally:
            subprocess.run(["tmux", "-S", socket, "delete-buffer", "-b", buffer],
                           capture_output=True, timeout=10)
        notify("Image pasted. Add your prompt, then press Enter.")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        if isinstance(error, ValueError):
            reason = str(error)
        elif isinstance(error, subprocess.TimeoutExpired):
            reason = "The clipboard or SSH request timed out. Check the connection and retry."
        else:
            reason = "Clipboard access or SSH failed. Check wl-paste and SSH access, then retry."
        notify("Image paste failed. " + reason)


if __name__ == "__main__":
    paste(*sys.argv[1:])
