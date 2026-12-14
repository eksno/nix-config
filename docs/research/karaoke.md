# Laptop karaoke

Run `karaoke` to reuse the last microphone, speakers, monitor volume, latency, and EQ.
Run `karaoke off` to stop monitoring and restore the previous audio routes and microphone level.
The command uses a temporary user service. It does not start at login.
Fresh settings default to the tested `tuned` EQ and `silent` echo reference.
Saved selections override those defaults. Silent reference avoids the vocal
cancellation found in testing; it does not cancel sound returning from speakers.

```sh
karaoke                   # Resume the last setup (first use: laptop mic, 35%).
karaoke volume 50         # Change only the microphone monitor volume.
karaoke eq vocal          # Gentle voice EQ; switches live while running.
karaoke eq vocal-notch    # Vocal EQ plus a narrow cut at the measured ringing frequency.
karaoke eq vocal-notch --debug # Record this setup until Enter, then stop karaoke.
karaoke eq radio          # Narrow old-radio tone.
karaoke eq megaphone      # Nasal, forward megaphone effect.
karaoke eq flat           # Remove the voice EQ.
karaoke --reference silent --eq tuned  # Restore the tested C920 monitoring setup.
karaoke --compressor peaks # Reduce loud peaks without boosting quiet singing.
karaoke --compressor off   # Compare with compression bypassed.
karaoke status            # Show service state, devices, and monitor volume.
karaoke off
karaoke on --latency 20   # Try a larger buffer if audio crackles.
karaoke mic               # Pick a microphone with readable names.
karaoke devices           # Open the microphone picker in a terminal.
karaoke devices --list    # List valid microphone names without a picker.
karaoke --source          # Another way to open the microphone picker.
karaoke on --source NODE_NAME --sink NODE_NAME
```

In a terminal, first use opens the microphone picker. A disconnected saved mic
also opens the picker. It shows available microphones, including USB and Bluetooth,
and hides speaker monitors, karaoke's own source, and unplugged input ports.
Type to search, use the arrow keys, and press Enter to start with that mic.
Escape leaves playback and saved settings unchanged. `karaoke mic` switches an
active session after selection and remembers the chosen microphone.

`--source` accepts an exact node name or a unique fragment of its description,
for example `karaoke --source "Digital Microphone"` or `karaoke --source C920`.
`karaoke devices --list` shows the available descriptions and exact names.

Without interactive selection, first use selects an available internal ALSA
speaker port and microphone port.
It prefers digital or internal microphones and excludes unavailable headset ports,
HDMI outputs, USB devices, Bluetooth devices, and sink monitors from automatic selection.
It unmutes the selected devices. For the tested C920 node,
it applies 30% C920 mic volume. The master speaker volume and all other device
gains stay under operator control.
The monitor starts at zero gain before the command sets its requested volume.

Settings are saved in `$XDG_STATE_HOME/karaoke/settings.json`, normally
`~/.local/state/karaoke/settings.json`. Monitor volume changes in pulsemixer are
saved on the next one-second status check. Explicit options override saved values.
If a saved mic is disconnected, interactive startup asks the operator to choose;
noninteractive startup fails instead of silently choosing a different mic.
You can adjust hardware levels in the desktop mixer during karaoke. On stop,
the command restores each C920 mic channel to its level from before the session,
even if you adjusted it while singing. It does not set or restore master speaker
volume, including when an effect change restarts the service. This also applies to Super+Escape and cleanup after
an audio-process failure. A disconnected device cannot be restored until it exists;
the service reports the failure and continues restoring the remaining devices.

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

## Echo-canceller comparison

`karaoke --aec mobile` switches to WebRTC's alternate mobile echo canceller.
`karaoke --aec standard` switches back. Both preserve the current monitor level
and save the mode for the next start. The first-use default remains standard.
Mobile is an experimental comparison, not a promise of better singing quality.

