# Power mode

Set a manual level with `power-mode 5`. Levels range from L0 to L9.
L0 gives full performance. L9 gives maximum power saving.

The default thresholds are `25:notif,10:notif`. They give notifications without automatic level changes.
Without a level ladder, your manual level survives reboot.

## CLI help

Run `power-mode` for a short command overview.
Run `power-mode --help` for general help.
Use `power-mode configure --help` or `power-mode help configure` for the complete ladder guide.
Every public command accepts `-h` and `--help`.
Help runs without sudo, battery hardware, or changes to settings.

`power-mode status` shows the applied level, target level, and the target's source.
A pending target is separate from the applied level.
`power-mode config` prints only the threshold list for use in scripts.

## Configure battery thresholds

Run `power-mode configure` to enter a threshold list at the text prompt.
The prompt explains the syntax and retries after invalid input.
Press Enter to keep the current configuration. Press Ctrl-C to cancel.
After saving, the command explains each threshold and the expected level change.
You can also supply the list directly:

```sh
power-mode configure '75:notif,50:L5,25:L9,10:notif'
```

Use `power-mode config` to show the current list.
To restore the default, run:

```sh
power-mode configure '25:notif,10:notif'
```

Percentages must range from 1 to 100 and appear in descending order.
Each percentage can appear only once. Do not include spaces or a trailing comma.
Each action must be `notif` or a level from `L0` to `L9`.
Invalid input leaves the existing configuration unchanged.

- `notif` gives a notification without changing the power level.
- `L5` selects level 5 and gives a notification. Other levels work the same way.
- A list with any level action is an automatic level ladder.

The ladder uses the last level action reached as the battery discharges.
Above the first level threshold, the saved manual level applies.
A `notif` threshold leaves that level unchanged.
Small percentage increases during discharge do not reverse the ladder.

A manual selection overrides the entire ladder until reboot, including across charger changes.
Notifications continue during this override. After reboot, the ladder resumes at the current battery percentage.
The override does not replace the saved manual level from before the ladder was enabled.
Without an override, connecting power restores that saved manual level.

Configuration applies immediately and clears the current manual override.
Notifications occur once per threshold during each discharge cycle.
After suspend or reboot, passed thresholds produce one combined notification at the lowest reached threshold.

## Verification

Run the policy tests from this directory:

```sh
python3 -m unittest -v test_policy.py
```

## Power bias on verse

Use `power-mode bias` to see the current choice and the reason. An explicit
preference survives level changes and reboots. It applies at L0 through L9.

| Command | Effect |
| --- | --- |
| `power-mode bias cpu` | Leave CPU limits alone and halve available GPU frequency headroom. |
| `power-mode bias gpu` | Leave GPU limits alone and keep roughly 65% of CPU frequency headroom. |
| `power-mode bias balanced` | Use the selected level's original limits. |
| `power-mode bias auto` | Choose dynamically from measured demand. This is the default. |

At L0, GPU bias caps the CPU at 3.2 GHz and CPU bias caps the integrated GPU
at 1,500 MHz. Slower cores retain their lower maximum. Actual power allocation
depends on the workload. Bias never changes the package budget.

Auto samples CPU busy time, Intel render and compute engine utilization and
package energy every second. Its exponential moving average has a four-second
half-life. With at least 80% of the sustained package budget in use, it prefers
the GPU at 72% GPU utilization and 0.6 busy CPU cores or more. It prefers the
CPU at two busy cores or more with GPU utilization at or below 20%. Lower
release thresholds keep a useful preference when load eases. A change requires
four seconds of consistent demand and a 12-second hold since the previous
switch. Missing counters fall back to balanced. App names do not select bias.

Waybar shows the power level, bias, and whether Boost is active. Hover over
the battery for the reason, average CPU and GPU load and package power. The
separate cooling indicator shows CPU package temperature and flags hot
components, fan problems, missing sensors and recent CPU throttling. Hover for
details. Cooling status remains available when Boost is off.

## Boost on verse

Boost controls the shared sustained and burst power limits independently of
bias. It requires L0 and a running fan. The 32 W sustained
limit exceeds the Zenbook's advertised 28 W rating. Firmware protections stay on.

| Command | Effect |
| --- | --- |
| `power-mode boost` | Show the current request, limits and cooling status. |
| `power-mode boost on` | Temporarily request L0 and Boost for any workload. |
| `power-mode boost off` | Restore the normal policy and disable automatic Boost. |
| `power-mode boost toggle` | Turn off an active or manually requested Boost, or turn it on. |
| `power-mode boost auto` | Follow sustained demand on L0. |

Both modes work on battery above 25% charge. At 25% or below, the normal
policy resumes. Reconnecting power allows Boost again. Selecting a level ends a manual Boost request.
A reboot resets Boost to auto. It uses the same four-second half-life as
automatic bias, even when you pin a bias manually. Boost starts after eight
consecutive samples at 25.2 W or above with at least 1.75 busy CPU cores or
70% GPU activity. Starting requires package temperature at or below 82°C,
no active cooling limits and a running fan. It stops after 15 samples below
22 W or with both CPU below 1.25 cores and GPU below 45%. App names play no
role. Loss of workload telemetry cancels automatic Boost.

### Component cooling

Across all levels, the hottest CPU core reaching 88°C temporarily limits CPU
speed to 3.2 GHz. At 90°C or a new package throttle event the ceiling drops
to 2.8 GHz. It clears after 30 consecutive readings at or below 82°C without
new throttle events. An Intel GPU thermal alarm limits the integrated GPU to
1,200 MHz until 30 alarm-free readings. The driver exposes an alarm and no
separate GPU temperature. These ceilings can only tighten the selected
level and bias. An SSD alarm or its reported high temperature limit blocks
extra package power. The service does not change storage settings.

Waybar keeps brief throttling events in the tooltip for 60 seconds. It
shows a throttle warning for 250 ms of accumulated throttling or three
affected samples in five seconds. Current temperature alarms are immediate.

Check `power-mode status` and `journalctl -fu power-boost`. Boost checks
cooling every second and logs every 30 seconds while active. A missing
sensor, package temperature of 92°C or higher, fan speed below 1,000 RPM,
thermal throttling or unexpected power limit change pauses Boost.

### Temperature control and desktop alerts

The boost monitor checks CPU package temperature once per second. It applies
the matching ceiling on the first reading, including jumps across several
thresholds. Bias remains independently selectable throughout.

| Temperature reached | Sustained limit | Burst limit | Desktop alert |
| --- | ---: | ---: | --- |
| Start below 86°C | 32 W | 40 W | Boost on |
| 86°C | 32 W | 36 W | Burst reduced |
| 88°C | 31 W | 34 W | Boost power reduced |
| 90°C | 30 W | 32 W | Near cutoff |
| 92°C | Normal L0 | Normal L0 | Boost paused |

Auto checks again every second after a trip. Sustained demand can continue.
The first eligible activation starts at 29 W sustained and 30 W burst once
the package is at or below 82°C, the fan runs and component guards clear.
Every 30 consecutive readings at or below 85°C with clear guards restore
one step through 30/32, 31/34, 32/36 and 32/40 W. A fresh trip immediately
restores normal limits. For manual Boost, let the laptop cool and turn Boost off before requesting it again. The 92°C cutoff pauses the boost profile, leaving the laptop running.

The desktop watchdog shows the latest change in a single notification slot.
Warnings at 90°C and safety pauses use critical urgency. If notifications
are unavailable, cooling continues independently. Events expire after 30
seconds. Use `power-mode status` for the current limits, temperature, fan
speed and reason for a pause.
