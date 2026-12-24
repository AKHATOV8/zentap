"""Звук удалённого компьютера: 48 кГц, стерео, float32, сначала левый канал, потом правый.

На Mac только играет (захват идёт вместе с экраном в screen_mac). На Windows и играет, и снимает звук системы.
"""
import sys

AV = soundcard = None
if sys.platform == "darwin":
    try:
        import AVFoundation as AV
    except ImportError:
        pass
elif sys.platform == "win32":
    try:
        import ctypes
        import queue
        import threading

        import numpy
        import soundcard
    except ImportError:
        soundcard = None

available = bool(AV or soundcard)  # можно ли играть звук в окне управления
can_capture = bool(soundcard)  # можно ли снимать звук этого компьютера (на Mac это делает screen_mac)
RATE, FRAMES = 48000, 960


class MacPlayer:
    def __init__(self):
        self.engine, self.player = AV.AVAudioEngine.alloc().init(), AV.AVAudioPlayerNode.alloc().init()
        self.format = AV.AVAudioFormat.alloc().initStandardFormatWithSampleRate_channels_(RATE, 2)
        self.engine.attachNode_(self.player)
        self.engine.connect_to_format_(self.player, self.engine.mainMixerNode(), self.format)
        self.engine.startAndReturnError_(None)
        self.player.play()
        self.queued = 0  # сколько кусков ждёт очереди в динамике

    def play(self, data):
        frames = len(data) // 8
        # Очередь длиннее трети секунды — сеть прислала пачку разом: лишнее пропускаем, чтобы звук не отставал
        if not frames or self.queued >= 15:
            return
        buffer = AV.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self.format, frames)
        buffer.setFrameLength_(frames)
        channels = buffer.floatChannelData()
        for channel in (0, 1):
            channels[channel].as_buffer(frames)[:] = data[channel * frames * 4 : (channel + 1) * frames * 4]
        self.queued += 1
        self.player.scheduleBuffer_completionHandler_(buffer, self._played)

    def _played(self):
        self.queued -= 1

    def close(self):
        self.player.stop()
        self.engine.stop()


def _in_thread(work):
    """Запускает работу со звуком Windows в своём потоке: звуковой системе нужна подготовка в каждом потоке."""
    def run():
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        try:
            work()
        finally:
            ctypes.windll.ole32.CoUninitialize()

    threading.Thread(target=run, daemon=True).start()


class WinPlayer:
    def __init__(self):
        self.queue = queue.Queue(15)  # длиннее трети секунды не копим, чтобы звук не отставал
        _in_thread(self._run)

    def _run(self):
        with soundcard.default_speaker().player(RATE, channels=2) as player:
            while (data := self.queue.get()) is not None:
                player.play(numpy.frombuffer(data, "float32").reshape(2, -1).T)

    def play(self, data):
        if not data or len(data) % 8:
            return
        try:
            self.queue.put_nowait(data)
        except queue.Full:
            pass

    def close(self):
        while True:  # освобождаем место и просим поток закончить
            try:
                self.queue.put_nowait(None)
                return
            except queue.Full:
                try:
                    self.queue.get_nowait()
                except queue.Empty:
                    pass


class Capture:
    """Снимает то, что играет Windows, и отдаёт кусками по 960 отсчётов в on_audio."""

    def __init__(self, on_audio):
        self.on_audio, self.running = on_audio, True
        _in_thread(self._run)

    def _run(self):
        speaker = soundcard.default_speaker()
        source = soundcard.get_microphone(speaker.id, include_loopback=True)
        with source.recorder(RATE, channels=2, blocksize=FRAMES) as recorder:
            while self.running:
                self.on_audio(recorder.record(FRAMES).T.tobytes())

    def close(self):
        self.running = False


Player = MacPlayer if AV else WinPlayer
