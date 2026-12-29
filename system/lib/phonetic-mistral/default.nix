{
  pkgs,
  inputs,
  config,
  lib,
  ...
}:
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
  # Continue recording history on machines still using OpenRouter.
  legacy = pkgs.phonetic.overridePythonAttrs (old: {
    patches = [ ./legacy-history.patch ];
    postPatch = (old.postPatch or "") + ''
      cp ${./costs.py} phonetic/costs.py
      cp ${./history.py} phonetic/history.py
      substituteInPlace phonetic/transcribe.py --replace-fail \
        'print(f"[{tag}] Response meta: {json.dumps(meta)}")' 'from .costs import track; track(data)'
      substituteInPlace phonetic/app.py --replace-fail \
        'self._resolve_profile(profile_id).id' \
        'self._resolve_profile("Migrated" if profile_id == "r" else profile_id).id'
      ${oneTake}
      python -m compileall -q phonetic
    '';
  });
  # Lewis only: any shortcut ends the current recording instead of switching takes.
  oneTake = lib.optionalString (config.networking.hostName == "lewis") ''
    cp ${./one_take.py} phonetic/one_take.py
    python ${./apply_one_take.py}
  '';
in
{
  nixpkgs.overlays = [
    (final: _: {
      # The pinned package still hardcodes Python 3.12, which no longer supports Sphinx.
      phonetic =
        (final.callPackage (inputs.phonetic + "/nix/package.nix") {
          python312Packages = final.python313Packages // {
            # Drop pynput's lint-only setup dependency unless already removed on Lewis.
            pynput = final.python313Packages.pynput.overridePythonAttrs (
              old:
              let
                keep = d: (d.pname or "") != "setuptools-lint";
              in
              lib.optionalAttrs (lib.any (d: !(keep d)) old.nativeBuildInputs) {
                nativeBuildInputs = builtins.filter keep old.nativeBuildInputs;
                postPatch = old.postPatch + ''
                  substituteInPlace setup.py --replace-fail "'setuptools-lint >=0.5'," ""
                '';
              }
            );
          };
        }).overridePythonAttrs
          (old: {
            postFixup = builtins.replaceStrings [ "python3.12" ] [ "python3.13" ] old.postFixup;
          });
    })
  ];

  environment.systemPackages = [
    (pkgs.writeShellScriptBin "phonetic-rescue" ''
      exec ${config.services.phonetic.package}/bin/phonetic rescue "$@"
    '')
  ];

  services.phonetic.package = pkgs.phonetic.overridePythonAttrs (old: {
    version = "1.1.0";
    src = upstream;
    patches = [
      ./mistral.patch
      ./history.patch
      ./profiles.patch
      ./costs.patch
    ];
    dependencies =
      old.dependencies
      ++ (with pkgs.python313Packages; [
        websockets
        onnxruntime
      ]);
    postPatch = ''
      cp ${./profile_editor.py} phonetic/profile_editor.py
      cp ${./profile_settings.py} phonetic/profile_settings.py
      cp ${./history_ui.py} phonetic/history_ui.py
      cp ${./rescue.py} phonetic/rescue.py
      cp ${./dictation.py} phonetic/dictation.py
      cp ${./screen.py} phonetic/screen.py
      cp ${./speech_guard.py} phonetic/speech_guard.py
      ${pkgs.unzip}/bin/unzip -p ${silero} silero_vad/data/silero_vad.onnx > phonetic/silero_vad.onnx
      ${lib.optionalString (config.networking.hostName == "lewis") ''
        substituteInPlace phonetic/config.py --replace-fail \
          'return _config_dir() / "profiles.json"' 'return Path("${./profiles.json}")'
      ''}
      cp ${./costs.py} phonetic/costs.py
      cp ${./history.py} phonetic/history.py
      substituteInPlace phonetic/app.py --replace-fail \
        '@legacy@' '${legacy}/bin/phonetic'
      ${oneTake}
      python -m compileall -q phonetic
    '';
    preFixup = old.preFixup + ''
      makeWrapperArgs+=(--prefix PATH : ${pkgs.mpv-unwrapped}/bin)
    '';
    postInstall = old.postInstall + ''
      mkdir -p $out/share/applications
      substitute ${./phonetic.desktop} $out/share/applications/phonetic.desktop --replace-fail '@out@' "$out"
      cp phonetic/silero_vad.onnx $out/${pkgs.python313.sitePackages}/phonetic/
    '';
  });
}
