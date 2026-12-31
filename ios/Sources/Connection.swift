import CryptoKit
import UIKit

/// Связь с компьютером: принимает кадры и положение курсора, отправляет команды.
@Observable
final class Connection {
    enum State: Equatable {
        case connecting
        /// Компьютер ждёт, пока хозяин разрешит это устройство.
        case waiting
        case connected
        case failed(String)
    }

    private(set) var state = State.connecting
    private(set) var frame: UIImage?
    @ObservationIgnored private let canvas = Canvas()
    /// Положение курсора в долях экрана, 0…1.
    private(set) var cursor = CGPoint(x: 0.5, y: 0.5)
    /// Компьютер показывает экран, но система не даёт ему выполнять нажатия.
    private(set) var inputBlocked = false
    /// Хозяин компьютера включил «только просмотр»: нажатия не выполняются.
    private(set) var viewOnly = false
    /// Хозяин компьютера сейчас сам работает мышью: наши нажатия ждут, он главнее.
    private(set) var ownerBusy = false
    /// Переписка с хозяином компьютера.
    private(set) var chat: [ChatLine] = []
    /// Только что пришедшее сообщение хозяина: показываем поверх экрана.
    private(set) var incoming: String?

    struct ChatLine: Identifiable {
        let id = UUID()
        let mine: Bool
        let text: String
    }

    /// Слушаем ли звук компьютера.
    private(set) var soundOn = false
    @ObservationIgnored private let sound = Sound()
    /// Новое устройство просит доступ к компьютеру, и он спрашивает нас.
    private(set) var request: AccessRequest?
    /// Хозяин отказал: пробовать снова без его ведома нельзя.
    @ObservationIgnored private var denied = false
    /// Хозяин сам отключил нас посреди работы.
    @ObservationIgnored private var dismissed = false
    /// Пароль не подошёл: повторять нельзя — после пяти неверных входов компьютер закрывает вход.
    @ObservationIgnored private var refused = false

    struct AccessRequest: Equatable {
        let ask: String
        let name: String
    }

    /// Имена файлов, скопированных на компьютере: их можно забрать на телефон.
    private(set) var remoteFiles: [String] = []
    /// Что происходит с файлами, словами для человека.
    private(set) var note: String?
    @ObservationIgnored private var download: (file: FileHandle, name: String, left: Int)?
    /// Состояние буфера обмена телефона, которое компьютер уже знает.
    @ObservationIgnored private var sharedClipboard = UIPasteboard.general.changeCount
    private static let chunk = 96 * 1024

    /// Случайное имя этого телефона: по нему компьютер узнаёт устройство, которое уже впускал.
    private static let device: String = {
        if let saved = UserDefaults.standard.string(forKey: "device") { return saved }
        let new = UUID().uuidString
        UserDefaults.standard.set(new, forKey: "device")
        return new
    }()

    static let deniedText = "Хозяин компьютера не разрешил подключение."
    static let kickedText = "Хозяин компьютера отключил вас."

    @ObservationIgnored private var socket: URLSessionWebSocketTask?
    /// Компьютер не ответил на подключение вовремя.
    @ObservationIgnored private var timedOut = false
    /// По этому адресу наш компьютер не ответил вовсе.
    @ObservationIgnored private var unreached = false

