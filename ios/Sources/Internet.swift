import CryptoKit
import Foundation
import Network
import os
import Security

/// Прямая связь с компьютером через интернет. Порядок и шифрование те же, что в host/far.py:
/// адреса передаются зашифрованными через публичные доски, дальше телефон и компьютер соединяются напрямую.
nonisolated enum Internet {
    static let boards: [(String, UInt16)] = [("broker.emqx.io", 8883), ("broker.hivemq.com", 8883), ("test.mosquitto.org", 8883)]
    static let stun: [(String, String)] = [("stun.miwifi.com", "3478"), ("stun.cloudflare.com", "3478"), ("stun.chat.bilibili.com", "3478"), ("stun.l.google.com", "19302")]

    /// Дорога к компьютеру: пока жива, он отвечает на 127.0.0.1:port.
    struct Road: Sendable {
        let port: Int
        let fingerprint: String
        let close: @Sendable () -> Void
    }

    enum Route: Sendable {
        case home(address: String, fingerprint: String)
        case far(Road)
    }

    /// Ищет компьютер сразу дома и через интернет: кто ответит первым, той дорогой и идём.
    static func route(to id: Int) async -> Route? {
        await withTaskGroup(of: Route?.self) { group in
            group.addTask {
                for _ in 0..<2 where !Task.isCancelled {  // спящий Wi-Fi и вопрос системы о локальной сети съедают первый обход
                    if let found = await Finder.find({ Pairing.permanentID($0) == id }) {
                        return .home(address: found.address, fingerprint: found.fingerprint)
                    }
                }
                return nil
            }
            group.addTask {
                // дома компьютер находится за доли секунды; даём этому время, чтобы не выходить в интернет зря
                if !Finder.homeAddresses().isEmpty { try? await Task.sleep(for: .seconds(1.5)) }
                return await reach(id).map(Route.far)
            }
            var best: Route?
            for await route in group {
                guard let route else { continue }
                if best == nil {
                    best = route
                    group.cancelAll()
                } else if case .far(let road) = route {
                    road.close()  // опоздала
                }
            }
            return best
        }
    }

    static func topic(_ id: Int) -> String {
        "zentap/1/" + SHA256.hash(data: Data("zentap-id:\(id)".utf8)).map { String(format: "%02x", $0) }.joined().prefix(32)
    }

    /// Находит компьютер по постоянному ID; nil — не отозвался или сеть не пустила.
    static func reach(_ id: Int, wait: TimeInterval = 20) async -> Road? {
        let end = Date.now.addingTimeInterval(wait)
        let room = (0..<16).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
        let mine = P256.KeyAgreement.PrivateKey()
        let board = Board(topic: "zentap/1/" + room)
        defer { board.close() }
        guard let door = Door() else { return nil }
        defer { door.close() }  // сокет закрывается до QUIC: тот занимает тот же порт
        async let outside = door.addresses()

        // Знакомство: компьютер отвечает сертификатом, подписью и зашифрованными адресами
        let hello: [String: String] = ["r": room, "k": mine.publicKey.x963Representation.base64EncodedString()]
        var answer: (key: SymmetricKey, targets: [Door.Address], fingerprint: String)?
        while answer == nil {
            guard Date.now < end, !Task.isCancelled else { return nil }
            board.put(topic(id), hello)
            for _ in 0..<15 where answer == nil {
                try? await Task.sleep(for: .milliseconds(100))
                for note in board.take() where answer == nil { answer = check(note, id, room, mine) }
            }
        }
        guard let answer else { return nil }
        guard let sealed = seal(await outside, answer.key) else { return nil }
        board.put(topic(id), ["r": room, "e": sealed])

        // Стучимся друг к другу одновременно: оба роутера принимают это за ответ на свой запрос
        guard let peer = await door.knock(answer.targets, until: end) else { return nil }
        door.close()
        return await tunnel(to: peer, from: door.port, fingerprint: answer.fingerprint)
    }

    // MARK: Записки

    private static func check(_ note: [String: String], _ id: Int, _ room: String, _ mine: P256.KeyAgreement.PrivateKey)
        -> (key: SymmetricKey, targets: [Door.Address], fingerprint: String)? {
        func bytes(_ name: String) -> Data? { note[name].flatMap { Data(base64Encoded: $0) } }
        guard let raw = bytes("c"), let point = bytes("k"), let signature = bytes("s"), let sealed = bytes("e"),
              let certificate = SecCertificateCreateWithData(nil, raw as CFData), let signer = SecCertificateCopyKey(certificate) else { return nil }
        let fingerprint = sha256Hex(certificate)
        // Отозваться мог кто угодно; наш компьютер тот, чей сертификат даёт этот ID и чья подпись верна
        guard Pairing.permanentID(fingerprint) == id,
              SecKeyVerifySignature(
                signer, .ecdsaSignatureMessageX962SHA256, Data(room.utf8) + mine.publicKey.x963Representation + point as CFData,
                signature as CFData, nil),
              let theirs = try? P256.KeyAgreement.PublicKey(x963Representation: point),
              let shared = try? mine.sharedSecretFromKeyAgreement(with: theirs) else { return nil }
        let key = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(room.utf8), sharedInfo: Data("zentap far".utf8), outputByteCount: 32)
        guard let box = try? AES.GCM.SealedBox(combined: sealed), let plain = try? AES.GCM.open(box, using: key, authenticating: Data("host".utf8)),
              let list = try? JSONSerialization.jsonObject(with: plain) as? [[Any]] else { return nil }
        let targets = list.prefix(6).compactMap { pair -> Door.Address? in
            guard pair.count == 2, let ip = pair[0] as? String, let port = pair[1] as? Int, let port = UInt16(exactly: port) else { return nil }
            return Door.Address(ip: ip, port: port)
        }
        return (key, targets, fingerprint)
    }

    private static func seal(_ addresses: [Door.Address], _ key: SymmetricKey) -> String? {
        guard let plain = try? JSONSerialization.data(withJSONObject: addresses.map { [$0.ip, Int($0.port)] as [Any] }) else { return nil }
        return try? AES.GCM.seal(plain, using: key, authenticating: Data("guest".utf8)).combined?.base64EncodedString()
    }

    // MARK: Дорога

    /// QUIC до компьютера с того же порта, которым стучались, и вход в него на самом телефоне.
    private static func tunnel(to peer: Door.Address, from port: UInt16, fingerprint: String) async -> Road? {
        let quic = NWProtocolQUIC.Options(alpn: ["zentap"])
        quic.idleTimeout = 45_000
        quic.initialMaxData = 8 << 20
        quic.initialMaxStreamDataBidirectionalLocal = 4 << 20
        quic.initialMaxStreamDataBidirectionalRemote = 4 << 20
        let queue = DispatchQueue(label: "zentap.internet")
        // Подлинность проверяет соединение ZenTap внутри дороги: там сертификат закреплён
        sec_protocol_options_set_verify_block(quic.securityProtocolOptions, { _, _, done in done(true) }, queue)
        let parameters = NWParameters(quic: quic)
        parameters.allowLocalEndpointReuse = true
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.any), port: NWEndpoint.Port(rawValue: port)!)
        guard let target = NWEndpoint.Port(rawValue: peer.port) else { return nil }
        let far = NWConnection(host: NWEndpoint.Host(peer.ip), port: target, using: parameters)
        guard await ready(far, queue, 8) else { return nil }

        let local = NWParameters.tcp
        local.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
        guard let listener = try? NWListener(using: local) else {
            far.cancel()
            return nil
        }
        let taken = OSAllocatedUnfairLock(initialState: false)
        listener.newConnectionHandler = { near in
            // Дорога рассчитана на одно соединение: после обрыва строится новая
            guard taken.withLock({ was in defer { was = true }; return !was }) else { return near.cancel() }
            near.start(queue: queue)
            pour(near, far)
            pour(far, near)
        }
        let open: UInt16? = await withCheckedContinuation { continuation in
            let once = OSAllocatedUnfairLock(initialState: false)
            listener.stateUpdateHandler = { state in
                let port: UInt16?
                switch state {
                case .ready: port = listener.port?.rawValue
                case .failed, .cancelled: port = nil
                default: return
                }
                if once.withLock({ was in defer { was = true }; return !was }) { continuation.resume(returning: port) }
            }
            listener.start(queue: queue)
        }
        let close: @Sendable () -> Void = {
            listener.cancel()
            far.cancel()
        }
        guard let open else {
            close()
            return nil
        }
        return Road(port: Int(open), fingerprint: fingerprint, close: close)
    }

    /// Переливает байты: следующий кусок читается, только когда ушёл прошлый.
    private static func pour(_ from: NWConnection, _ to: NWConnection) {
        from.receive(minimumIncompleteLength: 1, maximumLength: 65536) { data, _, finished, error in
            guard let data, !data.isEmpty, error == nil else {
                if finished || error != nil {
                    from.cancel()
                    to.cancel()
                }
                return
            }
            to.send(content: data, completion: .contentProcessed { problem in
                if problem != nil || finished {
                    from.cancel()
                    to.cancel()
                } else {
                    pour(from, to)
                }
            })
        }
    }

    /// Ждёт, пока соединение установится.
    static func ready(_ link: NWConnection, _ queue: DispatchQueue, _ seconds: Double) async -> Bool {
        let once = OSAllocatedUnfairLock(initialState: false)
        return await withCheckedContinuation { continuation in
            @Sendable func finish(_ ok: Bool) {
                guard once.withLock({ was in defer { was = true }; return !was }) else { return }
                if !ok { link.cancel() }
                continuation.resume(returning: ok)
            }
            link.stateUpdateHandler = { state in
                switch state {
                case .ready: finish(true)
                case .failed, .cancelled: finish(false)
                default: break
                }
            }
            link.start(queue: queue)
            queue.asyncAfter(deadline: .now() + seconds) { finish(false) }
        }
    }
}

