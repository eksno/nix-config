{ pkgs, ... }:
{
  environment.systemPackages = [
    (pkgs.writeShellApplication {
      name = "karaoke";
      runtimeInputs = [ (pkgs.python3.withPackages (ps: [ ps.numpy ])) pkgs.pipewire pkgs.pulseaudio pkgs.systemd pkgs.wireplumber ];
      text = ''
        exec python3 ${./.}/karaoke.py "$@"
      '';
    })
  ];
}
