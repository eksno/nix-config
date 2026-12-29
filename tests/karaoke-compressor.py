#!/usr/bin/env python3
"""Offline DSP check: python3 tests/karaoke-compressor.py /path/to/sc4m_1916.so.

Uses generated samples; never connects to speakers or a microphone.
"""
import ctypes as c
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / 'system/lib/karaoke'))
from karaoke import compressor_controls

class Descriptor(c.Structure):
    pass

handle = c.c_void_p
pointer = c.POINTER(c.c_float)
instantiate = c.CFUNCTYPE(handle, c.POINTER(Descriptor), c.c_ulong)
connect = c.CFUNCTYPE(None, handle, c.c_ulong, pointer)
process = c.CFUNCTYPE(None, handle, c.c_ulong)
action = c.CFUNCTYPE(None, handle)
Descriptor._fields_ = [
    ('id', c.c_ulong), ('label', c.c_char_p), ('properties', c.c_int),
    ('name', c.c_char_p), ('maker', c.c_char_p), ('copyright', c.c_char_p),
    ('port_count', c.c_ulong), ('port_flags', c.POINTER(c.c_int)),
    ('port_names', c.POINTER(c.c_char_p)), ('hints', c.c_void_p),
    ('implementation', c.c_void_p), ('instantiate', instantiate), ('connect', connect),
    ('activate', action), ('run', process), ('run_adding', c.c_void_p),
    ('set_adding_gain', c.c_void_p), ('deactivate', action), ('cleanup', action),
]
library = c.CDLL(sys.argv[1])
library.ladspa_descriptor.argtypes = [c.c_ulong]
library.ladspa_descriptor.restype = c.POINTER(Descriptor)
descriptor_pointer = library.ladspa_descriptor(0)
descriptor = descriptor_pointer.contents
assert descriptor.label == b'sc4m'
instance = descriptor.instantiate(descriptor_pointer, 48000)
assert instance
controls = compressor_controls()
buffers = {}
for i in range(descriptor.port_count):
    name = descriptor.port_names[i].decode()
    if descriptor.port_flags[i] & 8:  # LADSPA_PORT_AUDIO
        buffers[name] = (c.c_float * 480)()
    else:
        buffers[name] = (c.c_float * 1)(controls.get(name, 0))
    descriptor.connect(instance, i, buffers[name])
assert set(controls).issubset(buffers)
if descriptor.activate:
    descriptor.activate(instance)
try:
    for amplitude, label in [(0.03, 'quiet'), (0.8, 'loud'), (0.03, 'quiet after loud')]:
        input_energy = output_energy = 0.0
        for block in range(200):
            for i in range(480):
                buffers['Input'][i] = amplitude * math.sin(2 * math.pi * 220 * (480 * block + i) / 48000)
            descriptor.run(instance, 480)
            for original, processed in zip(buffers['Input'], buffers['Output']):
                assert math.isfinite(processed)
                # Allow <0.001 dB for the plugin's dB lookup approximation.
                assert abs(processed) <= abs(original) * 1.0001 + 1e-7, ('Compressor boosted a sample', original, processed, processed/original)
                if block >= 150:
                    input_energy += original * original
                    output_energy += processed * processed
        reduction = 10 * math.log10(output_energy / input_energy)
        if amplitude < 0.1:
            assert abs(reduction) < 0.1, (label, reduction)
        else:
            assert -9 < reduction < -4, (label, reduction)
        print(f'{label}: {reduction:.2f} dB gain; no sample boosted')
finally:
    if descriptor.deactivate:
        descriptor.deactivate(instance)
    descriptor.cleanup(instance)