    /// Держит связь, пока задачу не отменят; после обрыва подключается снова.
    func run(_ pairing: Pairing) async {
        denied = false
        refused = false
        var pairing = pairing
        while !Task.isCancelled && !denied && !refused {
            let first = state == .connecting
            // Без Wi-Fi домашний адрес недоступен, а у вошедшего через интернет его и нет: сразу ищем дорогу
            let lost = pairing.address == Pairing.away || (Finder.isHome(pairing.address) && Finder.homeAddresses().isEmpty)
            if !lost { await connect(pairing) }
            if lost || (unreached && Finder.isHome(pairing.address)), !Task.isCancelled {
                if first { state = .connecting }  // ещё ищем, об ошибке говорить рано
                // Компьютеру достался другой адрес или мы не дома: ищем его по сертификату, вход и пароль остаются прежними
                switch await Internet.route(to: Pairing.permanentID(pairing.fingerprint)) {
                case .home(let address, let fingerprint) where fingerprint == pairing.fingerprint && address != pairing.address:
                    if !Task.isCancelled, let moved = pairing.moved(to: address) {
                        pairing = moved
                        moved.save()
                        continue
                    }
                case .far(let road):
                    if !Task.isCancelled, let there = pairing.moved(to: Pairing.away, port: road.port) { await connect(there) }
                    road.close()
                case nil where !Task.isCancelled:
                    state = .failed(Self.noAnswerText)
                default: break
                }
            }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    private func connect(_ pairing: Pairing) async {
        if frame == nil, case .failed = state {} else { state = .connecting }
        let session = URLSession(configuration: .ephemeral, delegate: PinnedCertificate(pairing.fingerprint), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: pairing.socketURL)
        request.setValue("Bearer \(pairing.token)", forHTTPHeaderField: "Authorization")
        request.setValue(Self.device, forHTTPHeaderField: "X-Device")
        request.setValue("1", forHTTPHeaderField: "X-Patch")  // умеем вклеивать кусочки экрана
        request.setValue(UIDevice.current.name.addingPercentEncoding(withAllowedCharacters: .alphanumerics), forHTTPHeaderField: "X-Name")
        let socket = session.webSocketTask(with: request)
        socket.maximumMessageSize = 16 << 20
        self.socket = socket
        inputBlocked = false
        viewOnly = false
        ownerBusy = false
        dismissed = false
        self.request = nil
        remoteFiles = []
        stopSound()  // после переподключения компьютер звук не шлёт, пока не попросим снова
        socket.resume()
        timedOut = false
        // Из мобильной сети адрес в Wi-Fi недоступен, и без этого iOS ждёт ответа целую минуту
        let watchdog = Task {
            try await Task.sleep(for: .seconds(Finder.isHome(pairing.address) ? 4 : 8))
            guard socket.response == nil else { return }
            timedOut = true
            socket.cancel()
        }
        defer { watchdog.cancel() }

        await withTaskCancellationHandler {
            do {
                while true {
                    try await receive(socket.receive())
                }
            } catch {
                self.socket = nil
                stopSound()
                frame = nil
                self.request = nil
                try? download?.file.close()
                download = nil
                denied = dismissed || socket.closeCode.rawValue == 4003 || socket.closeReason == Data("denied".utf8)
                unreached = socket.response == nil
                refused = (socket.response as? HTTPURLResponse)?.statusCode == 401
                let kicked = dismissed || (denied && state == .connected)  // уже управляли — значит, хозяин отключил сам
                if !Task.isCancelled { state = .failed(timedOut ? Self.noAnswerText : kicked ? Self.kickedText : Self.explain(error, socket, denied: denied)) }
            }
        } onCancel: {
            socket.cancel(with: .goingAway, reason: nil)
        }
    }

    private func receive(_ message: URLSessionWebSocketTask.Message) async {
        if case .string("\"wait\"") = message {
            state = .waiting
            return
        }
        state = .connected
        switch message {
        case .string("\"no-input\""):
            inputBlocked = true
        case .string("\"input-ok\""):
            inputBlocked = false
        case .string("\"bye\""):
            dismissed = true
        case .string("\"owner\""):
            ownerBusy = true
        case .string("\"free\""):
            ownerBusy = false
        case .string("\"view-only\""):
            viewOnly = true
        case .string("\"no-audio\""):
            stopSound()
            note = "Этот компьютер пока не умеет передавать звук."
        case .string(let text):
            if let point = try? JSONDecoder().decode([Double].self, from: Data(text.utf8)), point.count == 2 {
                cursor = CGPoint(x: point[0], y: point[1])
            } else if let object = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any] {
                hear(object)
            }
        case .data(let data) where data.first == 0x41:  // "A" — кусок звука; кадр экрана начинается с 0xFF
            if soundOn { sound.play(data.dropFirst()) }
        case .data(let data) where data.first == 0x50:  // "P" — изменившийся кусочек экрана
            if let base = frame, let image = await canvas.paste(data, over: base) { frame = image }
            send(["t": "ready"])
        case .data(let data):
            if let image = await UIImage(data: data)?.byPreparingForDisplay() { frame = image }
            send(["t": "ready"])
        @unknown default:
            break
        }
    }

    /// Включает и выключает звук компьютера на телефоне.
    func setSound(_ on: Bool) {
        guard on != soundOn else { return }
        soundOn = on
        if on { sound.start() } else { sound.stop() }
        send(["t": "audio", "on": on])
    }

    private func stopSound() {
        guard soundOn else { return }
        soundOn = false
        sound.stop()
    }

    func send(_ command: [String: Any]) {
        guard let socket, let data = try? JSONSerialization.data(withJSONObject: command) else { return }
        // Ошибку отправки обработает receive(): он завершится вместе с соединением.
        socket.send(.string(String(decoding: data, as: UTF8.self))) { _ in }
    }

    private func hear(_ message: [String: Any]) {
        if let asked = message["ask"] {
            // пустой вопрос — его уже решили в другом месте
            request = (asked as? String).map { AccessRequest(ask: $0, name: message["name"] as? String ?? "") }
        } else if let text = message["chat"] as? String {
            chat.append(ChatLine(mine: false, text: text))
            incoming = text
        } else if let text = message["clip"] as? String {
            // Скопированное на компьютере сразу лежит в буфере телефона: запись система не спрашивает
            UIPasteboard.general.string = text
            sharedClipboard = UIPasteboard.general.changeCount
        } else if let files = message["files"] as? [String] {
            remoteFiles = files
        } else if let saved = message["saved"] as? String {
            note = "«\(saved)» сохранён на компьютере: Загрузки → ZenTap"
        } else if let file = message["file"] as? [String: Any], let name = file["name"] as? String, let size = file["size"] as? Int {
            startDownload(name, size)
        } else if let data = (message["data"] as? String).flatMap({ Data(base64Encoded: $0) }), var current = download {
            try? current.file.write(contentsOf: data)
            current.left -= data.count
            download = current
            finishDownloadIfComplete()
        }
    }

    /// Файлы с компьютера кладутся в папку приложения: она видна в «Файлах» → «На iPhone» → ZenTap.
    private func startDownload(_ name: String, _ size: Int) {
        try? download?.file.close()
        let folder = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let clean = (name as NSString).lastPathComponent
        var target = folder.appendingPathComponent(clean)
        var copy = 2
        while FileManager.default.fileExists(atPath: target.path) {
            let base = (clean as NSString).deletingPathExtension, ext = (clean as NSString).pathExtension
            target = folder.appendingPathComponent("\(base) (\(copy))" + (ext.isEmpty ? "" : ".\(ext)"))
            copy += 1
        }
        FileManager.default.createFile(atPath: target.path, contents: nil)
        guard let file = try? FileHandle(forWritingTo: target) else {
            note = "Не удалось сохранить «\(clean)»."
            return
        }
        download = (file, target.lastPathComponent, size)
        note = "Получаю «\(target.lastPathComponent)»…"
        finishDownloadIfComplete()
    }

    private func finishDownloadIfComplete() {
        guard let current = download, current.left <= 0 else { return }
        try? current.file.close()
        download = nil
        note = "«\(current.name)» сохранён: Файлы → На iPhone → ZenTap"
    }

    /// Просит компьютер прислать скопированные на нём файлы.
    func fetchFiles() {
        send(["t": "fetch"])
    }

    /// Отправляет файл на компьютер частями; ход виден в note.
    func upload(_ url: URL) async {
        guard let socket else { return }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let name = url.lastPathComponent
        guard let file = try? FileHandle(forReadingFrom: url),
              let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize else {
            note = "Не удалось прочитать «\(name)»."
            return
        }
        defer { try? file.close() }
        func text(_ object: [String: Any]) -> URLSessionWebSocketTask.Message {
            .string(String(decoding: (try? JSONSerialization.data(withJSONObject: object)) ?? Data(), as: UTF8.self))
        }
        do {
            try await socket.send(text(["t": "file", "name": name, "size": size]))
            var sent = 0
            while sent < size, let part = try file.read(upToCount: min(Self.chunk, size - sent)), !part.isEmpty {
                try await socket.send(text(["t": "data", "d": part.base64EncodedString()]))
                sent += part.count
                note = "Отправляю «\(name)»: \(sent * 100 / max(size, 1))%"
            }
        } catch {
            note = "Не удалось отправить «\(name)»: связь прервалась."
        }
    }

    /// «Вставить» на компьютере. Если на телефоне скопировали что-то новое, сначала передаёт это компьютеру.
    func paste() {
        let board = UIPasteboard.general
        // Счётчик изменений и наличие текста читаются сразу и без вопроса системы
        guard board.changeCount != sharedClipboard, board.hasStrings else {
            key("paste")
            return
        }
        sharedClipboard = board.changeCount
        Task {
            // Сам текст система может отдавать долго (в том числе пока человек отвечает на её вопрос о вставке),
            // поэтому читаем его в фоне: на главном потоке это замораживало всё приложение
            let text = await Task.detached { UIPasteboard.general.string }.value
            if let text {
                send(["t": "clip", "s": text])
            }
            key("paste")
        }
    }

    /// Сообщение хозяину компьютера.
    func say(_ text: String) {
        let text = String(text.trimmingCharacters(in: .whitespacesAndNewlines).prefix(500))
        guard !text.isEmpty, state == .connected else { return }
        chat.append(ChatLine(mine: true, text: text))
        send(["t": "chat", "s": text])
    }

    func clearIncoming() {
        incoming = nil
    }

    func clearNote() {
        note = nil
    }

    /// Ответ хозяина на вопрос компьютера, пускать ли новое устройство.
    func answer(_ allow: Bool) {
        guard let id = request?.ask else { return }  // вопрос уже сняли
        send(["t": "answer", "id": id, "ok": allow])
        request = nil
    }

    func key(_ name: String) {
        send(["t": "key", "k": name])
    }

    private static func explain(_ error: Error, _ socket: URLSessionWebSocketTask, denied: Bool) -> String {
        if denied {
            return deniedText
        }
        if (socket.response as? HTTPURLResponse)?.statusCode == 401 {
            return "Неверный пароль. Проверьте пароль в окне ZenTap на компьютере и войдите заново."
        }
        if (socket.response as? HTTPURLResponse)?.statusCode == 429 {
            return "Слишком много неверных попыток. Компьютер на время закрыл вход: попробуйте позже."
        }
        if socket.closeCode == .internalServerError {
            return "Компьютер не смог показать экран. Возможно, он спит или заблокирован, либо ZenTap на нём не разрешена «Запись экрана»."
        }
        if (error as? URLError)?.code == .cancelled {
            return "Это не тот компьютер, с которым вы связывались. Войдите заново."
        }
        return noAnswerText
    }

    static let noAnswerText = "Компьютер не отвечает. Проверьте, что ZenTap на нём запущен и что интернет есть и там, и на телефоне."
}

/// Доверяет только тому сертификату, отпечаток которого был в QR-коде.
private nonisolated final class PinnedCertificate: NSObject, URLSessionDelegate {
    private let fingerprint: String

    init(_ fingerprint: String) {
        self.fingerprint = fingerprint
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge) async
        -> (URLSession.AuthChallengeDisposition, URLCredential?) {
        guard let trust = challenge.protectionSpace.serverTrust,
              let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let leaf = chain.first else {
            return (.cancelAuthenticationChallenge, nil)
        }
        return sha256Hex(leaf) == fingerprint ? (.useCredential, URLCredential(trust: trust)) : (.cancelAuthenticationChallenge, nil)
    }
}
