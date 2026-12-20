"""Verse's adaptive Boost profile. All transitions share power-mode's lock."""
import fcntl
import json
import sys
import time
from pathlib import Path

# -I excludes even the immutable Nix package containing our sibling module.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import demand
import policy

RUN = Path("/run/power-mode")
MODE = RUN / "boost-mode"
ACTIVE = RUN / "boost-active"
BLOCKED = RUN / "boost-paused"
LEVEL = Path("/var/lib/power-mode/last-level")
BIAS = LEVEL.with_name("bias")
DISPLAY = RUN / "bias-current"
BASE = RUN / "bias-base.json"
DRM = Path("/sys/class/drm")
CPU = Path("/sys/devices/system/cpu")
RAPL = Path("/sys/class/powercap/intel-rapl:0")
PL1 = RAPL / "constraint_0_power_limit_uw"
PL2 = RAPL / "constraint_1_power_limit_uw"
GUARD = RUN / "thermal-limits"
HWMON = Path("/sys/class/hwmon")

WARM = 86
HOT = 88
NEAR_LIMIT = 90
CUTOFF = 92
COOL = 85
RECOVERY_SAMPLES = 30
# Sustained and burst watts, from full performance to the last step before pause.
BUDGETS = ((32, 40), (32, 36), (31, 34), (30, 32), (29, 30))