/// Сразу все доски сообщений (MQTT): слушает свою тему, кладёт записки в чужие.
private nonisolated final class Board: Sendable {
    private struct State {
        var open: [NWConnection] = []
        var heard: [[String: String]] = []
    }

    private let state = OSAllocatedUnfairLock(uncheckedState: State())
    private let links: [NWConnection]

    init(topic: String) {
        let queue = DispatchQueue(label: "zentap.board")
        links = Internet.boards.map { host, port in
            let tls = NWProtocolTLS.Options()
            // Записки зашифрованы и подписаны, самой доске мы не доверяем
            sec_protocol_options_set_verify_block(tls.securityProtocolOptions, { _, _, done in done(true) }, queue)
            return NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!, using: NWParameters(tls: tls))
        }
        for link in links {
            link.stateUpdateHandler = { [weak self] change in
                guard case .ready = change else { return }
                let name = "zt" + (0..<16).map { _ in String("0123456789abcdef".randomElement()!) }.joined()
                let hello = Self.packet(0x10, Self.text("MQTT") + [4, 2, 0, 60] + Self.text(name))
                link.send(content: hello + Self.packet(0x82, [0, 1] + Self.text(topic) + [0]), completion: .idempotent)
                self?.read(link, Data())
            }
            link.start(queue: queue)
        }
    }

    func put(_ topic: String, _ note: [String: String]) {
        guard let body = try? JSONSerialization.data(withJSONObject: note) else { return }
        for link in state.withLockUnchecked({ $0.open }) {
            link.send(content: Self.packet(0x30, Self.text(topic) + body), completion: .idempotent)
        }
    }

    func take() -> [[String: String]] {
        state.withLockUnchecked { state in
            defer { state.heard = [] }
            return state.heard
        }
    }

    func close() {
        for link in links { link.cancel() }
    }

    private func read(_ link: NWConnection, _ before: Data) {
        link.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, finished, error in
            guard let self, let data, error == nil else { return }
            var rest = [UInt8](before + data)
            while let (kind, body, size) = Self.first(rest) {
                rest.removeFirst(size)
                if kind >> 4 == 9 {  // подписка принята
                    state.withLockUnchecked { $0.open.append(link) }
                } else if kind >> 4 == 3, body.count > 2 {
                    let skip = 2 + Int(body[0]) << 8 + Int(body[1])
                    if body.count > skip, let note = try? JSONSerialization.jsonObject(with: Data(body[skip...])) as? [String: String] {
                        state.withLockUnchecked { $0.heard.append(note) }
                    }
                }
            }
            if !finished, rest.count < 65536 { read(link, Data(rest)) }
        }
    }

    /// Первый целый пакет: вид, содержимое, сколько байт занял.
    private static func first(_ bytes: [UInt8]) -> (UInt8, [UInt8], Int)? {
        var size = 0, at = 1
        while true {
            guard at < bytes.count, at < 5 else { return nil }
            size |= Int(bytes[at] & 127) << (7 * (at - 1))
            at += 1
            if bytes[at - 1] < 128 { break }
        }
        guard bytes.count >= at + size else { return nil }
        return (bytes[0], Array(bytes[at..<at + size]), at + size)
    }

    private static func packet(_ kind: UInt8, _ body: Data) -> Data {
        var head = [kind], size = body.count
        repeat {
            head.append(UInt8(size % 128) | (size >= 128 ? 128 : 0))
            size /= 128
        } while size > 0
        return Data(head) + body
    }

    private static func text(_ value: String) -> Data {
        Data([UInt8(value.utf8.count >> 8), UInt8(value.utf8.count & 255)]) + Data(value.utf8)
    }
}