The installed WebRTC audio-processing 2.1 library contains the mobile canceller,
and a silent graph test confirmed it produces audio at the current graph rate.
The mode is exposed by the [PipeWire WebRTC adapter](https://raw.githubusercontent.com/PipeWire/pipewire/1.6.11/spa/plugins/aec/aec-webrtc.cpp).

### Saved C920 monitoring setup

The operator reported clean playback when the echo reference was replaced with
silence. The same held note had deep cuts when its amplified copy was included
in the reference, even at 100% speaker volume. The comparison is preserved as
`karaoke --reference silent --eq tuned`. Plain `karaoke` reuses this selection.

The `tuned` preset reproduces the tested 100 Hz high-pass, 564 Hz / -12 dB / Q 10
middle band, and 6.5 kHz low-pass. Unlike live filter edits, this survives a restart.
A private null sink supplies the silent reference and is removed on shutdown.
The physical speakers remain the normal output for music and monitored voice.

A silent reference does not cancel sound returning from the speakers. The
microphone processing path stays in place to preserve the tested setup, but it
receives no speaker signal to subtract. Super+Escape remains the manual stop.
`karaoke --reference full` restores the full speaker reference for comparison.
Startup applies the tested C920 30% level temporarily; shutdown restores its
pre-session level. The speaker master remains at the level you choose. Voice
playback still uses its saved volume.

### Gentle standard cancellation experiment

`karaoke --aec gentle` keeps AEC3 and enables only
`WebRTC-Aec3EnforceMoreTransparentNormalSuppressorTuning`. In the installed
WebRTC audio-processing 2.1 source, this changes the low-frequency normal
suppression thresholds from 0.3/0.4 to 0.4/0.5. Linear echo subtraction and the
other suppression controls remain unchanged. This is an experimental internal
WebRTC setting, not a guarantee against vocal cuts or feedback.

A small preload library initializes that field trial before the echo-canceller
module loads. Only its `pw-cli` child gets `LD_PRELOAD`; PipeWire, browsers,
recorders, and other applications do not. The build checks that the experiment
exists in the matching WebRTC source. Startup verifies the selected trial and
writes a journal message. The normal default remains standard.

The mobile-mode listening test produced feedback and was stopped with
Super+Escape. It is not the preferred alternative for this setup.

A manual 564 Hz, -12 dB, Q 10 EQ cut removed the idle ringing in one comparison,
but the held note still had deep cuts after standard cancellation. That manual
EQ adjustment was subsequently saved as the `tuned` preset.

## Voice EQ

`karaoke eq vocal` uses a 100 Hz high-pass filter, a broad 3 dB cut at 300 Hz,
and a 6.5 kHz low-pass filter. `karaoke eq radio` uses a 300 Hz high-pass filter,
a broad 2 dB boost at 1.2 kHz, and a 3.2 kHz low-pass filter. These are starting
points for listening tests, not measured corrections for this microphone.
The radio preset changes the timbre; a transatlantic accent requires vocal delivery.

The filters use [PipeWire's native biquads](https://docs.pipewire.org/page_module_filter_chain.html).
`karaoke eq flat` restores direct monitoring without the EQ filters. Switching
presets briefly restarts the service, preserves the current monitor level, and
saves the selection for the next start. Echo cancellation remains enabled with
all three presets. EQ does not repair clipping or guarantee removal of pulsing.
The flag form, such as `karaoke --eq vocal`, also switches an active session.

## Manual stop

Press **Super+Escape** to stop karaoke, or run
`systemctl --user stop karaoke.service`. The shortcut runs on key press and also
works while the screen is locked. It stops the monitor before removing its echo
reference. Echo cancellation remains enabled.

The automatic tone detector and notch filters were removed after a held high note
around 656 Hz caused a false shutdown. The flat preset selects a direct branch inside the filter graph, bypassing EQ. There is no automatic feedback cutoff.

Live tests found that loud singing overloaded the C920 input at 44 dB and 34 dB
capture gain. Reducing it to 24 dB improved the sound during those early tests.
The later successful test used C920 30%, speakers 100%, and voice playback 105%.
The command applies the C920 level for the session; master speaker volume stays
under operator control.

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


The previous detector was tested with synthetic tones and virtual PipeWire
devices, but it still stopped a real held high note. Those detector-specific
tests were removed with the detector. Device-selection and silent lifecycle
tests remain. Live listening is needed to assess each room and microphone setup.


## Peak compression

`karaoke --compressor peaks` adds the [SWH SC4 mono compressor](https://github.com/swh/ladspa/blob/master/sc4m_1916.xml)
after EQ, through PipeWire's [LADSPA filter-chain support](https://docs.pipewire.org/page_module_filter_chain.html).
The initial test uses peak detection, a -12 dBFS threshold, 3:1 ratio, 2 dB knee
radius, 2 ms attack, and 150 ms release. Makeup gain is zero. Below the knee,
settled gain is unity; louder input receives gain reduction. There is no
look-ahead buffer. Attack and release affect gain response, not a delayed audio buffer.

This is compression, not a hard output ceiling or a repair for clipping inside
the microphone. The threshold is an initial listening-test setting. Existing mic,
speaker, monitor, EQ, and reference settings still apply. Compression works with
flat EQ too. `karaoke --compressor off` bypasses it. Both commands save the choice
across restarts; without a saved choice it starts off.

The offline check uses generated quiet/loud/quiet sine segments and checks that
quiet audio returns to unity gain, loud audio is reduced, and no sample is boosted.
The live lifecycle check keeps monitor volume at zero while switching compression,
changing EQ, restarting, and testing cleanup after a process failure.


## Ringing test, 2026-12-10

The manual recording `20261210-162502-manual` contains a lingering narrow tone
around 542–550 Hz near 30 seconds and 59–60 seconds. The selected preset was
`vocal`, with silent reference and peak compression. `vocal-notch` keeps that
vocal EQ and adds one 545 Hz peaking cut at -6 dB, Q 10. This is a listening-test
preset, not a general calibration for other microphones or rooms. Use
`karaoke eq vocal` to compare without the added cut. Selecting either preset saves
it across restarts. Compressor settings are unchanged for this first comparison.

None of the captured tracks reaches digital full scale, which does not establish
that the microphone or physical speakers were free from distortion. The louder
half has roughly 39% of raw signal energy in 500–650 Hz, compared with 18% in the
quieter half. Offline replay through the configured compressor shows effectively
no gain reduction at its -12 dB threshold. At -18 dB, the same replay reduces the
loudest moments by up to 2.6 dB and leaves the quieter half unchanged. That
threshold change is reserved for a separate test after the ringing comparison.


## Interactive debug recording

Run `karaoke eq vocal-notch --debug` for a recorded test of the ringing cut, or
`karaoke --debug` to record the current setup. If karaoke is already running,
`karaoke --debug` records that session without restarting it. Wait for `RECORDING`,
then sing. Enter stops the recording and karaoke, and restores the session's
microphone gain. Ctrl+C, `karaoke off`, and Super+Escape also end the test. The
master speaker level stays where you set it. Keep music paused when comparing
vocal tone; the speaker recording contains all sound routed to those speakers.

The terminal prints the folder under `$XDG_CACHE_HOME/karaoke/recordings`
(normally `~/.cache/karaoke/recordings`). It contains `raw-mic.wav`,
`after-aec.wav`, `speaker-mix.wav`, recorder logs, selected settings, volume
snapshots and a one-second volume log, the relevant PipeWire nodes and links,
recorder start times, stop reason, and hashes of the command's source files.
Recordings start close together but are not sample-synchronized; align them
before comparing waveforms. Speaker-monitor audio does not measure acoustic
speaker distortion. Debug recording does not change EQ, compression, or volume
beyond the normal startup behavior of the requested karaoke command.


## Live performance EQ

While karaoke is running:

- **Super+F6:** `vocal-notch`, the normal vocal preset with the measured ringing cut.
- **Super+F7:** `megaphone`, a 450 Hz–4.5 kHz band with a 3 dB presence boost at 1.5 kHz.
- **Super+F8:** `radio`, the narrower 300 Hz–3.2 kHz preset with a 2 dB presence boost at 1.2 kHz.

Radio and megaphone retain the selected microphone's ringing cut. These are starting points for the
operator's Tally Hall / Miracle Musical performance references, not measured
reproductions of the studio effects. The normal vocal tone still needs listening
work; selecting an effect does not resolve the microphone's underlying coloration.

The shortcuts use `karaoke eq PRESET --live`, which does nothing while karaoke is
off. Ordinary `karaoke eq PRESET` and `karaoke --eq PRESET` can still start a
session. EQ-only changes update PipeWire controls in the existing graph; they do
not restart the service, reconnect audio, or change mic, master, music, or voice
volumes. Flat uses a direct branch in the same graph. The selected preset is
saved immediately, and subsequent mixer-volume updates preserve that selection.
EQ shortcuts also work during `--debug`; its volume log records the selected EQ
at each sample. Compression/reference/device changes still restart the service.


## Hollyland ringing test, 2026-12-14

Recording `20261214-185629-debug-vuo3s5qp` uses the Hollyland wireless USB mic
at 100%, speakers at 120%, and monitor at 105%, with vocal-notch EQ, silent
reference, and peak compression. A narrow peak around 1333–1345 Hz dominates
parts of the take, especially seconds 9–10. No captured samples reach digital
full scale; this does not rule out acoustic or microphone distortion.

For this exact Hollyland source, vocal-notch, radio, and megaphone now use a
1340 Hz cut at -9 dB, Q 10. C920 and uncalibrated sources retain the existing
545 Hz, -6 dB, Q 10 cut. Startup and live EQ changes select the same profile
from the physical source name. Volume, compression, and other EQ controls are
unchanged. This is a first listening comparison at the same position and levels,
not a calibration for every room or a claim that feedback is eliminated.
