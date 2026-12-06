# Laptop karaoke

Run `karaoke` to hear the laptop microphone through the laptop speakers.
Run `karaoke off` to stop monitoring and restore the previous audio routes.
The command uses a temporary user service. It does not start at login.

```sh
karaoke                   # Start with 35% monitor volume.
karaoke volume 50         # Change only the microphone monitor volume.
karaoke status            # Show service state, devices, and monitor volume.
karaoke off
karaoke on --latency 20   # Try a larger buffer if audio crackles.
karaoke devices           # List node names for explicit device selection.
karaoke on --source NODE_NAME --sink NODE_NAME
```

The command selects an available internal ALSA speaker port and microphone port.
It prefers digital or internal microphones and excludes unavailable headset ports,
HDMI outputs, USB devices, Bluetooth devices, and sink monitors from automatic selection.
It unmutes the selected devices but preserves their hardware gain.
The monitor starts at zero gain before the command sets its requested volume.

Existing PulseAudio playback streams move to the laptop speakers.
New applications use the speakers as the default output.
Applications that explicitly select another device can override that default.
On stop, the command restores the default, moved streams, ports, and mute settings
if those settings still have the values that karaoke applied.
Other volume controls continue to control their usual devices.

## Research and decisions

Checked on 2026-12-06 against the PipeWire documentation and source.
The live host runs PipeWire 1.6.11.

