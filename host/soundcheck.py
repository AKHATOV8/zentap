"""Проверка звука на Windows: формат кусков обязателен, сами устройства — если они есть на этом компьютере."""
import time

import numpy

import sound

assert sound.available and sound.can_capture
left, right = numpy.arange(960, dtype="float32"), -numpy.arange(960, dtype="float32")
chunk = numpy.stack([left, right], axis=1).T.tobytes()  # так кусок собирает Capture
assert len(chunk) == 7680 and chunk[:3840] == left.tobytes() and chunk[3840:] == right.tobytes()
back = numpy.frombuffer(chunk, "float32").reshape(2, -1).T  # так его разбирает WinPlayer
assert back.shape == (960, 2) and (back[:, 0] == left).all() and (back[:, 1] == right).all()
print("format ok")

import soundcard

try:
    print("speaker:", soundcard.default_speaker().name)
except Exception as error:
    print("no sound device here, devices not checked:", repr(error))
    raise SystemExit
got = []
capture = sound.Capture(got.append)
player = sound.Player()
tone = (0.02 * numpy.sin(numpy.arange(960) * 2 * numpy.pi * 440 / 48000)).astype("float32")
for _ in range(50):
    player.play(numpy.stack([tone, tone]).tobytes())
    time.sleep(0.02)
capture.close()
player.close()
time.sleep(0.5)
peak = max((float(numpy.abs(numpy.frombuffer(c, "float32")).max()) for c in got), default=0)
print("chunks:", len(got), "sizes:", {len(c) for c in got}, "peak:", peak)
assert got and {len(c) for c in got} == {7680}
