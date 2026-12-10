"""Terminal-controlled recording with audio-specific diagnostic snapshots."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time


def command(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f'{args[0]} failed')
    return result.stdout


def levels(state):
    result = {}
    for kind, names in (("sources", {state["source"], "karaoke.microphone"}),
                        ("sinks", {state["sink"]}), ("sink-inputs", {"karaoke.monitor"})):
        devices = json.loads(command('pactl', '-f', 'json', 'list', kind))
        result[kind] = []
        for device in devices:
            name = device.get('properties', {}).get('node.name', device.get('name'))
            if name in names:
                result[kind].append({"name": name, **{key: device.get(key) for key in
                    ('index', 'volume', 'mute', 'channel_map', 'sample_specification',
                     'active_port', 'sink', 'source')}})
    return result


def audio_graph(state):
    graph = json.loads(command('pw-dump'))
    names = {state['source'], state['sink']}
    nodes = [entry for entry in graph if entry['type'].endswith(':Node') and
             (entry.get('info', {}).get('props', {}).get('node.name') in names or
              entry.get('info', {}).get('props', {}).get('node.name', '').startswith('karaoke.'))]
    ids = {entry['id'] for entry in nodes}
    links = [entry for entry in graph if entry['type'].endswith(':Link') and
             entry.get('info', {}).get('input-node-id') in ids and
             entry.get('info', {}).get('output-node-id') in ids]
    return nodes + links


def record_debug(state_path):
    state = json.loads(state_path.read_text())
    cache = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache')))
    parent = cache / 'karaoke/recordings'
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-debug-')
    root = Path(tempfile.mkdtemp(prefix=stamp, dir=parent))
    started = time.monotonic()
    processes = []
    stop_sampling = threading.Event()
    sampler = None
    metadata = {'started_at': datetime.datetime.now().astimezone().isoformat(),
                'settings': state, 'recorders': [], 'stop_reason': 'error',
                'code_sha256': {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
                                for name in ('karaoke.py', 'karaoke_debug.py')}}

    def interrupted(_signum, _frame):
        raise KeyboardInterrupt

    old_handlers = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGHUP)}

    def write_json(name, value):
        (root / name).write_text(json.dumps(value, indent=2))

    def sample_levels():
        with (root / 'levels.jsonl').open('w') as output:
            while not stop_sampling.is_set():
                event = {'seconds': round(time.monotonic() - started, 3)}
                try:
                    event['levels'] = levels(state)
                    event['settings'] = json.loads(state_path.read_text())
                except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
                    event['error'] = str(error)
                output.write(json.dumps(event) + '\n')
                output.flush()
                stop_sampling.wait(1)

    try:
        write_json('settings.json', state)
        initial = levels(state)
        write_json('levels-start.json', initial)
        write_json('graph-start.json', audio_graph(state))
        microphone = next(d for d in initial['sources'] if d['name'] == state['source'])
        channels = len(microphone['volume'])
        for name, target, count, speaker in (
                ('raw-mic.wav', state['source'], channels, False),
                ('after-aec.wav', 'karaoke.microphone', 1, False),
                ('speaker-mix.wav', state['sink'], 2, True)):
            with (root / (name + '.log')).open('w') as log:
                process = subprocess.Popen(['pw-record', '--target', target, '--rate', '48000',
                    '--channels', str(count), '--format', 'f32', '--properties', json.dumps({
                        'node.dont-fallback': True, 'node.dont-reconnect': True,
                        'stream.capture.sink': speaker}), str(root / name)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
            processes.append(process)
            metadata['recorders'].append({'file': name, 'target': target, 'channels': count,
                'started_seconds': round(time.monotonic() - started, 3)})
        time.sleep(.2)
        if any(process.poll() is not None for process in processes):
            raise RuntimeError(f'Recorder failed to start; see logs in {root}')
        sampler = threading.Thread(target=sample_levels, daemon=True)
        sampler.start()
        print('RECORDING: sing normally, then louder. Press Enter to stop karaoke and save. '
              'Ctrl+C or Super+Escape also stops the test.', flush=True)
        print(f'Recording folder: {root}', flush=True)
        with selectors.DefaultSelector() as selector:
            selector.register(sys.stdin, selectors.EVENT_READ)
            while True:
                if selector.select(.2):
                    line = sys.stdin.readline()
                    metadata['stop_reason'] = 'enter' if line else 'terminal-closed'
                    break
                if not state_path.exists():
                    metadata['stop_reason'] = 'karaoke-stopped'
                    break
                if any(process.poll() is not None for process in processes):
                    raise RuntimeError(f'A recorder stopped; see logs in {root}')
    except KeyboardInterrupt:
        metadata['stop_reason'] = 'interrupted'
        print()
    except Exception as error:
        metadata['error'] = str(error)
        raise
    finally:
        metadata['stopped_seconds'] = round(time.monotonic() - started, 3)
        stop_sampling.set()
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        # Stop playback promptly; slow diagnostic reads must not delay Enter.
        stopped = subprocess.run(['systemctl', '--user', 'stop', 'karaoke.service'],
                                 capture_output=True, text=True, timeout=25)
        stop_failed = False
        if stopped.returncode:
            status = subprocess.run(['systemctl', '--user', 'is-active', 'karaoke.service'],
                                    capture_output=True, text=True, timeout=5).stdout.strip()
            stop_failed = status not in ('inactive', 'failed', 'unknown')
            if stop_failed:
                metadata['stop_error'] = stopped.stderr.strip()
        if sampler:
            sampler.join(timeout=6)
        for name, collect in (('levels-after-stop.json', levels), ('graph-after-stop.json', audio_graph)):
            try:
                write_json(name, collect(state))
            except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
                metadata[name + '-error'] = str(error)
        try:
            (root / 'service.log').write_text(command('journalctl', '--user', '-u', 'karaoke.service',
                '--since', metadata['started_at'], '--no-pager', '--output=short-iso'))
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            metadata['service_log_error'] = str(error)
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
        metadata['recorders_exit_codes'] = [process.returncode for process in processes]
        write_json('recording.json', metadata)
        print(f'Saved debug recording: {root}', flush=True)
        if stop_failed:
            raise RuntimeError('Karaoke did not stop. Run systemctl --user stop karaoke.service.')
