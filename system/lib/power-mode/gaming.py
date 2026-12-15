"""Verse's AC-only Steam power override. All transitions share power-mode's lock."""
import fcntl
import re
import sys
import time
from pathlib import Path

RUN = Path("/run/power-mode")
ACTIVE = RUN / "gaming-active"
BLOCKED = RUN / "gaming-paused"
LEVEL = Path("/var/lib/power-mode/last-level")
AC = Path("/sys/class/power_supply/AC0/online")
CPU = Path("/sys/devices/system/cpu")
RAPL = Path("/sys/class/powercap/intel-rapl:0")
PL1 = RAPL / "constraint_0_power_limit_uw"
PL2 = RAPL / "constraint_1_power_limit_uw"
GROUPS = Path("/sys/fs/cgroup/user.slice")
HWMON = Path("/sys/class/hwmon")


def number(path):
    return int(path.read_text())


def playing():
    for scope in GROUPS.glob("user-*.slice/user@*.service/app.slice/app-steam-app*.scope"):
        if re.fullmatch(r"app-steam-app[1-9][0-9]*-[0-9]+\.scope", scope.name):
            try:
                if "populated 1" in (scope / "cgroup.events").read_text().splitlines():
                    return True
            except FileNotFoundError:
                continue
    return False


def sensor(driver, attr):
    for hw in HWMON.glob("hwmon*"):
        if (hw / "name").read_text().strip() == driver:
            return number(hw / attr)
    raise OSError(f"Missing {driver} sensor")


def health():
    temp = sensor("coretemp", "temp1_input") / 1000
    rpm = sensor("asus", "fan1_input")
    trips = number(CPU / "cpu0/thermal_throttle/package_throttle_count")
    gt = next(Path("/sys/class/drm").glob("card*/gt/gt0"), None)
    if not gt:
        raise OSError("Missing GPU sensors")
    hot = number(gt / "throttle_reason_thermal") or number(gt / "throttle_reason_prochot")
    if not 0 < temp < 92 or hot or (rpm < 1000 and ACTIVE.exists()):
        raise OSError(f"Cooling check failed at {temp} C, {rpm} RPM, GPU alarm {hot}")
    return temp, rpm, trips


def write(path, value):
    path.write_text(str(value))
    # Intel P-state can briefly report the previous limit after a write.
    for _ in range(20):
        if number(path) == value:
            return
        time.sleep(0.025)
    raise OSError(f"{path} did not accept {value}")


def limits(gaming):
    policies = list((CPU / "cpufreq").glob("policy[0-9]*"))
    if not policies:
        raise OSError("No CPU policies")
    ceiling = 3200000 if gaming else number(CPU / "cpu0/cpufreq/cpuinfo_max_freq")
    caps = [(p / "scaling_max_freq", min(ceiling, number(p / "cpuinfo_max_freq")))
            for p in policies]
    if gaming:
        return caps + [(PL2, 40000000), (PL1, 32000000)]
    return [(PL1, 28000000), (PL2, 30000000)] + caps


def restore():
    if not ACTIVE.exists():
        return
    # A newly applied nonzero level owns its own caps.
    if not LEVEL.exists() or number(LEVEL) == 0:
        failures = []
        for path, value in limits(False):
            try:
                write(path, value)
            except OSError as error:
                failures.append(str(error))
        if failures:
            raise OSError(", ".join(failures))
    ACTIVE.unlink()
    print("Gaming override removed")


class Monitor:
    def __init__(self):
        self.trips = None
        self.report_at = 0

    def tick(self):
        try:
            if not playing():
                BLOCKED.unlink(missing_ok=True)
                restore()
                return
            if BLOCKED.exists() or not LEVEL.exists() or number(LEVEL) != 0 or not number(AC):
                restore()
                return
            temp, rpm, trips = health()
            if not ACTIVE.exists():
                # Wait for the normal profile to be applied at boot.
                if rpm < 1000 or (number(PL1), number(PL2)) != (28000000, 30000000):
                    return
                self.trips = trips
                self.targets = limits(True)
                ACTIVE.touch()
                for path, value in self.targets:
                    write(path, value)
                print("Gaming enabled at 3.2 GHz, 32 W sustained, 40 W burst")
                self.report_at = 0
            if trips != self.trips:
                raise OSError("CPU thermal throttling detected")
            if any(number(path) != value for path, value in self.targets):
                raise OSError("CPU or power limits changed unexpectedly")
            if time.monotonic() >= self.report_at:
                print(f"Gaming health {temp} C, {rpm} RPM, thermal count {trips}")
                self.report_at = time.monotonic() + 30
        except (OSError, ValueError) as error:
            print(f"Gaming paused until Steam apps exit — {error}")
            BLOCKED.touch()
            restore()


def main():
    RUN.mkdir(exist_ok=True)
    if sys.argv[1:] == ["before-level"]:
        restore()  # power-mode already holds the lock
        return
    monitor = Monitor()
    with (RUN / "lock").open("a") as lock:
        while True:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if sys.argv[1:] == ["stop"]:
                    restore()
                    return
                monitor.tick()
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
            time.sleep(1 if ACTIVE.exists() else 3)


if __name__ == "__main__":
    main()
