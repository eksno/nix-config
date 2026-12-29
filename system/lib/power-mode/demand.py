"""Read verse's package and engine counters, then select a stable power bias."""
import ctypes
import math
import os
from pathlib import Path
import struct
import time


class Counters:
    def __init__(self):
        self.engines = []
        self.previous = None
        try:
            self.open_engines()
        except (OSError, ValueError):
            self.close()
            raise

    def open_engines(self):
        # perf_event_open on x86-64, perf_event_attr v0. Intel reports busy nanoseconds.
        pmu = Path("/sys/bus/event_source/devices/i915")
        kind = int((pmu / "type").read_text())
        cpu = int((pmu / "cpumask").read_text().strip().split(",")[0].split("-")[0])
        syscall = ctypes.CDLL(None, use_errno=True).syscall
        for engine in ("rcs0-busy", "ccs0-busy"):
            config = int((pmu / "events" / engine).read_text().split("=")[1], 0)
            attr = struct.pack("IIQ48x", kind, 64, config)
            fd = syscall(298, attr, -1, cpu, -1, 8)
            if fd < 0:
                raise OSError(ctypes.get_errno(), "i915 busy counter unavailable")
            self.engines.append(fd)

    def close(self):
        for fd in self.engines:
            os.close(fd)
        self.engines.clear()

    def sample(self, energy, limit):
        with open("/proc/stat") as stream:
            ticks = list(map(int, stream.readline().split()[1:9]))
        work = (sum(ticks) - ticks[3] - ticks[4]) / os.sysconf("SC_CLK_TCK")
        gpu = [struct.unpack("Q", os.read(fd, 8))[0] for fd in self.engines]
        now = time.monotonic()
        old = self.previous
        self.previous = now, work, gpu, energy
        if not old:
            return None
        elapsed = now - old[0]
        if not 0.2 <= elapsed <= 5 or energy < old[3] or limit <= 0:
            return None
        cpu = max(0, work - old[1]) / elapsed
        busy = max(a - b for a, b in zip(gpu, old[2])) / (elapsed * 1e9)
        watts = (energy - old[3]) / (elapsed * 1e6)
        return elapsed, cpu, min(1, max(0, busy)), watts, watts * 1e6 / limit


class Selector:
    """Smooth measurements by elapsed time, then require sustained evidence."""
    def __init__(self):
        self.mean = None
        self.current = self.candidate = "balanced"
        self.streak = self.held = 0

    def update(self, sample):
        seconds, *values = sample
        weight = 1 - math.exp2(-seconds / 4)
        if self.mean is None:
            self.mean = values
        else:
            self.mean = [old + weight * (new - old) for old, new in zip(self.mean, values)]
        cpu, gpu, watts, pressure = self.mean
        if gpu >= .72 and pressure >= .80 and cpu >= .6:
            target = "gpu"
        elif cpu >= 2 and gpu <= .20 and pressure >= .80:
            target = "cpu"
        elif self.current == "gpu" and gpu >= .50 and pressure >= .60:
            target = "gpu"
        elif self.current == "cpu" and cpu >= 1.4 and gpu <= .35 and pressure >= .60:
            target = "cpu"
        else:
            target = "balanced"
        self.held += seconds
        self.streak = self.streak + seconds if self.candidate == target else seconds
        self.candidate = target
        if self.streak >= 4 and self.held >= 12 and self.current != target:
            self.current = target
            self.held = 0
        if target != self.current:
            reason = f"Confirming {target.upper()} demand"
        elif self.current == "gpu":
            reason = "Sustained graphics or compute load"
        elif self.current == "cpu":
            reason = "Sustained CPU load with light graphics"
        elif pressure < .80:
            reason = "Power budget has room"
        else:
            reason = "Mixed demand"
        return self.current, f"{reason} | CPU {cpu:.1f} cores | GPU {gpu:.0%} | {watts:.1f} W ({pressure:.0%})"


class BoostDemand:
    """Use watts relative to ordinary L0, so raising PL1 cannot cancel its own request."""
    def __init__(self):
        self.high = self.low = 0
        self.wanted = False

    def update(self, mean):
        if mean is None:
            self.__init__()
            return False
        cpu, gpu, watts, _ = mean
        self.high = self.high + 1 if watts >= 25.2 and (cpu >= 1.75 or gpu >= .70) else 0
        self.low = self.low + 1 if watts < 22 or (cpu < 1.25 and gpu < .45) else 0
        if self.high >= 8:
            self.wanted = True
        if self.low >= 15:
            self.wanted = False
        return self.wanted
