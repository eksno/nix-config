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

## Gaming on verse

At L0 on AC power, the gaming-power service watches for populated Steam app
scopes. This includes non-game Steam apps using the same scope naming scheme.
The Steam client alone does not trigger it. Games launched outside Steam
without a matching scope keep the normal profile.

Once the fan is running, the service caps CPU frequencies at 3.2 GHz, leaving
slower cores at their hardware maximum. It can raise the package limits from
28/30 W to 32/40 W sustained/burst. The higher sustained limit exceeds the
Zenbook's advertised 28 W rating. Unplugging, closing the last Steam app or
stopping the service restores normal L0. Selecting L1–L9 applies that level.

Check `power-mode status` and `journalctl -fu gaming-power`. While active, the
service checks cooling and limits every second and logs a sample every 30
seconds. It restores L0 and pauses until all Steam apps exit on a missing
sensor, package temperature of 92°C or higher, fan speed below 1,000 RPM,
thermal throttling or unexpected changes to the limits. These are conservative
local cutoffs. Firmware protections remain enabled.

### Temperature control and desktop alerts

The gaming monitor checks CPU package temperature once per second. It applies
the matching ceiling on the first reading, including jumps across several
thresholds. The CPU cap stays at 3.2 GHz while gaming mode is active.

| Temperature reached | Sustained limit | Burst limit | Desktop alert |
| --- | ---: | ---: | --- |
| Start below 86°C | 32 W | 40 W | Gaming mode on |
| 86°C | 32 W | 36 W | Burst reduced |
| 88°C | 31 W | 34 W | Gaming power reduced |
| 90°C | 30 W | 32 W | Near cutoff |
| 92°C | Normal L0 | Normal L0 | Gaming mode paused |

Each 30 consecutive readings at or below 85°C restores one step. Warmer
readings reset that timer. A safety pause still requires closing all Steam
apps. The 92°C cutoff pauses the gaming profile, leaving the laptop running.

The desktop watchdog shows the latest change in a single notification slot.
Warnings at 90°C and safety pauses use critical urgency. If notifications
are unavailable, cooling continues independently. Events expire after 30
seconds. Use `power-mode status` for the current limits, temperature, fan
speed and reason for a pause.
