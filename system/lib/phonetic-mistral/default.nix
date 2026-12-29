{ pkgs, ... }:
let
  # v1.1.0 adds realtime streams and the interactive set-mistral-key command.
  upstream = pkgs.fetchFromGitHub {
    owner = "startino";
    repo = "phonetic";
    rev = "1b60fd32d0c0910df78b11ee86e7ad05fba2c65e";
    hash = "sha256-jk0t14zIzHaafscbgLD5BoWMpZImpNDydEid61pjPaQ=";
  };
  silero = pkgs.fetchurl {
    url = "https://files.pythonhosted.org/packages/45/e4/5b8e7edbd7dd64c56a5f2b6794cef3479a9cf6953cd369386a94e5a45f21/silero_vad-6.3-py3-none-any.whl";
    sha256 = "4ac390372ab796e13051684f3f61bb87e2ee49ed947626285f4d55a19e6a3b90";
  };
  # Leave the old profiles file and OpenRouter rescue tool intact.
  legacy = pkgs.phonetic.overridePythonAttrs (old: {
    postPatch = (old.postPatch or "") + ''
      substituteInPlace phonetic/app.py --replace-fail \
        'self._resolve_profile(profile_id).id' \
        'self._resolve_profile("Migrated" if profile_id == "r" else profile_id).id'
      python -m compileall -q phonetic
    '';
  });
in
{
  services.phonetic.package = pkgs.phonetic.overridePythonAttrs (old: {
    version = "1.1.0";
    src = upstream;
    patches = [ ./mistral.patch ];
    dependencies =
      old.dependencies
      ++ (with pkgs.python313Packages; [
        websockets
        onnxruntime
      ]);
    postPatch = ''
      cp ${./dictation.py} phonetic/dictation.py
      cp ${./screen.py} phonetic/screen.py
      cp ${./speech_guard.py} phonetic/speech_guard.py
      ${pkgs.unzip}/bin/unzip -p ${silero} silero_vad/data/silero_vad.onnx > phonetic/silero_vad.onnx
      substituteInPlace phonetic/config.py --replace-fail \
        'return _config_dir() / "profiles.json"' 'return Path("${./profiles.json}")'
      substituteInPlace phonetic/app.py --replace-fail \
        '@legacy@' '${legacy}/bin/phonetic'
      python -m compileall -q phonetic
    '';
    postInstall = old.postInstall + ''
      cp phonetic/silero_vad.onnx $out/${pkgs.python313.sitePackages}/phonetic/
    '';
  });
}
