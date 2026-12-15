"""Verse's AC-only Steam power override. All transitions share power-mode's lock."""
import fcntl
import json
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

WARM = 86
HOT = 88
NEAR_LIMIT = 90
CUTOFF = 92
COOL = 85
RECOVERY_SAMPLES = 30
# Sustained and burst watts, from full performance to the last step before pause.
BUDGETS = ((32, 40), (32, 36), (31, 34), (30, 32))


def notice(title, body, urgency="normal"):
    """Publish only the latest event. The desktop session owns notification delivery."""
    try:
        path = ACTIVE.with_name("gaming-notice.json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps([time.time_ns(), title, body, urgency]))
        tmp.chmod(0o644)
        tmp.replace(path)
    except OSError as error:
        print(f"Cannot publish gaming notification — {error}")


class SafetyPause(OSError):
    """A short explanation safe to display on the desktop."""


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
    if temp >= CUTOFF:
        raise SafetyPause(f"CPU reached {temp:g}°C. Let the laptop cool.")
    if temp <= 0:
        raise SafetyPause("CPU temperature is unavailable.")
    if hot:
        raise SafetyPause("The GPU reported a thermal alarm.")
    if rpm < 1000 and ACTIVE.exists():
        raise SafetyPause(f"Fan speed dropped to {rpm:,} RPM.")
    return temp, rpm, trips


def write(path, value):
    path.write_text(str(value))
    # Intel P-state can briefly report the previous limit after a write.
    for _ in range(20):
        if number(path) == value:
            return
        time.sleep(0.025)
    raise OSError(f"{path} did not accept {value}")


def power_targets(step):
    sustained, burst = BUDGETS[step]
    return [(PL2, burst * 1_000_000), (PL1, sustained * 1_000_000)]


def cpu_limits(gaming):
    policies = list((CPU / "cpufreq").glob("policy[0-9]*"))
    if not policies:
        raise OSError("No CPU policies")
    ceiling = 3200000 if gaming else number(CPU / "cpu0/cpufreq/cpuinfo_max_freq")
    return [(p / "scaling_max_freq", min(ceiling, number(p / "cpuinfo_max_freq")))
            for p in policies]


def restore(reason=None):
    if not ACTIVE.exists():
        return
    # A newly applied nonzero level owns its own caps.
    if not LEVEL.exists() or number(LEVEL) == 0:
        failures = []
        for path, value in [(PL1, 28000000), (PL2, 30000000)] + cpu_limits(False):
            try:
                write(path, value)
            except OSError as error:
                failures.append(str(error))
        if failures:
            raise OSError(", ".join(failures))
    ACTIVE.unlink()
    print("Gaming override removed")
    if reason:
        notice("Gaming mode off", reason)


class Cooling:
    def __init__(self):
        self.step = 0
        self.cool = 0

    def sample(self, temp):
        # Jump straight to the matching ceiling on a spike. Restore one step at a time.
        required = sum(temp >= threshold for threshold in (WARM, HOT, NEAR_LIMIT))
        self.step = max(self.step, required)
        self.cool = self.cool + 1 if self.step and temp <= COOL else 0
        if self.cool >= RECOVERY_SAMPLES:
            self.step -= 1
            self.cool = 0
        return self.step


def announce_budget(previous, step, temp):
    sustained, burst = BUDGETS[step]
    print(f"Gaming at {temp:g} C, {sustained} W sustained, {burst} W burst")
    if step == 3:
        notice(f"CPU at {temp:g}°C · Near cutoff",
               f"Gaming mode at {sustained} W. Check the vents.\nAuto-pause at {CUTOFF}°C.", "critical")
    elif previous is None:
        notice("Gaming mode on", f"CPU at {temp:g}°C · 3.2 GHz cap\n{sustained} W sustained · {burst} W burst")
    elif step == 1 and previous == 0:
        notice(f"CPU at {temp:g}°C · Burst reduced",
               f"Gaming stays at {sustained} W. Burst limited to {burst} W.\nNext reduction at {HOT}°C.")
    elif step > previous:
        notice(f"Gaming power reduced to {sustained} W",
               f"CPU at {temp:g}°C · {burst} W burst\nGaming mode pauses at {CUTOFF}°C.")
    else:
        title = "Full gaming power restored" if step == 0 else "Gaming power increased"
        notice(title, f"CPU cooled to {temp:g}°C · {sustained} W sustained · {burst} W burst")


def status():
    print("Gaming mode")
    if BLOCKED.exists():
        print("  Paused ·", BLOCKED.read_text().strip() or "Cooling check failed.")
        print("  Close all Steam apps before relaunching.")
    elif ACTIVE.exists():
        try:
            sustained = number(PL1) / 1_000_000
            burst = number(PL2) / 1_000_000
            print(f"  Active · 3.2 GHz CPU cap · {sustained:g} W sustained · {burst:g} W burst")
            if burst < BUDGETS[0][1]:
                print(f"  Cooling · Restores one step after 30 seconds at {COOL}°C or below.")
            temp, rpm, _ = health()
            print(f"  CPU {temp:g}°C · Fan {rpm:,} RPM · {CUTOFF - temp:g}°C below cutoff")
        except (OSError, ValueError):
            print("  Check cooling · See journalctl -u gaming-power")
    elif not LEVEL.exists() or number(LEVEL) != 0:
        print("  Off · Select L0 to enable automatic gaming mode.")
    elif not AC.exists() or not number(AC):
        print("  Off · Connect AC power to enable gaming mode.")
    elif not playing():
        print("  Ready · Starts when a Steam app launches.")
    else:
        print("  Waiting for the fan and L0 power limits.")
    print(f"  Sustained/burst · {WARM}°C → 32/36 W · {HOT}°C → 31/34 W · {NEAR_LIMIT}°C → 30/32 W")
    print(f"  Safety pause at {CUTOFF}°C")
    print()


class Monitor:
    def __init__(self):
        self.trips = None
        self.report_at = 0

    def tick(self):
        try:
            if not playing():
                BLOCKED.unlink(missing_ok=True)
                restore("Last Steam app closed. Normal L0 limits restored.")
                return
            if BLOCKED.exists():
                restore()
                return
            if not LEVEL.exists() or number(LEVEL) != 0:
                restore("Power level changed. Gaming mode requires L0.")
                return
            if not number(AC):
                restore("Running on battery. Plug in to resume on L0.")
                return
            temp, rpm, trips = health()
            activating = not ACTIVE.exists()
            if activating:
                # Wait for the normal profile to be applied at boot.
                if rpm < 1000 or (number(PL1), number(PL2)) != (28000000, 30000000):
                    return
                self.trips = trips
                self.cooling = Cooling()
                self.caps = cpu_limits(True)
                ACTIVE.touch()
                for path, value in self.caps:
                    write(path, value)
                self.report_at = 0
            if self.trips is None:
                raise SafetyPause("Monitoring restarted during a game.")
            if trips != self.trips:
                raise SafetyPause("The CPU started thermal throttling.")
            previous = None if activating else self.cooling.step
            if not activating:
                expected = self.caps + power_targets(previous)
                if any(number(path) != value for path, value in expected):
                    raise SafetyPause("The system changed the CPU or power limits.")
            step = self.cooling.sample(temp)
            if step != previous:
                targets = power_targets(step)
                # Lower sustained power first when cooling. Raise burst first on recovery.
                if previous is not None and step > previous:
                    targets.reverse()
                for path, value in targets:
                    write(path, value)
                announce_budget(previous, step, temp)
            if time.monotonic() >= self.report_at:
                print(f"Gaming health {temp} C, {rpm} RPM, thermal count {trips}")
                self.report_at = time.monotonic() + 30
        except (OSError, ValueError) as error:
            print(f"Gaming paused until Steam apps exit — {error}")
            reason = str(error) if isinstance(error, SafetyPause) else "Power or sensor check failed."
            try:
                restore()
            except (OSError, ValueError):
                notice("Check power settings", "Normal limits could not be verified. Close the game.", "critical")
                raise
            finally:
                BLOCKED.write_text(reason + "\n")
            notice("Gaming mode paused", reason + "\nClose all Steam apps before relaunching.", "critical")


def main():
    RUN.mkdir(exist_ok=True)
    if sys.argv[1:] == ["status"]:
        status()
        return
    if sys.argv[1:2] == ["before-level"]:
        # power-mode already holds the lock.
        target = sys.argv[2]
        reason = f"Switching to L{target}." if target.isdigit() else "Power settings are changing."
        restore(reason if target != "0" else None)
        return
    monitor = Monitor()
    with (RUN / "lock").open("a") as lock:
        while True:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if sys.argv[1:] == ["stop"]:
                    restore("Monitoring stopped. Normal L0 limits restored.")
                    return
                monitor.tick()
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
            time.sleep(1 if ACTIVE.exists() else 3)


if __name__ == "__main__":
    main()
