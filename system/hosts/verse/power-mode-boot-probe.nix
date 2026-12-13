{ config, pkgs, ... }:
let
  turbostat = config.boot.kernelPackages.turbostat;

  # TEMPORARY diagnostic. Remove once the boot-time power gap is explained.
  #
  # Report: after boot, verse draws ~11-12W at L9 although status shows L9, and
  # re-running `power-mode 9` drops the draw. A live comparison of settings
  # could not reproduce it later in the same boot. This probe captures the state
  # right after boot instead: two measurement windows before a re-apply (to
  # separate settling boot load from settings) and one after it, plus a diff of
  # every power-related setting. Output: /var/lib/power-mode/boot-probe/.
  probe = pkgs.writeShellScript "power-mode-boot-probe" ''
    set -u
    # A rebuild starts the timer late; only a real boot is useful.
    [ "$(cut -d. -f1 /proc/uptime)" -lt 600 ] || exit 0
    export PATH=${pkgs.lib.makeBinPath [ pkgs.coreutils pkgs.gawk pkgs.gnugrep pkgs.gnused pkgs.diffutils pkgs.procps pkgs.iw turbostat ]}
    out=/var/lib/power-mode/boot-probe
    mkdir -p "$out"
    log="$out/$(date +%Y%m%d-%H%M%S)-$(cut -c1-8 /proc/sys/kernel/random/boot_id).log"
    BAT=$(ls -d /sys/class/power_supply/BAT* | head -1)
    RAPL=/sys/class/powercap/intel-rapl:0

    settings() {
      for f in \
        /sys/devices/system/cpu/cpu*/online \
        /sys/devices/system/cpu/cpu*/cpufreq/scaling_{max,min}_freq \
        /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor \
        /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference \
        /sys/devices/system/cpu/intel_pstate/* \
        /sys/devices/system/cpu/intel_uncore_frequency/*/*_freq_khz \
        /sys/class/powercap/intel-rapl*/constraint_*_power_limit_uw \
        /sys/class/powercap/intel-rapl*/enabled \
        /sys/class/drm/card*/gt/gt*/rps_{min,max}_freq_mhz \
        /sys/class/drm/card*/gt/gt*/slpc_power_profile \
        /sys/firmware/acpi/platform_profile \
        /sys/module/pcie_aspm/parameters/policy \
        /sys/bus/pci/devices/*/power/control \
        /sys/bus/usb/devices/*/power/control \
        /sys/class/backlight/*/brightness \
        /proc/irq/*/effective_affinity_list; do
        [ -f "$f" ] && echo "$f=$(cat "$f" 2>/dev/null)"
      done
      for i in $(iw dev | awk '/Interface/{print $2}'); do
        echo "wifi:$i=$(iw dev "$i" get power_save 2>/dev/null)"
      done
    }

    # One 20s window: battery draw, RAPL package draw (valid on AC too),
    # turbostat summary, busiest processes and interrupt sources.
    measure() {
      echo "== measure: $1 (uptime $(cut -d' ' -f1 /proc/uptime)s, $(cat "$BAT/status") $(cat "$BAT/capacity")%) =="
      cp /proc/interrupts /run/power-mode-probe-irq0
      e0=$(cat "$RAPL/energy_uj"); s=0
      turbostat --quiet --Summary --interval 20 --num_iterations 1 \
        --show Busy%,Bzy_MHz,CPU%c6,Pkg%pc2,Pkg%pc6,GFX%rc6,PkgWatt,GFXWatt 2>&1 &
      tpid=$!
      for _ in $(seq 20); do s=$((s + $(cat "$BAT/power_now"))); sleep 1; done
      wait "$tpid"
      e1=$(cat "$RAPL/energy_uj")
      awk -v s="$s" -v e0="$e0" -v e1="$e1" 'BEGIN { printf "battery avg: %.2fW  rapl pkg avg: %.2fW\n", s/20e6, (e1-e0)/20e6 }'
      echo "-- interrupts in window (top 10) --"
      awk 'NR==FNR { for (i=2;i<NF;i++) if ($i ~ /^[0-9]+$/) a[$1]+=$i; next }
           { t=0; for (i=2;i<NF;i++) if ($i ~ /^[0-9]+$/) t+=$i; d=t-a[$1]; if (d>0) print d, $0 }' \
        /run/power-mode-probe-irq0 /proc/interrupts | sort -rn | head -10 | cut -c1-160
      echo "-- top processes --"
      top -bn1 -o %CPU | sed -n '7,17p'
    }

    {
      echo "power-mode boot probe $(date -Is)"
      echo "current-level=$(cat /tmp/power-mode/current-level 2>/dev/null) user-level=$(cat /var/lib/power-mode/user-level 2>/dev/null)"
      for f in /tmp/power-mode/lever-*; do [ -f "$f" ] && echo "$(basename "$f")=$(cat "$f")"; done
      settings > /run/power-mode-probe-a
      measure "boot state, window 1"
      measure "boot state, window 2 (no changes)"
      level=$(cat /tmp/power-mode/current-level 2>/dev/null || cat /var/lib/power-mode/user-level)
      echo "== re-apply: power-mode --auto $level (exit $(/run/current-system/sw/bin/power-mode --auto "$level" > /dev/null 2>&1; echo $?)) =="
      settings > /run/power-mode-probe-b
      measure "after re-apply"
      echo "== settings diff (boot -> after re-apply) =="
      diff /run/power-mode-probe-a /run/power-mode-probe-b && echo "(no differences)"
      echo "== full boot settings =="
      cat /run/power-mode-probe-a
    } > "$log" 2>&1
    rm -f /run/power-mode-probe-*
  '';
in
{
  systemd.services.power-mode-boot-probe = {
    description = "TEMPORARY: record power state after boot and after a power-mode re-apply";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = probe;
    };
  };

  # Late enough that the desktop session and its startup load have begun.
  systemd.timers.power-mode-boot-probe = {
    wantedBy = [ "timers.target" ];
    timerConfig.OnBootSec = "3min";
  };
}
