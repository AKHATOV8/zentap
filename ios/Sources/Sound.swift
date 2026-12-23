import AVFoundation

/// Играет звук компьютера. Куски приходят несжатыми: 48 кГц, стерео, float32, сначала весь левый канал, потом весь правый.
final class Sound {
    private let engine = AVAudioEngine()
    private let player = AVAudioPlayerNode()
    private let format = AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 2)!
    /// Сколько кусков ждёт своей очереди в динамике.
    private var queued = 0

    init() {
        engine.attach(player)
        engine.connect(player, to: engine.mainMixerNode, format: format)
    }

    func start() {
        // .playback: звук слышно и при выключенном звонке, как в видео
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        try? AVAudioSession.sharedInstance().setActive(true)
        try? engine.start()
        player.play()
    }

    func stop() {
        player.stop()
        engine.stop()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    func play(_ data: Data) {
        let frames = data.count / 8
        // Очередь длиннее трети секунды значит, что сеть прислала пачку разом: лишнее пропускаем, чтобы звук не отставал от картинки
        guard engine.isRunning, frames > 0, queued < 15,
              let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(frames)),
              let channels = buffer.floatChannelData else { return }
        buffer.frameLength = AVAudioFrameCount(frames)
        data.withUnsafeBytes { raw in
            guard let start = raw.baseAddress else { return }
            memcpy(channels[0], start, frames * 4)
            memcpy(channels[1], start + frames * 4, frames * 4)
        }
        queued += 1
        player.scheduleBuffer(buffer) { [weak self] in
            Task { @MainActor in self?.queued -= 1 }
        }
    }
}
