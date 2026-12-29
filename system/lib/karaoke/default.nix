{ pkgs, ... }:
let
  gentleAec = pkgs.stdenv.mkDerivation {
    pname = "karaoke-gentle-aec";
    version = "1";
    dontUnpack = true;
    nativeBuildInputs = [ pkgs.pkg-config ];
    buildInputs = [ pkgs.webrtc-audio-processing ];
    buildPhase = ''
      runHook preBuild
      grep -q WebRTC-Aec3EnforceMoreTransparentNormalSuppressorTuning \
        ${pkgs.webrtc-audio-processing.src}/webrtc/modules/audio_processing/aec3/echo_canceller3.cc
      $CXX -std=c++17 -shared -fPIC -O2 \
        $(pkg-config --cflags webrtc-audio-processing-2) \
        -I${pkgs.webrtc-audio-processing.src}/webrtc \
        ${./gentle-aec.cpp} -o libkaraoke-gentle-aec.so \
        $(pkg-config --libs webrtc-audio-processing-2)
      runHook postBuild
    '';
    installPhase = ''
      install -Dm755 libkaraoke-gentle-aec.so $out/lib/libkaraoke-gentle-aec.so
    '';
  };
in
{
  environment.systemPackages = [
    (pkgs.writeShellApplication {
      name = "karaoke";
      runtimeInputs = [ pkgs.python3 pkgs.pipewire pkgs.pulseaudio pkgs.systemd pkgs.wireplumber pkgs.fzf ];
      text = ''
        export KARAOKE_AEC_GENTLE_LIB="${gentleAec}/lib/libkaraoke-gentle-aec.so"
        export KARAOKE_COMPRESSOR_LIB="${pkgs.ladspaPlugins}/lib/ladspa/sc4m_1916.so"
        exec python3 ${./.}/karaoke.py "$@"
      '';
    })
  ];
}
