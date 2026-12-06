#!/usr/bin/env python3
"""Verify native filter attenuation with virtual devices; no physical speakers are used."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import numpy as np
sys.path.insert(0, str(Path(__file__).parents[1] / 'system/lib/karaoke'))
from feedback import filter_config


def run(*args):
    return subprocess.check_output([str(a) for a in args], text=True).strip()


def nodes():
    return json.loads(run('pw-dump'))


def find_node(name):
    return next((o['id'] for o in nodes() if o['type'].endswith(':Node')
                 and o.get('info', {}).get('props', {}).get('node.name') == name), None)


def wait_node(name):
    for _ in range(50):
        found = find_node(name)
        if found is not None:
            return found
        time.sleep(.1)
    raise RuntimeError('Virtual filter node did not appear: ' + name)


module = None
output_module = None
processes = []
try:
    module = run('pactl', 'load-module', 'module-null-sink', 'sink_name=karaoke_filter_test_input',
                 'rate=48000', 'channels=1', 'channel_map=mono',
                 'sink_properties=node.description=KaraokeFilterTest priority.session=0')
    config = filter_config('karaoke_filter_test_input', 'unused', 10)
    config['capture.props'].update({'node.name': 'karaoke.test.filters', 'stream.capture.sink': True})
    config['playback.props'] = {'node.name': 'karaoke.test.output', 'media.class': 'Audio/Source', 'priority.session': 0}
    processes.append(subprocess.Popen(['pw-cli', '-m', 'load-module', 'libpipewire-module-filter-chain', json.dumps(config)],
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL))
    filter_id = wait_node('karaoke.test.filters')
    wait_node('karaoke.test.output')
    scratch = Path(__file__).parents[1] / '.scratch'
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        samples = np.arange(48000 * 10) / 48000
        signal = (.1 * np.sin(2*np.pi*1000*samples) + .1 * np.sin(2*np.pi*2400*samples)).astype('<f4')
        path = Path(directory) / 'test.f32'
        signal.tofile(path)
        processes.append(subprocess.Popen(['pw-play', '--target', 'karaoke_filter_test_input', '--rate', '48000',
                                           '--channels', '1', '--format', 'f32', '--raw', str(path)]))
        def amplitudes():
            result = subprocess.run(['pw-record', '--target', 'karaoke.test.output', '--rate', '48000',
                                             '--channels', '1', '--format', 'f32', '--raw', '--sample-count', '48000', '-'], timeout=4, capture_output=True)
            # This pw-record build returns 1 when --sample-count completes.
            assert result.returncode in (0, 1) and len(result.stdout) == 48000 * 4 and not result.stderr, (result.returncode, len(result.stdout), result.stderr)
            a = np.frombuffer(result.stdout, dtype='<f4')[12000:]
            t = np.arange(len(a)) / 48000
            return np.array([abs(np.sum(a * np.exp(-2j*np.pi*f*t))) * 2 / len(a) for f in (1000, 2400)])
        before = amplitudes()
        assert np.all(before > .05), before
        run('pw-cli', 'set-param', filter_id, 'Props', json.dumps({'params': ['notch0:Freq', 2400.0, 'notch0:Gain', -18.0]}))
        after = amplitudes()
        attenuation = 20*np.log10(after / before)
        assert abs(attenuation[0]) < 1, attenuation
        assert attenuation[1] < -15, attenuation
        print('PASS: 1000 Hz change %.2f dB; 2400 Hz attenuation %.2f dB' % tuple(attenuation))
        # Exercise the actual guard and PulseAudio mute against a virtual output.
        output_module = run('pactl', 'load-module', 'module-null-sink', 'sink_name=karaoke_guard_test_output',
                            'sink_properties=node.description=KaraokeGuardTest priority.session=0')
        loopback = subprocess.Popen(['pw-loopback', '--capture', 'karaoke.test.output',
                                     '--playback', 'karaoke_guard_test_output', '--latency', '10',
                                     '--playback-props', '{ node.name = "karaoke.test.guard-monitor" }'])
        processes.append(loopback)
        wait_node('karaoke.test.guard-monitor')
        streams = json.loads(run('pactl', '-f', 'json', 'list', 'sink-inputs'))
        monitor = next(s for s in streams if s.get('properties', {}).get('node.name') == 'karaoke.test.guard-monitor')
        guard_state = Path(directory) / 'guard.json'
        guard = subprocess.Popen([sys.executable, str(Path(__file__).parents[1] / 'system/lib/karaoke/feedback.py'),
                                  '--source', 'karaoke.test.output', '--filter', str(filter_id),
                                  '--monitor', str(monitor['index']), '--monitor-pid', str(loopback.pid),
                                  '--state', str(guard_state)])
        processes.append(guard)
        for _ in range(40):
            if guard_state.exists():
                break
            time.sleep(.05)
        assert guard_state.exists(), 'Guard did not become ready.'
        # Stop the mixed test signal, clear the test cut, then inject a loud ring.
        processes[1].terminate()
        processes[1].wait(timeout=2)
        run('pw-cli', 'set-param', filter_id, 'Props', json.dumps({'params': ['notch0:Gain', 0.0]}))
        loud_path = Path(directory) / 'ring.f32'
        (.8*np.sin(2*np.pi*2400*np.arange(48000)/48000)).astype('<f4').tofile(loud_path)
        processes.append(subprocess.Popen(['pw-play', '--target', 'karaoke_filter_test_input', '--rate', '48000',
                                           '--channels', '1', '--format', 'f32', '--raw', str(loud_path)]))
        assert guard.wait(timeout=3) == 2
        streams = json.loads(run('pactl', '-f', 'json', 'list', 'sink-inputs'))
        monitor = next(s for s in streams if s['index'] == monitor['index'])
        assert monitor['mute'], 'Guard failed to mute its output.'
        assert json.loads(guard_state.read_text())['status'] == 'stopped'
        print('PASS: feedback guard muted the virtual monitor and latched its stopped state.')

finally:
    for process in reversed(processes):
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if output_module is not None:
        run('pactl', 'unload-module', output_module)
    if module is not None:
        run('pactl', 'unload-module', module)