/// UDP-сокет, который узнаёт свой внешний адрес и стучится к компьютеру сквозь роутеры.
private nonisolated final class Door: Sendable {
    struct Address: Sendable, Equatable {
        let ip: String
        let port: UInt16
    }

    let port: UInt16
    private let handle: Int32
    private let closed = OSAllocatedUnfairLock(initialState: false)
    private static let knock = Data([0]) + Data("zentap".utf8)
    private static let magic: [UInt8] = [0x21, 0x12, 0xA4, 0x42]

    init?() {
        handle = socket(AF_INET, SOCK_DGRAM, 0)
        guard handle >= 0 else { return nil }
        var yes: Int32 = 1
        setsockopt(handle, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
        setsockopt(handle, SOL_SOCKET, SO_REUSEPORT, &yes, socklen_t(MemoryLayout<Int32>.size))
        _ = fcntl(handle, F_SETFL, O_NONBLOCK)
        var mine = sockaddr_in()
        mine.sin_family = sa_family_t(AF_INET)
        mine.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        let handle = handle
        let bound = withUnsafeMutablePointer(to: &mine) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(handle, $0, size) == 0 && getsockname(handle, $0, &size) == 0 }
        }
        guard bound else {
            Darwin.close(handle)
            return nil
        }
        port = UInt16(bigEndian: mine.sin_port)
    }

    func close() {
        if closed.withLock({ was in defer { was = true }; return !was }) { Darwin.close(handle) }
    }

    /// Внешний адрес и адреса в домашних сетях.
    func addresses() async -> [Address] {
        let near = Finder.homeAddresses().map { Address(ip: $0, port: port) }
        let servers = await Task.detached { Internet.stun.compactMap { Self.resolve($0.0, $0.1) } }.value
        var asked: Set<Data> = []
        for _ in 0..<5 {
            for server in servers {
                let request = Data((0..<12).map { _ in UInt8.random(in: 0...255) })
                asked.insert(request)
                send(Data([0, 1, 0, 0]) + Self.magic + request, server)
            }
            for _ in 0..<12 {
                try? await Task.sleep(for: .milliseconds(50))
                while let (data, _) = receive() {
                    if let outside = Self.outside([UInt8](data), asked) { return [outside] + near }
                }
            }
        }
        return near
    }

    /// Стучится по всем адресам, пока компьютер не ответит; возвращает адрес, с которого ответ пришёл.
    func knock(_ targets: [Address], until end: Date) async -> Address? {
        while Date.now < end, !Task.isCancelled {
            for target in targets { send(Self.knock, target) }
            for _ in 0..<3 {
                try? await Task.sleep(for: .milliseconds(50))
                while let (data, from) = receive() {
                    if data == Self.knock { return from }
                }
            }
        }
        return nil
    }

    private static func outside(_ data: [UInt8], _ asked: Set<Data>) -> Address? {
        guard data.count >= 20, Array(data[4..<8]) == magic, asked.contains(Data(data[8..<20])) else { return nil }
        var at = 20
        while at + 4 <= data.count {
            let kind = Int(data[at]) << 8 | Int(data[at + 1]), size = Int(data[at + 2]) << 8 | Int(data[at + 3])
            if kind == 0x20, size == 8, at + 12 <= data.count {
                let value = data[(at + 4)..<(at + 12)].map { $0 }
                let ip = (0..<4).map { String(value[4 + $0] ^ magic[$0]) }.joined(separator: ".")
                return Address(ip: ip, port: UInt16(value[2] ^ magic[0]) << 8 | UInt16(value[3] ^ magic[1]))
            }
            at += 4 + size + (4 - size % 4) % 4
        }
        return nil
    }

    private static func resolve(_ host: String, _ port: String) -> Address? {
        var hints = addrinfo(), list: UnsafeMutablePointer<addrinfo>?
        hints.ai_family = AF_INET
        hints.ai_socktype = SOCK_DGRAM
        guard getaddrinfo(host, port, &hints, &list) == 0, let first = list else { return nil }
        defer { freeaddrinfo(list) }
        return first.pointee.ai_addr.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { address($0.pointee) }
    }

    private static func address(_ raw: sockaddr_in) -> Address {
        let ip = UInt32(bigEndian: raw.sin_addr.s_addr)
        return Address(ip: "\(ip >> 24).\(ip >> 16 & 255).\(ip >> 8 & 255).\(ip & 255)", port: UInt16(bigEndian: raw.sin_port))
    }

    private func send(_ data: Data, _ to: Address) {
        var target = sockaddr_in()
        target.sin_family = sa_family_t(AF_INET)
        target.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        target.sin_port = to.port.bigEndian
        guard inet_pton(AF_INET, to.ip, &target.sin_addr) == 1 else { return }
        data.withUnsafeBytes { bytes in
            withUnsafePointer(to: &target) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    _ = sendto(handle, bytes.baseAddress, bytes.count, 0, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
    }

    private func receive() -> (Data, Address)? {
        var buffer = [UInt8](repeating: 0, count: 2048), from = sockaddr_in()
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        let count = withUnsafeMutablePointer(to: &from) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { recvfrom(handle, &buffer, buffer.count, 0, $0, &size) }
        }
        return count >= 0 ? (Data(buffer[0..<count]), Self.address(from)) : nil
    }
}
