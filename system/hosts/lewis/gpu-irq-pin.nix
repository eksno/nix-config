{ pkgs, ... }:
# Workaround for the Meteor Lake i915 GuC hang chain:
#   "GUC: TLB invalidation response timed out" -> Fence expiration -> GPU HANG
#   -> Hyprland SIGABRT (see FIXES.md 2026-10-20 / 2026-12-03).
#
# Upstream (Launchpad #2085434, Arch bbs #308313) reports that xe, PSR=0 and
# DC=0 do NOT fix it; pinning the i915 IRQ to one core and keeping that core
# out of deep C-states does, for several MTL users. Theory: the GuC's ~1ms
# response window is missed when the IRQ lands on a core parked in C6/C10.
#
# CPU 12 = first E-core on the Ultra 7 155H (0-11 P, 12-19 E, 20-21 LP-E).
# Only that core loses C6/C10; every other core keeps its idle states.
let
  cpu = "12";
  script = pkgs.writeShellScript "gpu-irq-pin" ''
    set -eu
    irq=$(${pkgs.gawk}/bin/awk '/i915/ { sub(":", "", $1); print $1; exit }' /proc/interrupts)
    if [ -z "$irq" ]; then
      echo "gpu-irq-pin: no i915 IRQ found" >&2
      exit 1
    fi
    echo ${cpu} > /proc/irq/$irq/smp_affinity_list
    for s in /sys/devices/system/cpu/cpu${cpu}/cpuidle/state*; do
      # Disable anything deeper than C1E (exit latency > 10us: C6, C10).
      if [ "$(cat $s/latency)" -gt 10 ]; then echo 1 > $s/disable; fi
    done
    echo "gpu-irq-pin: i915 IRQ $irq -> cpu${cpu}, deep C-states off on cpu${cpu}"
  '';
in
{
  systemd.services.gpu-irq-pin = {
    description = "Pin i915 IRQ to one CPU and keep it out of deep C-states (MTL GuC hang workaround)";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-modules-load.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = script;
      RemainAfterExit = true;
    };
  };

  # Affinity/cpuidle can reset if CPUs are hot-unplugged across deep suspend.
  powerManagement.resumeCommands = "${script}";
}
