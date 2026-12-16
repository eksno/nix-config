#!/usr/bin/env python3
"""Display battery flow separately from the CPU and integrated GPU budget."""
from collections import deque
from html import escape
import json
from pathlib import Path
import re
import signal
import time

RUN = Path("/run/power-mode")
RAPL = Path("/sys/class/powercap/intel-rapl:0")
SUPPLY = Path("/sys/class/power_supply")


def read(path, default=""):
    try:
        return path.read_text().strip()
    except OSError:
        return default


def number(path):
    raw = read(path)
    return int(raw) if raw.isdecimal() else 0


def budget(level, capacity, run=RUN, rapl=RAPL):
    title = f"L{level}"
    lines = []
    bias = read(run / "bias-current").split("|", 2)
    if len(bias) != 3:
        return title, lines
    selection, current, why = bias
    label = {"cpu": "CPU", "gpu": "GPU"}.get(current, "Balanced")
    title += " · " + ("Auto " if selection == "auto" else "") + label
    sustained, burst = [number(rapl / f"constraint_{i}_power_limit_uw") / 1e6 for i in (0, 1)]
    if sustained:
        title += f" · {sustained:g}W cap"
        limits = f"CPU + GPU · {sustained:g} W sustained"
        if burst:
            limits += f" · {burst:g} W burst"
        lines.append(limits)
    else:
        lines.append("CPU + GPU budget unavailable")

    parts = why.strip().split(" | ")
    watts = re.fullmatch(r"([0-9]+[.]?[0-9]*) W [(][0-9]+%[)]", parts[-1])
    draw = float(watts[1]) if watts else None
    if draw is not None and sustained:
        parts.pop()
        margin = sustained - draw
        remaining = "spare" if margin >= 0 else "over sustained limit"
        lines.append(f"{draw:.1f} W ÷ {sustained:g} W = {draw/sustained:.0%} used · {abs(margin):.1f} W {remaining}")
    mode = read(run / "boost-mode", "auto")
    if (run / "boost-paused").exists():
        lines.append("Boost on hold · " + (read(run / "boost-paused") or "Cooling check failed"))
        if mode == "auto":
            if draw is not None and draw >= 22:
                lines.append(f"Waiting for lighter load · {draw:.1f} W now, needs below 22 W")
            lines.extend(["Auto Boost can restart after 60 seconds below 22 W at 82°C or cooler",
                          "with no new throttling or active cooling limits."])
        else:
            lines.append("After cooling, run power-mode boost off, then on.")
    elif (run / "boost-active").exists():
        lines.append("Boost active · " + ("Automatic" if mode == "auto" else "Manual"))
        if sustained and level == "0":
            lines.append(f"28 W base + {sustained-28:g} W Boost = {sustained:g} W")
        if 0 < burst < 40:
            lines.append("Cooling reduced the budget. Recovery starts after 30 seconds at 85°C or cooler.")
    elif mode == "off":
        lines.append("Boost off · Disabled manually")
    elif level != "0":
        lines.append("Boost requires L0")
    elif capacity <= 25 and read(SUPPLY / "AC0/online") == "0":
        lines.append("Boost requires more than 25% battery or a charger")
    elif mode == "auto":
        lines.append("Auto Boost needs 8 samples at 25.2 W or more with high CPU or GPU load")
        lines.append("Starts at 82°C or cooler with a running fan and no cooling limits")
    else:
        lines.append("Manual Boost requested · Waiting for readiness checks")
    lines.extend(["", f"{label} bias · {parts[0]}"])
    if len(parts) > 1:
        lines.append(" · ".join(parts[1:]))
    return title, lines


def main():
    battery = next((b for b in SUPPLY.glob("BAT*") if (b / "energy_now").exists()), None)
    if not battery:
        print(json.dumps({"text": "no battery", "tooltip": "No battery found"}), flush=True)
        return
    samples = deque(maxlen=1200)
    last = None
    while True:
        level = read(Path("/tmp/power-mode/current-level"), "0")
        state = read(battery / "status", "Unknown")
        capacity = number(battery / "capacity")
        if last != (level, state):
            samples.clear()
            last = level, state
        samples.append(number(battery / "power_now"))
        avg = sum(samples) / len(samples)
        charging = state == "Charging"
        energy = number(battery / "energy_now")
        remaining = number(battery / "energy_full") - energy if charging else energy
        estimate = ""
        if avg and remaining > 0 and state in ("Charging", "Discharging"):
            h, m = divmod(int(60 * remaining / avg), 60)
            estimate = f" {h}:{m:02d}"
        icon = "" if charging else ""[min(4, (capacity + 10) // 20)]
        style = "charging" if charging else "critical" if capacity <= 15 else "warning" if capacity <= 30 else "discharging"
        title, lines = budget(level, capacity)
        watts = f"{avg/1e6:.1f}W"
        lines.extend(["", f"Battery · {capacity}% · {state} · {watts} average ({len(samples)/2:g}s)"])
        if estimate:
            lines.append(f"{remaining/1e6:.1f} Wh ÷ {watts} ≈{estimate} " + ("to full" if charging else "remaining"))
        print(json.dumps({"text": f"{icon} {capacity}% {watts}{estimate} {title}",
                          "tooltip": escape("\n".join(lines).strip()), "class": style,
                          "percentage": capacity}), flush=True)
        time.sleep(.5)


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    main()
