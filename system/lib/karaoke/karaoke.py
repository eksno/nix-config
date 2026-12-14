#!/usr/bin/env python3
"""Temporary laptop microphone monitoring with a speaker reference for WebRTC AEC."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

UNIT = "karaoke.service"
SOURCE = "karaoke.microphone"
MONITOR = "karaoke.monitor"
EQ_PRESETS = {"vocal": (100, 300, -3, 6500, .8), "radio": (300, 1200, 2, 3200, .8),
              "tuned": (100, 564, -12, 6500, 10), "megaphone": (450, 1500, 3, 4500, 1.0)}
EQ_PRESETS["vocal-notch"] = EQ_PRESETS["vocal"]
# Measured with these microphones and the laptop speakers in this room.
# Frequency, Q, and cut in dB; uncalibrated sources retain the original profile.
RING_PROFILES = {
    "alsa_input.usb-046d_HD_Pro_Webcam_C920-02.analog-stereo": (545, 10, -6),
    "alsa_input.usb-Shenzhen_Hollyland_Technology_Co._Ltd_Wireless_microphone_24822523QJ2-01.analog-stereo": (1340, 10, -9),
}
# Levels from the successful listening test; other hardware keeps its own gain.
HARDWARE_LEVELS = {
    "alsa_input.usb-046d_HD_Pro_Webcam_C920-02.analog-stereo": 30,
}


def run(*args, check=True):
    result = subprocess.run([str(a) for a in args], text=True, capture_output=True, timeout=10)
    if check and result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr.strip()}. Run karaoke status for details.")
    return result.stdout.strip()


def pulse(*args):
    return run("pactl", *args)


def items(kind):
    return json.loads(pulse("--format=json", "list", kind))


def port_for(device, kind):
    ports = [p for p in device.get("ports", [])
             if p.get("availability") != "not available"]
    if kind == "sink":
        ports = [p for p in ports if p.get("type", "").lower() == "speaker"
                 or "speaker" in p["name"].lower()]
    else:
        ports = [p for p in ports if not any(s in (p["name"] + p.get("description", "")).lower()
                                            for s in ("headset", "headphone"))]
        ports = [p for p in ports if p.get("type", "").lower() == "mic"]
    return max(ports, key=lambda p: p.get("priority", 0), default=None)


def available_microphones(devices):
    return [d for d in devices
            if not d["name"].endswith(".monitor")
            and not d["name"].startswith("karaoke.")
            and d.get("properties", {}).get("device.class") != "monitor"
            and (not d.get("ports") or any(p.get("availability") != "not available" for p in d["ports"]))]


def microphone_label(device):
    props = device.get("properties", {})
    bus = props.get("device.bus", "")
    if bus in ("pci", "platform"):
        ports = [p for p in device.get("ports", []) if p.get("availability") != "not available"]
        label = max(ports, key=lambda p: p.get("priority", 0), default={}).get("description", device.get("description", device["name"]))
        return label + " (built-in / wired)"
    label = device.get("description", device["name"])
    if bus == "usb":
        label += " (USB)"
    elif device["name"].startswith("bluez_input."):
        label += " (Bluetooth)"
    return label


def pick_microphone(devices):
    candidates = available_microphones(devices)
    if not candidates:
        raise RuntimeError("No microphone is available. Connect a microphone and run karaoke mic again.")
    if not sys.stdin.isatty():
        raise RuntimeError("Open karaoke mic in a terminal to choose a microphone, or use --source with a name from karaoke devices --list.")
    rows = [d["name"] + "\t" + microphone_label(d).replace("\n", " ").replace("\t", " ") for d in candidates]
    result = subprocess.run([
        "fzf", "--no-multi", "--height=40%", "--layout=reverse", "--border",
        "--delimiter=\t", "--with-nth=2..", "--prompt=Microphone > ",
        "--header=Type to filter | Enter: start with this mic | Esc: cancel"],
        input="\n".join(rows) + "\n", stdout=subprocess.PIPE, text=True)
    if result.returncode in (1, 130):
        print("Microphone selection cancelled.")
        return None
    selected = result.stdout.split("\t", 1)[0]
    if result.returncode or selected not in {d["name"] for d in candidates}:
        raise RuntimeError("The microphone picker failed. Use karaoke devices --list and --source NAME.")
    return selected


def select_device(devices, kind, explicit=None):
    if explicit:
        eligible = available_microphones(devices) if kind == "source" else devices
        matches = [d for d in eligible if d["name"] == explicit]
        if not matches:
            matches = [d for d in eligible if explicit.casefold() in
                       (d["name"] + " " + d.get("description", "")).casefold()]
        if len(matches) != 1:
            raise RuntimeError(f"Device selection failed: {explicit!r} matched {len(matches)} available devices. Run karaoke mic to choose a microphone, or karaoke devices --list for names.")
        return matches[0], port_for(matches[0], kind)
    candidates = []
    for device in devices:
        props = device.get("properties", {})
        if props.get("device.class") == "monitor" or device["name"].endswith(".monitor"):
            continue
        if props.get("device.api") != "alsa" or props.get("device.bus") not in ("pci", "platform"):
            continue
        port = port_for(device, kind)
        if port:
            label = (device.get("description", "") + port.get("description", "")).lower()
            score = 100 if any(s in label for s in ("digital", "internal", "built-in")) else 0
            candidates.append((score + port.get("priority", 0) / 10000, device, port))
    if not candidates:
        raise RuntimeError(f"No laptop {kind} is available. Run karaoke devices, then use --{kind} NAME.")
    _, device, port = max(candidates, key=lambda c: c[0])
    return device, port


def echo_config(source, sink, mode="standard"):
    pinned = {"node.dont-reconnect": True, "node.dont-fallback": True}
    return {
        "library.name": "aec/libspa-aec-webrtc", "monitor.mode": True,
        "audio.rate": 48000, "audio.channels": 2, "audio.position": ["FL", "FR"],
        "node.latency": "480/48000",
        "aec.args": {"webrtc.gain_control": False, "webrtc.noise_suppression": False,
                     "webrtc.voice_detection": False, "webrtc.transient_suppression": False,
                     "webrtc.high_pass_filter": True, "webrtc.mobile_mode": mode == "mobile"},
        "capture.props": {**pinned, "node.name": "karaoke.capture", "target.object": source,
                          **({"node.force-quantum": 480} if source.startswith("bluez_input.") else {})},
        "source.props": {"node.name": SOURCE, "node.description": "Karaoke microphone",
                         "priority.session": 0},
        "sink.props": {**pinned, "node.name": "karaoke.reference", "target.object": sink,
                       "node.passive": False},
    }


def runtime_dir():
    path = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "karaoke"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def compressor_controls():
    return {"RMS/peak": 1, "Attack time (ms)": 2, "Release time (ms)": 150,
            "Threshold level (dB)": -12, "Ratio (1:n)": 3,
            "Knee radius (dB)": 2, "Makeup gain (dB)": 0}


def eq_nodes(preset, source=None):
    highpass, middle, gain, lowpass, middle_q = EQ_PRESETS["vocal" if preset == "flat" else preset]
    ring_frequency, ring_q, ring_gain = RING_PROFILES.get(source, (545, 10, -6))
    return [
        {"type": "builtin", "name": "input", "label": "copy"},
        {"type": "builtin", "name": "rumble", "label": "bq_highpass",
         "control": {"Freq": highpass, "Q": .707, "Gain": 0}},
        {"type": "builtin", "name": "tone", "label": "bq_peaking",
         "control": {"Freq": middle, "Q": middle_q, "Gain": gain}},
        {"type": "builtin", "name": "ring", "label": "bq_peaking",
         "control": {"Freq": ring_frequency, "Q": ring_q,
                     "Gain": ring_gain if preset in ("vocal-notch", "radio", "megaphone") else 0}},
        {"type": "builtin", "name": "treble", "label": "bq_lowpass",
         "control": {"Freq": lowpass, "Q": .707, "Gain": 0}},
        {"type": "builtin", "name": "blend", "label": "mixer",
         "control": {"Gain 1": 0 if preset == "flat" else 1,
                     "Gain 2": 1 if preset == "flat" else 0}},
    ]


def eq_config(sink, latency, preset, compressor="off", source=None):
    # Keep one graph for every preset. Flat selects the direct branch; the
    # other presets select the EQ branch, without reconnecting audio streams.
    graph = {"nodes": eq_nodes(preset, source), "inputs": ["input:In"], "outputs": ["blend:Out"],
             "links": [{"output": "input:Out", "input": "rumble:In"},
                       {"output": "rumble:Out", "input": "tone:In"},
                       {"output": "tone:Out", "input": "ring:In"},
                       {"output": "ring:Out", "input": "treble:In"},
                       {"output": "treble:Out", "input": "blend:In 1"},
                       {"output": "input:Out", "input": "blend:In 2"}]}
    if compressor == "peaks":
        library = os.environ.get("KARAOKE_COMPRESSOR_LIB")
        if not library or not Path(library).is_file():
            raise RuntimeError("Compressor plugin is unavailable. Use karaoke --compressor off.")
        graph["nodes"].append({"type": "ladspa", "name": "compressor", "plugin": library,
                               "label": "sc4m", "control": compressor_controls()})
        graph["links"].append({"output": "blend:Out", "input": "compressor:Input"})
        graph["outputs"] = ["compressor:Output"]
    pinned = {"node.dont-reconnect": True, "node.dont-fallback": True}
    return {
        "audio.rate": 48000, "audio.channels": 1, "audio.position": ["MONO"],
        "node.latency": f"{latency}/1000",
        "filter.graph": graph,
        "capture.props": {**pinned, "node.name": "karaoke.eq", "target.object": SOURCE},
        "playback.props": {**pinned, "node.name": MONITOR, "target.object": sink,
                           "node.description": "Karaoke monitor", "state.restore-props": False,
                           "volume": 0.0},
    }


def switch_live_eq(preset):
    state = runtime_dir() / "state.json"
    if not state.exists() or run("systemctl", "--user", "is-active", UNIT, check=False) != "active":
        return False
    data = json.loads(state.read_text())
    if "eq_node" not in data:
        return False
    params = [entry for node in eq_nodes(preset, data["source"]) for key, value in node.get("control", {}).items()
              for entry in (node["name"] + ":" + key, value)]
    run("pw-cli", "set-param", data["eq_node"], "Props", json.dumps({"params": params}))
    update_settings({"eq": preset})
    data["eq"] = preset
    temporary = state.with_suffix(".tmp")
    temporary.write_text(json.dumps(data))
    temporary.replace(state)
    return True


def monitor_input():
    return next((s for s in items("sink-inputs")
                 if s.get("properties", {}).get("node.name") == MONITOR), None)


def settings_path():
    root = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state")))
    return root / "karaoke/settings.json"


def load_settings():
    path = settings_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        assert isinstance(data, dict)
        for key in ("source", "sink"):
            assert isinstance(data[key], str) and data[key]
        assert type(data["volume"]) is int and 0 <= data["volume"] <= 1000
        assert type(data["latency"]) is int and 10 <= data["latency"] <= 100
        assert data.get("eq", "tuned") in ("flat", *EQ_PRESETS)
        assert data.get("aec", "standard") in ("standard", "mobile", "gentle")
        assert data.get("reference", "silent") in ("full", "silent")
        assert data.get("compressor", "off") in ("off", "peaks")
        return data
    except (ValueError, KeyError, AssertionError, TypeError) as error:
        raise RuntimeError(f"Invalid saved karaoke settings: {path}. Remove the file to reset defaults.") from error


def save_settings(data):
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data))
    temporary.replace(path)


def update_settings(changes):
    # Controller EQ changes and worker mixer-volume updates must merge rather
    # than overwrite one another with an old copy of the settings.
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (path.parent / "settings.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = load_settings()
        saved.update(changes)
        save_settings(saved)


def set_volume(value):
    stream = monitor_input()
    if stream is None:
        raise RuntimeError("The karaoke monitor is unavailable. Run karaoke on first.")
    pulse("set-sink-input-volume", stream["index"], f"{value}%")


def apply_hardware_levels(devices, restore):
    for kind, device in devices:
        name = device["name"]
        if kind == "source" and name in HARDWARE_LEVELS:
            # Save every channel, even when already at the target level. Mixer
            # changes during karaoke must not replace the pre-session snapshot.
            values = tuple(str(v["value"]) for v in device["volume"].values())
            restore.append((f"set-{kind}-volume", name, values))
            pulse(f"set-{kind}-volume", name, f"{HARDWARE_LEVELS[name]}%")


def restore_hardware_levels(restore):
    for command, name, values in reversed(restore):
        try:
            pulse(command, name, *values)
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            print(f"Could not restore {command}: {error}", file=sys.stderr)


def wait_for(test, children):
    for _ in range(60):
        if any(p.poll() is not None for p in children):
            raise RuntimeError("An audio process stopped. Run journalctl --user -u karaoke for details.")
        result = test()
        if result:
            return result
        time.sleep(0.1)
    raise RuntimeError("The audio graph did not become ready. Run journalctl --user -u karaoke for details.")


def worker(args):
    state = runtime_dir() / "state.json"
    children, restore, restore_volumes = [], [], []
    silence_module = None
    stopped = False

    def stop(_signum, _frame):
        nonlocal stopped
        stopped = True
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        # Record undo operations before each change. Restore only values still owned by this session.
        def change(command, target, old, new, current):
            if old != new:
                restore.append((command, target, old, new, current))
                pulse(command, target, new)

        if args.source and args.source.startswith("bluez_input."):
            card_name = "bluez_card." + args.source.split(".")[1].replace(":", "_")
            card = next(c for c in items("cards") if c["name"] == card_name)
            key = "bluetooth.autoswitch-to-headset-profile"
            def setting():
                return run("wpctl", "settings", key).split("Value:")[-1].strip()
            old_setting = setting()
            if old_setting not in ("true", "false"):
                raise RuntimeError("Cannot read Bluetooth switching policy. Run wpctl settings for details.")
            restore.append(("wp-setting", key, old_setting, "false", setting))
            run("wpctl", "settings", key, "false")
            profiles = [(name, profile) for name, profile in card["profiles"].items()
                        if profile.get("sources", 0) > 0 and profile.get("available")]
            if not profiles:
                raise RuntimeError("The Bluetooth microphone profile is unavailable. Reconnect the earbuds.")
            profile = max(profiles, key=lambda item: item[1].get("priority", 0))[0]
            def current_profile():
                return next(c["active_profile"] for c in items("cards") if c["name"] == card_name)
            change("set-card-profile", card_name, card["active_profile"], profile, current_profile)
            wait_for(lambda: any(d["name"] == args.source for d in items("sources")), children)
        sink, sink_port = select_device(items("sinks"), "sink", args.sink)
        source, source_port = select_device(items("sources"), "source", args.source)

        for kind, device, port in (("sink", sink, sink_port), ("source", source, source_port)):
            name = device["name"]
            def current(field, kind=kind, name=name):
                return next(d[field] for d in items(kind + "s") if d["name"] == name)
            if port:
                change(f"set-{kind}-port", name, device["active_port"], port["name"],
                       lambda current=current: current("active_port"))
            change(f"set-{kind}-mute", name, str(int(device["mute"])), "0",
                   lambda current=current: str(int(current("mute"))))
        apply_hardware_levels((("sink", sink), ("source", source)), restore_volumes)
        # The new monitor starts silent, then receives its own gain.
        old_default = pulse("get-default-sink")
        if old_default != sink["name"]:
            restore.append(("default", "", old_default, sink["name"], lambda: pulse("get-default-sink")))
            pulse("set-default-sink", sink["name"])
        sink_names = {s["index"]: s["name"] for s in items("sinks")}
        for stream in items("sink-inputs"):
            old_sink = sink_names.get(stream["sink"])
            if old_sink and old_sink != sink["name"]:
                index = stream["index"]
                def current_sink(index=index):
                    live = next(s for s in items("sink-inputs") if s["index"] == index)
                    return next(s["name"] for s in items("sinks") if s["index"] == live["sink"])
                change("move-sink-input", index, old_sink, sink["name"], current_sink)
        reference_target = sink["name"]
        if args.reference == "silent":
            # Keep the tested processing path, without feeding amplified voice
            # back into the echo reference. This does not cancel speaker echo.
            silence_module = pulse("load-module", "module-null-sink", "sink_name=karaoke.silence",
                                   "rate=48000", "channels=2", "channel_map=front-left,front-right",
                                   "sink_properties='node.description=KaraokeSilentReference priority.session=0'")
            reference_target = "karaoke.silence"
        config = json.dumps(echo_config(source["name"], reference_target, args.aec))
        echo_environment = os.environ.copy()
        if args.aec == "gentle":
            library = os.environ.get("KARAOKE_AEC_GENTLE_LIB")
            if not library or not Path(library).is_file():
                raise RuntimeError("Gentle AEC library is unavailable. Use karaoke --aec standard.")
            echo_environment["LD_PRELOAD"] = library
        children.append(subprocess.Popen(["pw-cli", "-m", "load-module",
                                          "libpipewire-module-echo-cancel", config],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         env=echo_environment))
        wait_for(lambda: any(s["name"] == SOURCE for s in items("sources")), children)
        monitor_command = ["pw-cli", "-m", "load-module", "libpipewire-module-filter-chain",
                           json.dumps(eq_config(sink["name"], args.latency, args.eq, args.compressor, source["name"]))]
        children.append(subprocess.Popen(monitor_command,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL))
        wait_for(monitor_input, children)
        set_volume(args.volume)
        graph = json.loads(run("pw-dump"))
        eq_node = next(node["id"] for node in graph
                       if node.get("info", {}).get("props", {}).get("node.name") == "karaoke.eq")
        data = {"sink": sink["name"], "source": source["name"], "latency_ms_requested": args.latency,
                "eq": args.eq, "aec": args.aec, "reference": args.reference, "compressor": args.compressor, "eq_node": eq_node}
        temporary = state.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        saved = {"source": source["name"], "sink": sink["name"],
                 "volume": args.volume, "latency": args.latency, "eq": args.eq, "aec": args.aec,
                 "reference": args.reference, "compressor": args.compressor}
        save_settings(saved)
        temporary.replace(state)
        print("Karaoke is on. Run karaoke off to stop.", flush=True)
        while not stopped:
            time.sleep(1)
            if any(p.poll() is not None for p in children):
                raise RuntimeError("An audio process stopped. Run karaoke status for details.")
            live_sources = {s["name"] for s in items("sources")}
            stream = monitor_input()
            live_sinks = {s["name"] for s in items("sinks")}
            if (not {sink["name"], reference_target}.issubset(live_sinks)
                    or not {source["name"], SOURCE}.issubset(live_sources) or not stream):
                raise RuntimeError("A karaoke device disconnected. Connect the device, then run karaoke on.")
            volume = round(max(v["value"] for v in stream["volume"].values()) * 100 / 65536)
            if volume != saved["volume"]:
                saved["volume"] = volume
                update_settings({"volume": volume})
    except KeyboardInterrupt:
        pass
    finally:
        # Stop monitoring before removing its echo reference or restoring device routes.
        for child in reversed(children):
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        for command, target, old, new, current in reversed(restore):
            try:
                if current() == new:
                    if command == "wp-setting":
                        run("wpctl", "settings", target, old)
                    elif command == "default":
                        pulse("set-default-sink", old)
                    else:
                        pulse(command, target, old)
            except (RuntimeError, StopIteration, subprocess.TimeoutExpired) as error:
                print(f"Could not restore {command}: {error}", file=sys.stderr)
        restore_hardware_levels(restore_volumes)
        if silence_module is not None:
            try:
                pulse("unload-module", silence_module)
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                print(f"Could not remove the silent reference: {error}", file=sys.stderr)
        state.unlink(missing_ok=True)


def percent(value):
    number = int(value)
    if not 0 <= number <= 200:
        raise argparse.ArgumentTypeError("Use a monitor volume from 0 to 200.")
    return number


class CommandParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"karaoke: {message}\nRun karaoke --help for usage.\n")


def control(args, parser):
    if args.command == "eq":
        args.eq = args.level
    if args.live and not (runtime_dir() / "state.json").exists():
        print("Karaoke is off.")
        return
    if args.command in ("on", "eq") and args.eq is not None and all(
            getattr(args, key) is None for key in ("aec", "reference", "compressor", "source", "sink", "latency", "volume")):
        if switch_live_eq(args.eq):
            print(f"EQ: {args.eq} (live).")
            return
    if args.live:
        raise RuntimeError("Restart karaoke once to enable live EQ shortcuts.")
    if args.command == "eq" or (args.command == "on" and any(getattr(args, key) is not None for key in ("eq", "aec", "reference", "compressor", "source", "sink"))):
        if args.command == "eq":
            args.eq = args.level
        stream = monitor_input()
        if stream and args.volume is None:
            args.volume = round(max(v["value"] for v in stream["volume"].values()) * 100 / 65536)
        run("systemctl", "--user", "stop", UNIT, check=False)
        args.command = "on"
    if args.command == "devices":
        for device in available_microphones(items("sources")):
            print(f'{microphone_label(device)}\n  {device["name"]}')
        print("Use karaoke mic to pick, or --source with an exact name or unique description.")
    elif args.command == "off":
        run("systemctl", "--user", "stop", UNIT, check=False)
        if run("systemctl", "--user", "is-active", UNIT, check=False) in ("active", "deactivating"):
            raise RuntimeError("Karaoke did not stop. Run systemctl --user status karaoke.")
        print("Karaoke is off.")
    elif args.command == "status":
        print(run("systemctl", "--user", "status", "--no-pager", UNIT, check=False))
        state = runtime_dir() / "state.json"
        if state.exists():
            print(state.read_text())
        stream = monitor_input()
        if stream:
            print("Monitor volume: " + next(iter(stream["volume"].values()))["value_percent"])
    elif args.command == "volume":
        if args.level is None:
            parser.error("Give a volume: karaoke volume 35")
        set_volume(args.level)
        print(f"Monitor volume: {args.level}%")
    else:
        if run("systemctl", "--user", "is-active", UNIT, check=False) == "active":
            if not args.debug:
                print("Karaoke is already on. Use karaoke volume NUMBER or karaoke off.")
                return
        else:
            saved = load_settings()
            for key, default in (("source", None), ("sink", None), ("volume", 35), ("latency", 10), ("eq", "tuned"), ("aec", "standard"), ("reference", "silent"), ("compressor", "off")):
                if getattr(args, key) is None:
                    setattr(args, key, saved.get(key, default))
            # Fail before starting the service if device selection is impossible.
            selected_sink, _ = select_device(items("sinks"), "sink", args.sink)
            selected_source, _ = select_device(items("sources"), "source", args.source)
            args.sink = selected_sink["name"]
            args.source = selected_source["name"]
            (runtime_dir() / "state.json").unlink(missing_ok=True)
            run("systemctl", "--user", "reset-failed", UNIT, check=False)
            command = [sys.executable, str(Path(__file__).resolve()), "_run",
                       "--volume", str(args.volume), "--latency", str(args.latency), "--eq", args.eq,
                       "--aec", args.aec, "--reference", args.reference, "--compressor", args.compressor]
            for option in ("source", "sink"):
                if getattr(args, option):
                    command += ["--" + option, getattr(args, option)]
            run("systemd-run", "--user", "--collect", "--unit", UNIT,
                "--property=KillMode=mixed", "--property=TimeoutStopSec=20",
                "--setenv=PATH=" + os.environ["PATH"],
                "--setenv=KARAOKE_AEC_GENTLE_LIB=" + os.environ.get("KARAOKE_AEC_GENTLE_LIB", ""),
                "--setenv=KARAOKE_COMPRESSOR_LIB=" + os.environ.get("KARAOKE_COMPRESSOR_LIB", ""),
                "--setenv=XDG_STATE_HOME=" + str(settings_path().parent.parent), *command)
            try:
                wait_for(lambda: (runtime_dir() / "state.json").exists(), [])
            except RuntimeError:
                run("systemctl", "--user", "stop", UNIT, check=False)
                raise
            print(f"Karaoke is on. Monitor: {args.volume}%. EQ: {args.eq}. Reference: {args.reference}. Compressor: {args.compressor}. Stop: karaoke off")


def main():
    parser = CommandParser(prog="karaoke", description="Monitor the microphone through speakers with saved EQ and echo-reference settings.",
                           epilog="Switch EQ: karaoke eq vocal (or karaoke --eq vocal). Presets: flat, vocal, vocal-notch, megaphone, radio, tuned.")
    parser.add_argument("command", nargs="?", default="on", choices=["on", "off", "status", "volume", "eq", "mic", "devices", "_run"],
                        metavar="{on,off,status,volume,eq,mic,devices}")
    parser.add_argument("level", nargs="?", help="Monitor volume (0–200), or EQ preset: flat, vocal, vocal-notch, megaphone, radio, tuned.")
    parser.add_argument("--volume", type=percent, help="Initial monitor volume (default: last used, initially 35%%).")
    parser.add_argument("--latency", type=int, choices=range(10, 101), metavar="10..100",
                        help="Requested loopback latency in milliseconds (default: last used, initially 10).")
    parser.add_argument("--source", nargs="?", const="", help="Microphone name or unique description; omit the value to open the picker.")
    parser.add_argument("--sink", help="Speaker name or unique description.")
    parser.add_argument("--list", action="store_true", help="List available microphone names without opening the picker (with devices).")
    parser.add_argument("--eq", choices=("flat", *EQ_PRESETS), help="Voice EQ (default: last used, initially tuned).")
    parser.add_argument("--aec", choices=("standard", "mobile", "gentle"), help="Echo canceller (default: last used, initially standard).")
    parser.add_argument("--reference", choices=("full", "silent"), help="Echo reference: full speaker mix, or silent (default; no speaker echo cancellation). Saved across restarts.")
    parser.add_argument("--compressor", choices=("off", "peaks"), help="Reduce loud voice peaks without makeup gain (default: last used, initially off).")
    parser.add_argument("--debug", action="store_true", help="Record audio and diagnostics until Enter, then stop karaoke and save the recording.")
    parser.add_argument("--live", action="store_true", help="With eq: switch only an already-running karaoke session (for shortcuts).")
    args = parser.parse_args()
    if args.live and (args.command != "eq" or args.debug):
        parser.error("Use karaoke eq PRESET --live.")
    if args.debug and (args.command not in ("on", "eq", "mic") or not sys.stdin.isatty()):
        parser.error("Use karaoke --debug, karaoke eq PRESET --debug, or karaoke mic --debug in a terminal.")
    if args.list and args.command != "devices":
        parser.error("Use karaoke devices --list.")
    if args.level is not None and args.command not in ("volume", "eq"):
        parser.error("Use karaoke volume NUMBER or karaoke eq PRESET.")
    if args.command == "eq" and args.level not in ("flat", *EQ_PRESETS):
        parser.error("Choose an EQ preset: flat, vocal, vocal-notch, megaphone, radio, or tuned. Example: karaoke eq vocal.")
    if args.command == "volume" and args.level is not None:
        try:
            args.level = percent(args.level)
        except (ValueError, argparse.ArgumentTypeError):
            parser.error("Use a monitor volume from 0 to 200.")
    if args.command == "_run":
        worker(args)
        return
    # Choose before taking the control lock or stopping a running session.
    # Escape leaves playback and saved settings untouched.
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    wants_picker = args.command == "mic" or args.source == "" or (args.command == "devices" and interactive and not args.list)
    if args.command == "on" and args.source is None and interactive:
        saved_source = load_settings().get("source")
        if saved_source is None or saved_source not in {d["name"] for d in available_microphones(items("sources"))}:
            if saved_source:
                print("The saved microphone is disconnected. Choose another microphone.")
            wants_picker = True
    if wants_picker:
        args.source = pick_microphone(items("sources"))
        if args.source is None:
            return
        args.command = "on"
    if args.command == "on" and args.source:
        select_device(items("sources"), "source", args.source)
    if args.command == "on" and args.sink:
        select_device(items("sinks"), "sink", args.sink)
    with (runtime_dir() / "control.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        control(args, parser)
    if args.debug:
        # Release the control lock before waiting for input, so karaoke off and
        # the emergency key can stop the service while recording.
        from karaoke_debug import record_debug
        try:
            record_debug(runtime_dir() / "state.json")
        finally:
            # Also stop if recording setup failed before its own cleanup began.
            run("systemctl", "--user", "stop", UNIT, check=False)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired, FileNotFoundError) as error:
        print(f"karaoke: {error}", file=sys.stderr)
        sys.exit(1)
