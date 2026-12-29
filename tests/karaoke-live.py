#!/usr/bin/env python3
"""Run manually in a desktop session: python3 tests/karaoke-live.py PACKAGE/bin/karaoke.

Starts a silent monitor, checks cleanup, and stops it. Requires pactl and pw-dump.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import tempfile

command = str(Path(sys.argv[1]).resolve())


def run(*args, check=True):
    return subprocess.run(args, text=True, capture_output=True, check=check).stdout.strip()


def devices(kind):
    return json.loads(run("pactl", "-f", "json", "list", kind))


def nodes():
    return [n for n in json.loads(run("pw-dump"))
            if n["type"].endswith(":Node")
            and "karaoke" in n.get("info", {}).get("props", {}).get("node.name", "")]


def snapshot():
    return {
        "defaults": [run("pactl", "get-default-" + kind) for kind in ("sink", "source")],
        "devices": {d["name"]: {key: d.get(key) for key in ("mute", "volume", "active_port")}
                    for kind in ("sinks", "sources") for d in devices(kind)
                    if not d["name"].endswith(".monitor")},
    }


assert not nodes(), "Stop the existing karaoke session before this test."
baseline = snapshot()
settings_directory = tempfile.TemporaryDirectory(dir=Path(__file__).parents[1])
os.environ["XDG_STATE_HOME"] = settings_directory.name
try:
    print(run(command, "on", "--volume", "0"))
    initial_ids = {n["id"] for n in nodes()}
    assert len(initial_ids) == 6, initial_ids
    initial = json.loads((Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "karaoke/state.json").read_text())
    assert initial["eq"] == "tuned" and initial["reference"] == "silent", initial
    print(run(command, "on"))
    assert {n["id"] for n in nodes()} == initial_ids, "Repeated start created nodes."
    print(run(command, "--reference", "full"))
    live_ids = {n["id"] for n in nodes()}
    live_pid = run("systemctl", "--user", "show", "karaoke.service", "--property=MainPID", "--value")
    live_devices = snapshot()
    for preset in ("vocal", "vocal-notch", "megaphone", "radio", "tuned", "flat", "vocal-notch"):
        print(run(command, "--eq", preset) if preset == "vocal" else run(command, "eq", preset, "--live"))
        assert {n["id"] for n in nodes()} == live_ids, "Live EQ recreated audio nodes."
        assert run("systemctl", "--user", "show", "karaoke.service", "--property=MainPID", "--value") == live_pid
        assert snapshot() == live_devices, "Live EQ changed device volumes or routes."
        state = json.loads((Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "karaoke/state.json").read_text())
        assert state["eq"] == preset
        node = next(n for n in nodes() if n["info"]["props"]["node.name"] == "karaoke.eq")
        controls = {}
        for prop in node["info"]["params"]["Props"]:
            params = prop.get("params", [])
            controls.update(dict(zip(params[::2], params[1::2])))
        assert controls["rumble:Freq"] == {"radio": 300, "megaphone": 450}.get(preset, 100)
        assert controls["blend:Gain 2"] == (1 if preset == "flat" else 0)
        assert controls["ring:Gain"] == (-6 if preset in ("vocal-notch", "radio", "megaphone") else 0)
        assert len(nodes()) == 5
    for compressor in ("peaks", "off", "peaks"):
        print(run(command, "--compressor", compressor))
        state = json.loads((Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "karaoke/state.json").read_text())
        assert state["compressor"] == compressor
        assert len(nodes()) == 5
    for mode in ("mobile", "gentle", "standard"):
        print(run(command, "--aec", mode))
        state = json.loads((Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "karaoke/state.json").read_text())
        assert state["aec"] == mode
        assert len(nodes()) == 5
    print(run(command, "--reference", "silent"))
    for restarting in (False, True):
        if restarting:
            print(run(command, "off"))
            assert not nodes(), "Silent reference remained after shutdown."
            print(run(command))
        state = json.loads((Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "karaoke/state.json").read_text())
        assert state["reference"] == "silent"
        assert state["compressor"] == "peaks"
        assert len(nodes()) == 6
        graph = json.loads(run("pw-dump"))
        ids = {o["info"]["props"].get("node.name"): o["id"] for o in graph if o["type"].endswith(":Node")}
        references = [o["info"]["output-node-id"] for o in graph if o["type"].endswith(":Link")
                      and o["info"].get("input-node-id") == ids["karaoke.reference"]]
        assert references == [ids["karaoke.silence"], ids["karaoke.silence"]], references
    print(run(command, "--reference", "full"))
    assert len(nodes()) == 5
    print(run(command, "volume", "0"))
    stream = next(s for s in devices("sink-inputs")
                  if s.get("properties", {}).get("node.name") == "karaoke.monitor")
    assert all(v["value"] == 0 for v in stream["volume"].values())
    # Simulate a mixer adjustment and confirm it survives a bare restart.
    run("pactl", "set-sink-input-mute", str(stream["index"]), "1")
    run("pactl", "set-sink-input-volume", str(stream["index"]), "1%")
    time.sleep(1.3)
    saved = json.loads((Path(settings_directory.name) / "karaoke/settings.json").read_text())
    assert saved["volume"] == 1, saved
    print(run(command, "eq", "megaphone", "--live"))
    run("pactl", "set-sink-input-volume", str(stream["index"]), "2%")
    time.sleep(1.3)
    saved = json.loads((Path(settings_directory.name) / "karaoke/settings.json").read_text())
    assert saved["eq"] == "megaphone" and saved["volume"] == 2, saved
    print(run(command, "off"))
    assert not nodes(), "Nodes remained after shutdown."
    assert snapshot() == baseline, "Audio settings changed after shutdown."
    # Resume saved devices without flags, at zero volume for this silent test.
    saved["volume"] = 0
    (Path(settings_directory.name) / "karaoke/settings.json").write_text(json.dumps(saved))
    print(run(command))
    current = json.loads((Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "karaoke/state.json").read_text())
    assert current["source"] == saved["source"] and current["sink"] == saved["sink"]
    assert current["eq"] == "megaphone"
    stream = next(s for s in devices("sink-inputs") if s.get("properties", {}).get("node.name") == "karaoke.monitor")
    assert all(v["value"] == 0 for v in stream["volume"].values())
    print(run(command, "off"))
    assert snapshot() == baseline
    # Fail before activation when the caller selects a device that does not exist.
    result = subprocess.run([command, "on", "--source", "karaoke.nonexistent"], capture_output=True)
    assert result.returncode != 0
    assert not nodes() and snapshot() == baseline
    # Losing the AEC process must also stop the monitor and restore audio settings.
    print(run(command, "on", "--volume", "0"))
    objects = json.loads(run("pw-dump"))
    capture = next(n for n in nodes() if n["info"]["props"]["node.name"] == "karaoke.capture")
    client_id = capture["info"]["props"]["client.id"]
    client = next(o for o in objects if o["id"] == client_id)
    pid = int(client["info"]["props"]["application.process.id"])
    os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if run("systemctl", "--user", "is-active", "karaoke", check=False) not in ("active", "deactivating"):
            break
        time.sleep(0.1)
    assert not nodes(), "The monitor remained after AEC failure."
    assert snapshot() == baseline, "Audio settings changed after AEC failure."
    print(run(command, "eq", "radio", "--live"))
    assert not nodes(), "Shortcut started audio while karaoke was off."
    print("PASS: live EQ without node replacement, saved EQ/volume, shortcuts while off, and lifecycle cleanup")
finally:
    run(command, "off", check=False)
    settings_directory.cleanup()