- [Native echo cancellation](https://docs.pipewire.org/page_module_echo_cancel.html)
  supports `monitor.mode`, which captures speaker playback as the echo reference.
  This includes backing music and the amplified microphone signal. Pinning that
  reference to the selected speaker avoids a reference change when defaults change.
- The [PulseAudio compatibility module](https://docs.pipewire.org/page_pulse_module_echo_cancel.html)
  exposes fewer controls. The command loads the native module in a temporary
  `pw-cli` process so it can use monitor mode and explicit stream properties.
- The [WebRTC implementation](https://github.com/PipeWire/pipewire/blob/1.6.11/spa/plugins/aec/aec-webrtc.cpp)
  processes 10 ms blocks. Automatic gain control is disabled upstream by default.
  Speech noise suppression, voice detection, and transient suppression are also
  disabled here. This is a design choice to preserve musical dynamics and sustained
  notes. The high-pass filter remains enabled to reduce low-frequency noise.
- [PipeWire loopback](https://docs.pipewire.org/page_module_loopback.html)
  supports a latency request. The command requests 10 ms at 48 kHz and mixes the
  microphone to mono for centered playback. This is not a measured end-to-end latency.
  The echo processor, hardware buffers, and scheduling add delay.
- The temporary audio processes belong to one systemd user service. Shutdown
  stops the monitor before the echo reference. Device removal or process failure
  stops the session. Repeat starts do not create duplicate monitors.

## HiFi and Pro Audio

The verse sound card offers HiFi profiles for speakers or headphones, plus Pro Audio.
A temporary Pro Audio probe exposed five outputs and two inputs without port labels.
The speaker PCM is device 0; the digital microphone PCM is device 6.
The probe restored the HiFi speaker profile. Subsequent checks confirmed the original
speaker and microphone volumes, mute settings, and effective default devices.

HiFi uses the laptop's UCM configuration. Pro Audio exposes raw PCM devices and can
change scheduling behavior. Its name does not establish lower latency on this laptop.
See [WirePlumber ALSA configuration](https://pipewire.pages.freedesktop.org/wireplumber/daemon/configuration/alsa.html)
and [PipeWire ALSA properties](https://docs.pipewire.org/page_man_pipewire-props_7.html).
The HiFi graph ran at 256 frames and 48 kHz during testing: a 5.33 ms graph cycle.
This does not measure the complete microphone-to-speaker delay.

The command preserves the selected card profile. HiFi is the tested default.
If you select Pro Audio in your sound controls, use explicit node names:

```sh
karaoke on \
  --sink alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.pro-output-0 \
  --source alsa_input.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.pro-input-6
```

These names apply to verse. Use `karaoke devices` to inspect another machine.
Automatic selection requires labeled speaker and microphone ports.

## Limits and tuning

Echo cancellation targets conferencing. Using it for live vocal reinforcement is
an experiment: the reference and the singer's voice are correlated, so cancellation
can also affect the wanted voice. Laptop geometry and speaker distortion affect
feedback and sound quality. This configuration cannot guarantee feedback prevention.

Start with moderate speaker volume. Increase `karaoke volume` gradually.
If feedback occurs, run `karaoke off` or reduce speaker volume.
If the voice sounds chopped or delayed, reduce monitor volume.
For higher volume or better vocal quality, use a separate microphone close to the singer
and speakers farther from the microphone.

The command does not change card profiles or restart WirePlumber.
If no internal devices appear, first resolve the host's audio profile problem.
See `memory/verse-audio-profile-off-recurring.md`.

## Feedback protection

The voice monitor now passes through four native PipeWire peaking filters.
Each filter starts with zero gain change. A separate detector observes the
echo-cancelled microphone at 16 kHz. The detector applies a narrow 18 dB cut
when it identifies a growing, concentrated tone between 650 Hz and 7.5 kHz.
It stops monitoring if a loud tone persists, a filtered tone continues to grow,
four filter slots are exhausted, or the detector fails.

The detector uses a 64 ms analysis window with 20 ms updates. This analysis
runs outside the audible path. The filters process audio in PipeWire.
A stop latches: the command does not automatically resume monitoring.
Use `karaoke status` to inspect detected frequencies and the stop reason.

This is a heuristic, not a guarantee against feedback. Low-frequency or complex
feedback can escape detection. Whistling or sustained high notes can cause false
triggers. The software does not measure sound pressure at your ears.
The volume sliders remain under operator control.

For the C920, use `karaoke on --source C920 --volume 60`.
Device selectors accept an exact node name or a unique name/description fragment.
The default source remains the laptop microphone.
For a Bluetooth source, the command temporarily holds a microphone-capable
profile and restores its prior automatic-switching policy on stop.

## Validation

The live graph on verse selected the Digital Microphone (`HiFi__Mic1__source`)
and Speaker (`HiFi__Speaker__sink`). All microphone, reference, and monitor links
were active at 48 kHz with a requested 10 ms latency.
Automated checks cover selection, lifecycle, duplicate starts, volume control,
startup failure cleanup, and removal of the temporary nodes.
Acoustic cancellation strength and vocal quality still require a listening test.

## Listening tests and other open-source projects

The operator heard useful amplification with the full speaker reference enabled,
but sustained singing pulsed heavily. Excluding the monitored voice from the
reference caused feedback. That experiment was reverted. The mono channel map
now uses the valid PipeWire channel name `MONO`.
The operator tried several volume combinations and requested no further volume changes.
The cause of the pulsing is not proven. The short scheduling check showed no increase
in the karaoke node error counters while the issue was present.

The following projects were inspected on 2026-12-06:

- [Open Karaoke](https://github.com/osmanahmadxai/open-karaoke) provides live
  monitoring, pitch correction, effects, backing tracks, and lyrics. Its
  [vocal chain](https://github.com/osmanahmadxai/open-karaoke/blob/main/src-tauri/src/audio/chain.rs)
  has no acoustic echo canceller. Its FAQ recommends headphones and disabling
  monitoring when using speakers. It does not solve the feedback problem by itself.
- [openMHA](https://github.com/HoerTech-gGmbH/openMHA) includes adaptive feedback
  cancellation intended for live amplification. Its
  [live AFC example](https://github.com/HoerTech-gGmbH/openMHA/tree/master/examples/31-adaptive-feedback-canceller)
  requires calibration and a measured round-trip delay. Its README explicitly
  identifies vulnerability to correlated speech and music. This is a relevant
  research framework, not a verified solution for this laptop.
- [Echoless](https://github.com/Haor/Echoless) offers WebRTC AEC3 and alternative
  engines, a delay probe, a standalone CLI, and Linux monitor-source capture.
  Its README labels Linux experimental and unverified on hardware. LocalVQE
  provides an alternative 16 kHz speech model, including an AEC-only model.
  Neither the documentation nor the inspected code establishes suitability for
  live singing amplification. Its bypass control passes raw microphone audio;
  bypass must not be used as an emergency mute in this setup.
- [voice-engine/ec](https://github.com/voice-engine/ec) uses SpeexDSP echo
  cancellation with ALSA and FIFO routing. The
  [Speex documentation](https://speex.org/docs/manual/speex-manual/node7.html)
  separates its echo canceller from optional residual-echo preprocessing. This
  offers another algorithm to evaluate, but requires integration and alignment.

No inspected project establishes a drop-in, feedback-free laptop karaoke setup.
No alternative project was installed during this research. The current live
configuration and operator-selected volumes were left unchanged.


Feedback protection validation used generated signals and virtual PipeWire devices.
The native filter reduced a 2400 Hz tone by 18.00 dB and changed a 1000 Hz tone
by -0.08 dB. A loud ringing test caused the actual guard to mute a virtual
monitor and exit with a latched stop. No test signal reached physical speakers.
Synthetic tests covered noise, harmonic vowels, short attacks, growing tones,
persistent ringing, and invalid samples. These tests do not prove performance
with every voice, room, or feedback condition.
