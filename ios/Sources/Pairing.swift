import CommonCrypto
import CryptoKit
import Foundation
import Security

/// Данные из QR-кода компьютера: `zentap://адрес:порт?name=…&token=…&fp=…`.
struct Pairing: Equatable {
    let link: URL
    let name: String
    let address: String
    let token: String
    let fingerprint: String
    let socketURL: URL

    init?(_ link: URL) {
        guard let parts = URLComponents(url: link, resolvingAgainstBaseURL: false),
              parts.scheme == "zentap", let host = parts.host, !host.isEmpty, let port = parts.port else { return nil }
        // Python кодирует пробел в имени как «+»
        func value(_ name: String) -> String? {
            parts.queryItems?.first { $0.name == name }?.value?.replacingOccurrences(of: "+", with: " ")
        }
        var socket = URLComponents()
        socket.scheme = "wss"
        socket.host = host
        socket.port = port
        guard let token = value("token"), !token.isEmpty,
              let fingerprint = value("fp"), fingerprint.count == 64, let socketURL = socket.url else { return nil }
        self.link = link
        self.name = value("name") ?? host
        self.address = host
        self.token = token
        self.fingerprint = fingerprint
        self.socketURL = socketURL
    }

    // MARK: Вход по ID и паролю

    enum EntryError: Error {
        case badID
        case unreachable
    }

    /// Адрес своего сервера-посредника, тот же, что RELAY в host/zentap.py; пусто — посредника нет.
    nonisolated static let relay = ""

    /// Куда подключаться по ID: 7 цифр — компьютер за посредником, остальное — адрес в сети.
    nonisolated static func endpoint(fromID id: String) -> (address: String, port: Int)? {
        let digits = id.filter(\.isNumber)
        if !relay.isEmpty, digits.count == 7, let number = Int(digits), (1_000_000..<1_065_536).contains(number) {
            return (relay, number - 1_000_000)
        }
        return address(fromID: id).map { ($0, 8765) }
    }

    /// Постоянный ID компьютера, 9 цифр: получается из его сертификата, как permanent_id в host/zentap.py.
    nonisolated static func permanentID(_ fingerprint: String) -> Int {
        100_000_000 + (Int(fingerprint.prefix(12), radix: 16) ?? 0) % 900_000_000
    }

    /// Тот же компьютер по новому адресу: сеть сменилась, а вход остаётся.
    func moved(to address: String) -> Pairing? {
        var parts = URLComponents(url: link, resolvingAgainstBaseURL: false)
        parts?.host = address
        return parts?.url.flatMap(Pairing.init)
    }

    /// Адрес, записанный одним числом: ID прежних версий и «ID через интернет». Правила те же, что в host/zentap.py: 6 цифр — 192.168.x.x,
    /// 8 цифр — 10.x.x.x или 172.16–31.x.x, 10 цифр — адрес целиком.
    nonisolated static func address(fromID id: String) -> String? {
        let digits = id.filter(\.isNumber)
        guard let number = UInt64(digits) else { return nil }
        func dotted(_ value: UInt64) -> String { "\(value >> 24).\(value >> 16 & 255).\(value >> 8 & 255).\(value & 255)" }
        switch digits.count {
        case 6 where (100_000..<165_536).contains(number):
            return dotted(192 << 24 + 168 << 16 + number - 100_000)
        case 8 where (10_000_000..<26_777_216).contains(number):
            return dotted(10 << 24 + number - 10_000_000)
        case 8 where (30_000_000..<31_048_576).contains(number):
            return dotted(172 << 24 + 16 << 16 + number - 30_000_000)
        case 10:
            if number < 1 << 32 { return dotted(number) }
            // адрес в интернете короче 10 цифр компьютер сдвигает, чтобы его не спутали с домашним
            return number - 1 << 32 < 1_000_000_000 ? dotted(number - 1 << 32) : nil
        default:
            return nil
        }
    }

    #if DEBUG
    /// Самопроверка при запуске отладочной сборки: правила ID те же, что на компьютере (host/test_zentap.py).
    nonisolated static func checkIDs() {
        assert(address(fromID: "100 293") == "192.168.1.37" && address(fromID: "3 232 235 813") == "192.168.1.37")
        assert(address(fromID: "1013 1843") == "10.2.3.3" && address(fromID: "3026 2153") == "172.20.0.9")
        assert(address(fromID: "4 378 919 427") == "5.1.2.3" && address(fromID: "1 412 825 345") == "84.54.1.1")
        assert(address(fromID: "9999 9999") == nil && address(fromID: "5 294 967 296") == nil && address(fromID: "123 456 789") == nil && address(fromID: "123") == nil)
        assert(permanentID("0123456789abcdef") == 100_000_000 + 0x0123456789ab % 900_000_000)
    }
    #endif

