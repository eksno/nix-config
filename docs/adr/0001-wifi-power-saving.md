# Wi-Fi power saving only at level 9

- Status: Accepted
- Date: 2026-10-30
- Scope: Wi-Fi power policy on `verse`

Keep Wi-Fi power saving disabled at power-mode levels 0–8. Enable it only at level 9, where maximum power saving takes priority over latency. Boot defaults and runtime power-mode changes must follow this policy.

## Reason

Wi-Fi power saving caused intermittent latency spikes between `verse` in Cebu and `pluto` in Germany. Repeated tests on one unchanged TCP connection confirmed that the effect also applies to application traffic.

The access point uses a 102.4 ms beacon interval. A one-second probe shifts by approximately 24 ms against this interval. Buffered replies waiting for the radio to wake explain the observed staircase. The precise radio-level sequence was not captured.

MTR's additional traffic suppressed the spikes in a concurrent ordinary ping. Stable MTR measurements therefore did not exclude local Wi-Fi delay.

## Evidence

Tests ran on 2026-10-30. All times below are milliseconds.

| Test | Samples | Mean RTT | Maximum RTT | Standard deviation |
| --- | ---: | ---: | ---: | ---: |
| ICMP, power saving on | 60 | 213.341 | 300.302 | 21.937 |
| ICMP, power saving off | 60 | 201.774 | 202.495 | 0.194 |
| Same TCP connection, on | 40 | 229.089 | 372.694 | 33.178 |
| Same TCP connection, off | 40 | 210.765 | 212.223 | 0.379 |
| Same TCP connection, on again | 40 | 239.300 | 320.114 | 33.131 |
| Same TCP connection, off again | 40 | 210.695 | 211.034 | 0.193 |

ICMP had no packet loss. Every TCP echo request completed. The TCP test sent one application echo per second through an established SSH connection.

A short battery test changed only Wi-Fi power saving. Average whole-laptop draw was 14.86 W with power saving enabled and 14.90 W with it disabled. Background variation exceeded the 0.05 W difference. This result does not establish a Wi-Fi-only power cost or prove that the cost is negligible under other workloads.

The decision prioritizes the demonstrated latency improvement. Level 9 retains the option to trade latency for possible energy savings.

## Consequences

- Levels 0–8 must not enable Wi-Fi power saving, including after leaving level 9.
- Level 9 may restore the measured jitter. This is an accepted trade-off at that level.
- Other power-saving controls remain independent of this Wi-Fi policy.
- Disabling Wi-Fi power saving does not guarantee a particular network RTT. Separate TCP connections had different baseline delays, including one near 297 ms.

## Implementation status

This ADR records the accepted policy. At recording time, Wi-Fi power saving was disabled only at runtime. Persistent configuration still enabled it through the Intel defaults and power-mode levels 2–9. Updating those settings remains separate implementation work.
