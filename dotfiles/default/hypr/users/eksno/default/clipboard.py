#!/usr/bin/env python3
"""Search local text and image history from Hyprland."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

os.umask(0o077)
runtime = Path(os.environ["XDG_RUNTIME_DIR"])
# The live session can use the pinned packages before the next NixOS rebuild.
tools = Path.home() / ".local/state/clipboard-tools"
os.environ["PATH"] += f":{tools}/cliphist/bin:{tools}/rofi/bin"


def watch():
    for kind in ("text", "image"):
        unit = "clipboard-" + kind
        if sp.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode == 0:
            continue
        sp.run(["systemd-run", "--user", "--collect", "--unit", unit,
                "--setenv=WAYLAND_DISPLAY", "--setenv=PATH", "--property=Restart=on-failure",
                "wl-paste", "--type", kind, "--watch", "cliphist", "store"], check=True)


def active_window():
    return json.loads(sp.check_output(["hyprctl", "activewindow", "-j"]))


def menu(rows, message):
    result = sp.run(["rofi", "-no-config", "-dmenu", "-i", "-no-custom", "-show-icons",
                     "-format", "i", "-p", "Clipboard", "-mesg", message,
                     "-kb-accept-custom", "", "-kb-custom-1", "Control+Return",
                     "-kb-delete-entry", "", "-kb-custom-2", "Shift+Delete",
                     "-kb-custom-3", "Alt+3", "-theme-str",
                     'window {width: 48%;} listview {lines: 9;} element-icon {size: 2.2em;}'],
                    input="\n".join(rows).encode(), stdout=sp.PIPE)
    index = result.stdout.strip()
    return result.returncode, int(index) if index.isdigit() else -1


def picker():
    target = active_window()
    while True:
        lines = sp.check_output(["cliphist", "-preview-width", "180", "list"]).splitlines()
        if not lines:
            sp.run(["notify-send", "Clipboard history", "Copy text or a screenshot to get started"])
            return
        with tempfile.TemporaryDirectory(dir=runtime) as tmp:
            rows = []
            for line in lines:
                key, _, preview = line.partition(b"\t")
                label = preview.decode(errors="replace").replace("\x00", "").replace("\x1f", "")
                image = re.match(r"^\[\[ binary .* (png|jpg|jpeg|bmp|gif|webp) ", label)
                if image and key.isdigit() and len(rows) < 60:
                    path = Path(tmp) / (key.decode() + "." + image[1])
                    with path.open("wb") as output:
                        sp.run(["cliphist", "decode"], input=line, stdout=output, check=True)
                    label += "\x00icon\x1f" + str(path)
                rows.append(label)
            action, index = menu(rows, "Enter  Paste    Ctrl+Enter  Copy    Shift+Delete  Remove    Alt+3  Clear history")
        if action == 12:
            if menu(["Cancel", "Clear clipboard history"], "Remove all saved items?") == (0, 1):
                sp.run(["cliphist", "wipe"], check=True)
                return
            continue
        if not 0 <= index < len(lines):
            return
        if action == 11:
            sp.run(["cliphist", "delete"], input=lines[index], check=True)
            continue
        if action not in (0, 10):
            return
        data = sp.check_output(["cliphist", "decode"], input=lines[index])
        sp.run(["wl-copy"], input=data, check=True)
        if action == 0 and target.get("address"):
            time.sleep(.1)
            if active_window().get("address") == target["address"]:
                keys = ["29:1", "47:1", "47:0", "29:0"]
                if target.get("class", "").lower() in ("kitty", "alacritty", "foot"):
                    keys = ["42:1", *keys, "42:0"]
                sp.run(["ydotool", "key", *keys], check=True)
            else:
                sp.run(["notify-send", "Focus changed", "Selection copied to the clipboard"])
        return


if __name__ == "__main__":
    if sys.argv[1:] == ["watch"]:
        watch()
    else:
        with (runtime / "clipboard-picker.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit()
            picker()