    /// Ключ доступа из пароля. Привязан к сертификату компьютера, поэтому подставной
    /// компьютер не получит ничего, что подошло бы настоящему.
    nonisolated static func proof(password: String, fingerprint: String) -> String {
        var key = [UInt8](repeating: 0, count: 32)
        let salt = Array(fingerprint.utf8)
        CCKeyDerivationPBKDF(
            CCPBKDFAlgorithm(kCCPBKDF2), password, password.utf8.count, salt, salt.count,
            CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA256), 200_000, &key, key.count)
        return key.map { String(format: "%02x", $0) }.joined()
    }

    static func enter(id: String, password: String) async -> Result<Pairing, EntryError> {
        let address: String, port: Int, fingerprint: String
        let digits = id.filter(\.isNumber)
        if digits.count == 9, let number = Int(digits) {
            var found: (address: String, fingerprint: String)?
            for _ in 0..<2 where found == nil {  // спящий Wi-Fi и вопрос системы о локальной сети съедают первый обход
                found = await Finder.find { permanentID($0) == number }
            }
            guard let found else { return .failure(.unreachable) }
            (address, port, fingerprint) = (found.address, 8765, found.fingerprint)
        } else {
            guard let known = endpoint(fromID: id) else { return .failure(.badID) }
            guard let answer = await CertificateReader.fingerprint(of: known.address, port: known.port) else { return .failure(.unreachable) }
            (address, port, fingerprint) = (known.address, known.port, answer)
        }
        let password = password.uppercased().filter { $0.isLetter || $0.isNumber }
        let token = await Task.detached { proof(password: password, fingerprint: fingerprint) }.value
        var link = URLComponents()
        link.scheme = "zentap"
        link.host = address
        link.port = port
        link.queryItems = [
            URLQueryItem(name: "name", value: "ID \(id.filter(\.isNumber))"),
            URLQueryItem(name: "token", value: token),
            URLQueryItem(name: "fp", value: fingerprint),
        ]
        guard let url = link.url, let pairing = Pairing(url) else { return .failure(.badID) }
        return .success(pairing)
    }

    // MARK: Связка ключей: ссылка даёт полный доступ к компьютеру

    private static let query: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword,
        kSecAttrService: "com.akhatov.zentap",
        kSecAttrAccount: "pairing",
    ]

    static func load() -> Pairing? {
        var result: CFTypeRef?
        let request = query.merging([kSecReturnData: true]) { $1 }
        guard SecItemCopyMatching(request as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data, let link = URL(string: String(decoding: data, as: UTF8.self)) else { return nil }
        return Pairing(link)
    }

    func save() {
        Self.forget()
        let item = Self.query.merging([
            kSecValueData: Data(link.absoluteString.utf8),
            kSecAttrAccessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ]) { $1 }
        let status = SecItemAdd(item as CFDictionary, nil)
        if status != errSecSuccess { print("Связка ключей: ошибка \(status)") }
    }

    static func forget() {
        SecItemDelete(query as CFDictionary)
    }
}

nonisolated func sha256Hex(_ certificate: SecCertificate) -> String {
    SHA256.hash(data: SecCertificateCopyData(certificate) as Data).map { String(format: "%02x", $0) }.joined()
}

/// Первое знакомство: узнаёт сертификат компьютера и запоминает его; данных не отправляет.
nonisolated final class CertificateReader: NSObject, URLSessionDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var found: String?

    static func fingerprint(of address: String, port: Int) async -> String? {
        guard let url = URL(string: "https://\(address):\(port)/") else { return nil }
        let reader = CertificateReader()
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 6
        let session = URLSession(configuration: configuration, delegate: reader, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        _ = try? await session.data(from: url)  // запрос отменяется сразу после проверки сертификата
        return reader.lock.withLock { reader.found }
    }

    func urlSession(
        _ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        if let trust = challenge.protectionSpace.serverTrust,
           let leaf = (SecTrustCopyCertificateChain(trust) as? [SecCertificate])?.first {
            lock.withLock { found = sha256Hex(leaf) }
        }
        completionHandler(.cancelAuthenticationChallenge, nil)
    }
}