def notice(title, body, urgency="normal"):
    """Publish only the latest event. The desktop session owns notification delivery."""
    try:
        path = ACTIVE.with_name("boost-notice.json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps([time.time_ns(), title, body, urgency]))
        tmp.chmod(0o644)
        tmp.replace(path)
    except OSError as error:
        print(f"Cannot publish boost notification — {error}")


class SafetyPause(OSError):
    """A short explanation safe to display on the desktop."""


def number(path):
    return int(path.read_text())


def mode():
    return MODE.read_text().strip() if MODE.exists() else "auto"


def select(action):
    # The wrapper serializes CLI requests and monitor ticks with the same lock.
    if action == "toggle":
        action = "off" if mode() == "on" or ACTIVE.exists() else "on"
    if action not in ("on", "off", "auto"):
        raise ValueError("Expected on, off, auto or toggle")
    if action == "auto":
        MODE.unlink(missing_ok=True)
    else:
        MODE.write_text(action + "\n")
    if action != "on":
        restore("Automatic detection resumed." if action == "auto" else "Turned off manually.")
        if action == "off":
            BLOCKED.unlink(missing_ok=True)


def reset_hint():
    if mode() == "auto":
        return "Auto checks every second. Resume at 29 W with demand, clear guards and CPU at or below 82°C."
    return "After cooling, run power-mode boost off, then on."


def sensor(driver, attr):
    for hw in HWMON.glob("hwmon*"):
        if (hw / "name").read_text().strip() == driver:
            return number(hw / attr)
    raise OSError(f"Missing {driver} sensor")


def check_disk():
    for dev in HWMON.glob("hwmon*"):
        if (dev / "name").read_text().strip() == "nvme":
            temp = number(dev / "temp1_input")
            if number(dev / "temp1_alarm") or temp >= number(dev / "temp1_max"):
                raise SafetyPause(f"SSD temperature alarm at {temp/1000:.0f}°C.")
            return
    raise SafetyPause("SSD temperature unavailable.")


def health():
    temp = sensor("coretemp", "temp1_input") / 1000
    rpm = sensor("asus", "fan1_input")
    trips = number(CPU / "cpu0/thermal_throttle/package_throttle_count")
    gt = next(DRM.glob("card*/gt/gt0"), None)
    if not gt:
        raise OSError("Missing GPU sensors")
    hot = number(gt / "throttle_reason_thermal")
    platform_hot = number(gt / "throttle_reason_prochot")
    if temp >= CUTOFF:
        raise SafetyPause(f"CPU reached {temp:g}°C. Let the laptop cool.")
    if temp <= 0:
        raise SafetyPause("CPU temperature is unavailable.")
    if hot:
        raise SafetyPause("The GPU reported a thermal alarm.")
    if rpm < 1000 and ACTIVE.exists():
        raise SafetyPause(f"Fan speed dropped to {rpm:,} RPM.")
    if platform_hot:
        raise SafetyPause("The platform reported a thermal alarm.")
    check_disk()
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


def bias_choice():
    return BIAS.read_text().strip() if BIAS.exists() else "auto"


def display():
    if DISPLAY.exists():
        return DISPLAY.read_text().strip().split("|", 2)
    return ["auto", "balanced", "Waiting for workload samples"]


def publish(choice, actual, reason):
    line = f"{choice}|{actual}|{reason}\n"
    if not DISPLAY.exists() or DISPLAY.read_text() != line:
        tmp = DISPLAY.with_suffix(".tmp")
        tmp.write_text(line)
        tmp.chmod(0o644)
        tmp.replace(DISPLAY)


def configure_bias(action):
    choice = bias_choice() if action == "apply" else action
    actual = "balanced" if choice == "auto" else choice
    apply_bias(actual)
    if action == "auto":
        BIAS.unlink(missing_ok=True)
    elif action != "apply":
        BIAS.write_text(choice + "\n")
    publish(choice, actual, "Sampling workload" if choice == "auto" else "Selected manually")


class AutoBias:
    def __init__(self):
        self.counters = None
        self.selector = demand.Selector()
        self.level = None
        self.retry = 0

    def reset(self):
        if self.counters:
            self.counters.close()
        self.counters = None
        self.selector = demand.Selector()

    def tick(self):
        choice = bias_choice()
        level = number(LEVEL) if LEVEL.exists() else None
        if (choice != "auto" and mode() != "auto") or level is None:
            if self.counters:
                self.reset()
            actual = choice if level is not None else "balanced"
            apply_bias(actual)
            publish(choice, actual, "Selected manually" if level is not None else "Waiting for power level")
            return
        if level != self.level:
            self.reset()
            self.level = level
        if time.monotonic() < self.retry:
            apply_bias("balanced" if choice == "auto" else choice)
            return
        try:
            if not self.counters:
                self.counters = demand.Counters()
            sample = self.counters.sample(number(RAPL / "energy_uj"), number(PL1))
            if sample is None:
                self.selector = demand.Selector()
                pick, why = "balanced", "Sampling workload"
            else:
                pick, why = self.selector.update(sample)
        except (OSError, ValueError) as error:
            print(f"Auto bias counters unavailable — {error}")
            self.reset()
            self.retry = time.monotonic() + 30
            pick, why = "balanced", "Workload counters unavailable"
        if choice != "auto":
            pick = choice
            why = "Selected manually | " + why
        apply_bias(pick)
        publish(choice, pick, why)
        return self.selector.mean


def bias_ceiling(bias, maximum, minimum):
    # Reduce the other processor's usable frequency range, never its floor.
    if maximum <= minimum:
        return maximum
    if bias == "gpu":
        # 4.5 GHz -> 3.2 GHz at L0 on verse.
        target = minimum + (maximum - minimum) * 65 // 100
        return max(minimum, target // 100000 * 100000)
    if bias == "cpu":
        return max(minimum, (minimum + (maximum - minimum) // 2) // 50 * 50)
    return maximum


def thermal_limits():
    if not GUARD.exists():
        return 0, 0
    cpu, gpu = GUARD.read_text().split()
    return int(cpu), int(gpu)


class ThermalGuard:
    """Apply independent, downward-only clock limits while preserving the chosen bias."""
    def __init__(self):
        self.cpu, self.gpu = thermal_limits()
        self.cpu_cool = self.gpu_cool = 0
        self.trips = None

    def sample(self, core, gpu_alarm, trips):
        throttled = self.trips is not None and trips > self.trips
        self.trips = trips
        self.cpu_cool = self.cpu_cool + 1 if core <= 82 and not throttled else 0
        self.gpu_cool = 0 if gpu_alarm else self.gpu_cool + 1
        if core >= 90 or throttled:
            self.cpu = 2800000
        elif core >= 88 and not self.cpu:
            self.cpu = 3200000
        elif self.cpu_cool >= 30:
            self.cpu = 0
        if gpu_alarm:
            self.gpu = 1200
        elif self.gpu_cool >= 30:
            self.gpu = 0
        if (self.cpu, self.gpu) != thermal_limits():
            if self.cpu or self.gpu:
                tmp = GUARD.with_suffix(".tmp")
                tmp.write_text(f"{self.cpu} {self.gpu}\n")
                tmp.replace(GUARD)
            else:
                GUARD.unlink(missing_ok=True)
            print(f"Cooling limits · CPU {self.cpu} kHz · GPU {self.gpu} MHz · hottest core {core:g}°C")

    def tick(self):
        chip = next((hw for hw in HWMON.glob("hwmon*")
                     if (hw / "name").read_text().strip() == "coretemp"), None)
        gt = next(DRM.glob("card*/gt/gt0"), None)
        if not chip or not gt:
            raise OSError("Missing thermal sensors")
        core = max(number(p) for p in chip.glob("temp*_input") if p.name != "temp1_input") / 1000
        self.sample(core, number(gt / "throttle_reason_thermal"),
                    number(CPU / "cpu0/thermal_throttle/package_throttle_count"))


def apply_bias(choice, *, clear=False):
    """Snapshot only the clocks being lowered. Drop the snapshot before a level change."""
    cpu_cap, gpu_cap = (0, 0) if clear else thermal_limits()
    key = [choice, cpu_cap, gpu_cap]
    if BASE.exists():
        saved = json.loads(BASE.read_text())
        if saved["choice"] == key:
            return
        for name, value in saved["limits"].items():
            if name == "gpu":
                path = next(DRM.glob("card*/gt/gt0/rps_max_freq_mhz"), None)
                if path is None:
                    raise OSError("Cannot restore the integrated GPU clock limit")
            else:
                path = CPU / "cpufreq" / name / "scaling_max_freq"
            write(path, value)
        BASE.unlink()
    if choice == "balanced" and not (cpu_cap or gpu_cap):
        return
    changes = {}
    if choice == "gpu" or cpu_cap:
        policies = sorted((CPU / "cpufreq").glob("policy[0-9]*"))
        if not policies:
            raise OSError("No CPU policies")
        maximum = number(CPU / "cpu0/cpufreq/scaling_max_freq")
        limit = bias_ceiling("gpu", maximum, 800000) if choice == "gpu" else maximum
        limit = min(limit, cpu_cap or limit)
        for policy in policies:
            path = policy / "scaling_max_freq"
            old = number(path)
            if old > limit:
                changes[policy.name] = (path, old, limit)
    if choice == "cpu" or gpu_cap:
        gt = next(DRM.glob("card*/gt/gt0"), None)
        if gt is None:
            raise OSError("No integrated GPU controls")
        path = gt / "rps_max_freq_mhz"
        old = number(path)
        floor = number(gt / "rps_min_freq_mhz")
        limit = bias_ceiling("cpu", old, floor) if choice == "cpu" else old
        limit = min(limit, max(floor, gpu_cap)) if gpu_cap else limit
        changes["gpu"] = (path, old, limit)
    snapshot = {"choice": key, "limits": {k: v[1] for k, v in changes.items()}}
    tmp = BASE.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot))
    tmp.replace(BASE)
    try:
        for path, old, limit in changes.values():
            if old != limit:
                write(path, limit)
    except OSError:
        apply_bias("balanced", clear=True)
        raise
    print(f"Power bias set to {choice.upper()}")


def bias_status():
    choice, actual, why = display()
    suffix = " · automatic" if choice == "auto" else ""
    print(f"Power bias · {actual.upper()}{suffix}")
    print(" ", why)


def restore(reason=None):
    if not ACTIVE.exists():
        return
    # A newly applied nonzero level owns its own caps.
    if not LEVEL.exists() or number(LEVEL) == 0:
        failures = []
        for path, value in [(PL1, 28000000), (PL2, 30000000)]:
            try:
                write(path, value)
            except OSError as error:
                failures.append(str(error))
        if failures:
            raise OSError(", ".join(failures))
    ACTIVE.unlink()
    print("Boost override removed")
    if reason:
        notice("Boost off", reason)


class Cooling:
    def __init__(self):
        self.step = 0
        self.cool = 0

    def sample(self, temp, allow_rise=True):
        # Jump straight to the matching ceiling on a spike. Restore one step at a time.
        required = sum(temp >= threshold for threshold in (WARM, HOT, NEAR_LIMIT))
        self.step = max(self.step, required)
        self.cool = self.cool + 1 if allow_rise and self.step and temp <= COOL else 0
        if self.cool >= RECOVERY_SAMPLES:
            self.step -= 1
            self.cool = 0
        return self.step


def announce_budget(previous, step, temp):
    sustained, burst = BUDGETS[step]
    print(f"Boost at {temp:g} C, {sustained} W sustained, {burst} W burst")
    if step == 3 and temp >= NEAR_LIMIT:
        notice(f"CPU at {temp:g}°C · Near cutoff",
               f"Boost at {sustained} W. Check the vents.\nAuto-pause at {CUTOFF}°C.", "critical")
    elif previous is None:
        notice("Boost on", f"CPU at {temp:g}°C · {display()[1].upper()} bias\n{sustained} W sustained · {burst} W burst")
    elif step == 1 and previous == 0:
        notice(f"CPU at {temp:g}°C · Burst reduced",
               f"Boost stays at {sustained} W. Burst limited to {burst} W.\nNext reduction at {HOT}°C.")
    elif step > previous:
        notice(f"Boost power reduced to {sustained} W",
               f"CPU at {temp:g}°C · {burst} W burst\nBoost pauses at {CUTOFF}°C.")
    else:
        title = "Full boost power restored" if step == 0 else "Boost power increased"
        notice(title, f"CPU cooled to {temp:g}°C · {sustained} W sustained · {burst} W burst")


def status():
    bias_status()
    choice = mode()
    cpu_cap, gpu_cap = thermal_limits()
    if cpu_cap:
        print(f"  CPU cooling limit · {cpu_cap / 1e6:g} GHz")
    if gpu_cap:
        print(f"  GPU cooling limit · {gpu_cap} MHz")
    print(f"Boost · {choice.upper()}")
    if BLOCKED.exists():
        print("  Paused ·", BLOCKED.read_text().strip() or "Cooling check failed.")
        print(" ", reset_hint())
    elif ACTIVE.exists():
        try:
            sustained = number(PL1) / 1_000_000
            burst = number(PL2) / 1_000_000
            print(f"  Active · {sustained:g} W sustained · {burst:g} W burst")
            if burst < BUDGETS[0][1]:
                print(f"  Cooling · Restores one step after 30 seconds at {COOL}°C or below.")
            temp, rpm, _ = health()
            print(f"  CPU {temp:g}°C · Fan {rpm:,} RPM · {CUTOFF - temp:g}°C below cutoff")
        except (OSError, ValueError):
            print("  Check cooling · See journalctl -u power-boost")
    elif choice == "off":
        print("  Disabled · Run power-mode boost auto to restore demand detection.")
    elif not policy.boost_power_available():
        print("  Waiting · Connect power or check battery level (requires above 25%).")
    elif not LEVEL.exists() or number(LEVEL) != 0:
        print("  Waiting for L0 · Use power-mode boost on for temporary L0.")
    elif choice == "auto":
        print("  Ready · Starts after 8 high-demand samples at 82°C or cooler.")
    else:
        print("  Waiting for the fan and L0 power limits.")
    print(f"  Sustained/burst · {WARM}°C → 32/36 W · {HOT}°C → 31/34 W · {NEAR_LIMIT}°C → 30/32 W")
    print(f"  Safety pause at {CUTOFF}°C")
    print()


class Monitor:
    def __init__(self):
        self.trips = None
        self.report_at = 0
        self.demand = demand.BoostDemand()
        self.ramping = False

    def tick(self, mean=None):
        try:
            choice = mode()
            if choice != "auto":
                self.demand.update(None)
            if choice == "off":
                restore("Turned off manually.")
                return
            blocked = BLOCKED.exists()
            if blocked:
                restore()
                if choice != "auto":
                    return
                self.ramping = True
            if not LEVEL.exists() or number(LEVEL) != 0:
                self.demand.update(None)
                restore("Power level changed. Boost requires L0.")
                return
            if not policy.boost_power_available():
                self.demand.update(None)
                restore("Low or unavailable battery reading. Connect power or charge above 25%.")
                return
            wanted = choice != "auto" or self.demand.update(mean)
            if not wanted and not blocked:
                restore("Demand eased." if mean is not None else "Waiting for workload counters.")
                return
            temp, rpm, trips = health()
            if blocked:
                new_trip = self.trips is not None and trips != self.trips
                self.trips = trips
                if new_trip or mean is None or temp > 82 or rpm < 1000 or any(thermal_limits()):
                    return
                BLOCKED.unlink()
                if not wanted:
                    return
            activating = not ACTIVE.exists()
            if activating:
                if choice == "auto" and (temp > 82 or any(thermal_limits())):
                    self.demand.update(None)
                    return
                # Wait for the normal profile to be applied at boot.
                if rpm < 1000 or (number(PL1), number(PL2)) != (28000000, 30000000):
                    return
                self.trips = trips
                self.cooling = Cooling()
                if choice == "auto" and self.ramping:
                    self.cooling.step = len(BUDGETS) - 1
                ACTIVE.touch()
                self.report_at = 0
            if self.trips is None:
                raise SafetyPause("Monitoring restarted while Boost was active.")
            if trips != self.trips:
                self.trips = trips
                raise SafetyPause("The CPU started thermal throttling.")
            previous = None if activating else self.cooling.step
            if not activating:
                expected = power_targets(previous)
                if any(number(path) != value for path, value in expected):
                    raise SafetyPause("The system changed the power limits.")
            step = self.cooling.sample(temp, allow_rise=not activating and not any(thermal_limits()))
            if step == 0:
                self.ramping = False
            if step != previous:
                targets = power_targets(step)
                # Lower sustained power first when cooling. Raise burst first on recovery.
                if previous is not None and step > previous:
                    targets.reverse()
                for path, value in targets:
                    write(path, value)
                announce_budget(previous, step, temp)
            if time.monotonic() >= self.report_at:
                print(f"Boost health {temp} C, {rpm} RPM, thermal count {trips}")
                self.report_at = time.monotonic() + 30
        except (OSError, ValueError) as error:
            if BLOCKED.exists() and not ACTIVE.exists():
                return
            print(f"Boost paused — {error}")
            if not isinstance(error, SafetyPause):
                self.demand.update(None)
            reason = str(error) if isinstance(error, SafetyPause) else "Power or sensor check failed."
            try:
                restore()
            except (OSError, ValueError):
                notice("Check power settings", "Normal limits could not be verified. Stop the workload.", "critical")
                raise
            finally:
                BLOCKED.write_text(reason + "\n")
            notice("Boost paused", reason + "\n" + reset_hint(), "critical")


def main():
    RUN.mkdir(exist_ok=True)
    if sys.argv[1:2] == ["bias"]:
        action = sys.argv[2]
        if action != "status":
            configure_bias(action)
        if action != "apply":
            bias_status()
        return
    if sys.argv[1:] == ["status"]:
        status()
        return
    if sys.argv[1:] == ["wait"]:
        for _ in range(35):
            if (ACTIVE.exists() or BLOCKED.exists() or mode() != "on"
                    or not policy.boost_power_available() or number(LEVEL) != 0):
                break
            time.sleep(0.1)
        return
    if sys.argv[1:2] == ["select"]:
        select(sys.argv[2])
        return
    if sys.argv[1:2] == ["before-level"]:
        # power-mode already holds the lock.
        apply_bias("balanced", clear=True)
        target = sys.argv[2]
        if sys.argv[3:] == ["0"] and (target.isdigit() or target == "stretch") and mode() == "on":
            # An explicit level selection supersedes a temporary Boost request.
            MODE.unlink()
        reason = f"Switching to L{target}." if target.isdigit() else "Power settings are changing."
        restore(reason if target != "0" else None)
        return
    monitor = Monitor()
    automatic = AutoBias()
    guard = ThermalGuard()
    with (RUN / "lock").open("a") as lock:
        while True:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if sys.argv[1:] == ["stop"]:
                    restore("Monitoring stopped. Normal L0 limits restored.")
                    apply_bias("balanced", clear=True)
                    GUARD.unlink(missing_ok=True)
                    DISPLAY.unlink(missing_ok=True)
                    return
                mean = None
                try:
                    guard.tick()
                    mean = automatic.tick()
                except (OSError, ValueError) as error:
                    # A bias failure must leave package monitoring operational.
                    print(f"Bias unavailable — {error}")
                    automatic.reset()
                    monitor.demand.update(None)
                    if ACTIVE.exists():
                        restore("Thermal controls unavailable.")
                    if mode() != "off" and not BLOCKED.exists():
                        BLOCKED.write_text("Thermal controls unavailable.\n")
                        notice("Boost paused", "Thermal controls unavailable.", "critical")
                    apply_bias("balanced")
                    publish(bias_choice(), "balanced", "Could not verify clocks or sensors")
                else:
                    monitor.tick(mean)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
            time.sleep(1)


if __name__ == "__main__":
    main()
