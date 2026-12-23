"""Играет звук удалённого компьютера в окне управления: 48 кГц, стерео, float32, сначала левый канал, потом правый."""
try:
    import AVFoundation as AV
except ImportError:  # shortcut: звук играет только на Mac; для Windows нужен вывод через WASAPI
    AV = None

available = AV is not None


class Player:
    def __init__(self):
        self.engine, self.player = AV.AVAudioEngine.alloc().init(), AV.AVAudioPlayerNode.alloc().init()
        self.format = AV.AVAudioFormat.alloc().initStandardFormatWithSampleRate_channels_(48000, 2)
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
