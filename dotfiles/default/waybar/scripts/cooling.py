#!/usr/bin/env python3
"""Waybar thermal summary for verse. Read-only and independent of Boost."""
import json
import signal
from pathlib import Path
import time

HWMON = Path("/sys/class/hwmon")
GT = Path("/sys/class/drm")
THROTTLE = Path("/sys/devices/system/cpu/cpu0/thermal_throttle/package_throttle_count")


def read(path):
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return None


def sensors():
    hw = {}
    for directory in HWMON.glob("hwmon*"):
        try:
            hw[(directory / "name").read_text().strip()] = directory
        except OSError:
            continue

    def value(device, name):
        return read(hw[device] / name) if device in hw else None

    gt = next(GT.glob("card*/gt/gt0"), None)
    flags = [read(gt / f"throttle_reason_{name}") for name in ("thermal", "prochot")] if gt else []
    return dict(cpu=value("coretemp", "temp1_input"), fan=value("asus", "fan1_input"),
                disk=value("nvme", "temp1_input"), disk_max=value("nvme", "temp1_max"),
                disk_alarm=value("nvme", "temp1_alarm"), trips=read(THROTTLE),
                gpu=any(flags) if flags and None not in flags else None)


class Cooling:
    def __init__(self):
        self.last = None
        self.throttled_at = None

    def summary(self, now, cpu, fan, disk, disk_max, disk_alarm, trips, gpu):
        alarms, warnings = [], []
        if cpu is None or cpu <= 0:
            label = "CPU ?"
            warnings.append(("CPU ?", "CPU temperature unavailable"))
        else:
            label = f"{cpu / 1000:.0f}°C"
            if cpu >= 90000:
                alarms.append((f"CPU {label}", "CPU hot · Boost pauses at 92°C"))
            elif cpu >= 86000:
                warnings.append((f"CPU {label}", "CPU warm · Check airflow"))
        if fan is None:
            warnings.append(("Fan ?", "Fan reading unavailable"))
        elif fan < 1000 and cpu is not None and cpu >= 80000:
            alarms.append(("Fan low", "Fan below 1,000 RPM while the CPU is hot"))
        if gpu:
            alarms.append(("GPU hot", "Integrated GPU thermal alarm"))
        elif gpu is None:
            warnings.append(("GPU ?", "GPU thermal status unavailable"))
        if disk_alarm or (disk is not None and disk_max and disk >= disk_max):
            alarms.append(("SSD hot", "SSD temperature alarm or limit reached"))
        elif disk is None:
            warnings.append(("SSD ?", "SSD temperature unavailable"))
        if trips is None:
            warnings.append(("CPU ?", "CPU throttling counter unavailable"))
        elif self.last is not None and trips > self.last:
            self.throttled_at = now
        self.last = trips
        if self.throttled_at is not None and now - self.throttled_at < 30:
            age = int(now - self.throttled_at)
            warnings.append(("CPU throttled", f"CPU thermal throttling detected {age}s ago"))
        issues = alarms + warnings
        details = [message for _, message in issues] or ["Cooling normal"]
        details += [f"CPU package · {label}" if cpu else "CPU package · unavailable",
                    f"Fan · {fan:,} RPM" if fan is not None else "Fan · unavailable",
                    f"SSD · {disk / 1000:.0f}°C" if disk is not None else "SSD · unavailable"]
        if gpu is False:
            details.append("Integrated GPU · No thermal alarm")
        return {"text": "⚠ " + issues[0][0] if issues else "✓ " + label,
                "class": "critical" if alarms else "warning" if warnings else "normal",
                "tooltip": "\n".join(details)}


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    meter = Cooling()
    while True:
        print(json.dumps(meter.summary(time.monotonic(), **sensors()), ensure_ascii=False), flush=True)
        time.sleep(1)
