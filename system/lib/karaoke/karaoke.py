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

from feedback import filter_config

UNIT = "karaoke.service"
SOURCE = "karaoke.microphone"
MONITOR = "karaoke.monitor"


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


def select_device(devices, kind, explicit=None):
    if explicit:
        eligible = [d for d in devices if not d["name"].endswith(".monitor")
                    and d.get("properties", {}).get("device.class") != "monitor"]
        matches = [d for d in eligible if d["name"] == explicit]
        if not matches:
            matches = [d for d in eligible if explicit.casefold() in
                       (d["name"] + " " + d.get("description", "")).casefold()]
        if len(matches) != 1:
            raise RuntimeError(f"Device selection failed: {explicit!r} matched {len(matches)} devices. Use an exact name from karaoke devices.")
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


def echo_config(source, sink):
    pinned = {"node.dont-reconnect": True, "node.dont-fallback": True}
    return {
        "library.name": "aec/libspa-aec-webrtc", "monitor.mode": True,
        "audio.rate": 48000, "audio.channels": 2, "audio.position": ["FL", "FR"],
        "node.latency": "480/48000",
        "aec.args": {"webrtc.gain_control": False, "webrtc.noise_suppression": False,
                     "webrtc.voice_detection": False, "webrtc.transient_suppression": False,
                     "webrtc.high_pass_filter": True},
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


def monitor_input():
    return next((s for s in items("sink-inputs")
                 if s.get("properties", {}).get("node.name") == MONITOR), None)


def set_volume(value):
    stream = monitor_input()
    if stream is None:
        raise RuntimeError("The karaoke monitor is unavailable. Run karaoke on first.")
    pulse("set-sink-input-volume", stream["index"], f"{value}%")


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
    children, restore = [], []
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
        # Keep hardware gain unchanged. The new monitor starts silent, then receives its own gain.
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
        config = json.dumps(echo_config(source["name"], sink["name"]))
        children.append(subprocess.Popen(["pw-cli", "-m", "load-module",
                                          "libpipewire-module-echo-cancel", config],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL))
        wait_for(lambda: any(s["name"] == SOURCE for s in items("sources")), children)
        monitor_process = subprocess.Popen([
            "pw-cli", "-m", "load-module", "libpipewire-module-filter-chain",
            json.dumps(filter_config(SOURCE, sink["name"], args.latency))],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        children.append(monitor_process)
        stream = wait_for(monitor_input, children)
        def filter_node():
            objects = json.loads(run("pw-dump"))
            return next((n["id"] for n in objects if n["type"].endswith(":Node")
                         and n.get("info", {}).get("props", {}).get("node.name") == "karaoke.filters"), None)
        filter_id = wait_for(filter_node, children)
        guard_state = runtime_dir() / "feedback.json"
        guard_state.unlink(missing_ok=True)
        guard_process = subprocess.Popen([
            sys.executable, str(Path(__file__).with_name("feedback.py")), "--source", SOURCE,
            "--monitor", str(stream["index"]), "--filter", str(filter_id), "--state", str(guard_state),
            "--monitor-pid", str(monitor_process.pid)])
        # Stop the audible monitor first, then its detector, then echo cancellation.
        children.insert(-1, guard_process)
        wait_for(lambda: guard_state.exists(), children)
        set_volume(args.volume)
        data = {"sink": sink["name"], "source": source["name"], "latency_ms_requested": args.latency}
        temporary = state.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        temporary.replace(state)
        print("Karaoke is on. Run karaoke off to stop.", flush=True)
        while not stopped:
            time.sleep(1)
            if any(p.poll() is not None for p in children):
                raise RuntimeError("Monitoring stopped. Run karaoke status to inspect the feedback protection, then karaoke on to start again.")
            live_sources = {s["name"] for s in items("sources")}
            if (not any(s["name"] == sink["name"] for s in items("sinks"))
                    or not {source["name"], SOURCE}.issubset(live_sources) or not monitor_input()):
                raise RuntimeError("A karaoke device disconnected. Connect the device, then run karaoke on.")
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
        feedback_state = runtime_dir() / "feedback.json"
        if feedback_state.exists():
            detail = json.loads(feedback_state.read_text())
            if detail.get("status") == "watching":
                detail["status"] = "off"
                feedback_state.write_text(json.dumps(detail))
        state.unlink(missing_ok=True)


def percent(value):
    number = int(value)
    if not 0 <= number <= 200:
        raise argparse.ArgumentTypeError("Use a monitor volume from 0 to 200.")
    return number


def main():
    parser = argparse.ArgumentParser(prog="karaoke", description="Monitor the laptop microphone through its speakers with WebRTC echo cancellation.")
    parser.add_argument("command", nargs="?", default="on", choices=["on", "off", "status", "volume", "devices", "_run"],
                        metavar="{on,off,status,volume,devices}")
    parser.add_argument("level", nargs="?", type=percent, help="Monitor volume for the volume command (0–200).")
    parser.add_argument("--volume", type=percent, default=35, help="Initial monitor volume (default: 35%%).")
    parser.add_argument("--latency", type=int, choices=range(10, 101), metavar="10..100", default=10,
                        help="Requested loopback latency in milliseconds (default: 10).")
    parser.add_argument("--source", help="Override the microphone node name.")
    parser.add_argument("--sink", help="Override the speaker node name.")
    args = parser.parse_args()
    if args.level is not None and args.command != "volume":
        parser.error("Use karaoke volume NUMBER to change the monitor volume.")
    if args.command == "_run":
        worker(args)
        return
    with (runtime_dir() / "control.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.command == "devices":
            for card in items("cards"):
                print(f'Card: {card["name"]} (active: {card["active_profile"]})')
                for name, profile in card["profiles"].items():
                    print(f'  Profile: {name} (available: {profile["available"]})')
            for kind in ("sinks", "sources"):
                for device in items(kind):
                    print(f'{kind}: {device["name"]}\n  {device["description"]}')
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
            feedback = runtime_dir() / "feedback.json"
            if feedback.exists():
                print(feedback.read_text())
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
                print("Karaoke is already on. Use karaoke volume NUMBER or karaoke off.")
                return
            # Fail before starting the service if device selection is impossible.
            selected_sink, _ = select_device(items("sinks"), "sink", args.sink)
            selected_source, _ = select_device(items("sources"), "source", args.source)
            args.sink = selected_sink["name"]
            args.source = selected_source["name"]
            (runtime_dir() / "state.json").unlink(missing_ok=True)
            run("systemctl", "--user", "reset-failed", UNIT, check=False)
            command = [sys.executable, str(Path(__file__).resolve()), "_run",
                       "--volume", str(args.volume), "--latency", str(args.latency)]
            for option in ("source", "sink"):
                if getattr(args, option):
                    command += ["--" + option, getattr(args, option)]
            run("systemd-run", "--user", "--collect", "--unit", UNIT,
                "--property=KillMode=mixed", "--property=TimeoutStopSec=20",
                "--setenv=PATH=" + os.environ["PATH"], *command)
            try:
                wait_for(lambda: (runtime_dir() / "state.json").exists(), [])
            except RuntimeError:
                run("systemctl", "--user", "stop", UNIT, check=False)
                raise
            print(f"Karaoke is on. Monitor: {args.volume}%. Stop: karaoke off")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired, FileNotFoundError) as error:
        print(f"karaoke: {error}", file=sys.stderr)
        sys.exit(1)
