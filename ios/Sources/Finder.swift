import Foundation
import Network
import os

/// Находит компьютер в домашней сети по отпечатку сертификата, какой бы адрес тому ни достался.
nonisolated enum Finder {
    /// Обходит соседние адреса; первый подошедший компьютер — ответ.
    // shortcut: в сетях крупнее 254 адресов видны только ближайшие; для офисов понадобится Bonjour
    static func find(_ matches: @escaping @Sendable (String) -> Bool) async -> (address: String, fingerprint: String)? {
        await withTaskGroup(of: (address: String, fingerprint: String)?.self) { group in
            var hosts = neighbours().makeIterator()
            func ask() {
                guard let host = hosts.next() else { return }
                group.addTask {
                    guard await answers(host), let fingerprint = await CertificateReader.fingerprint(of: host, port: 8765),
                          matches(fingerprint) else { return nil }
                    return (host, fingerprint)
                }
            }
            for _ in 0..<100 { ask() }  // больше соединений сразу система может не дать
            for await found in group {
                if let found {
                    group.cancelAll()
                    return found
                }
                ask()
            }
            return nil
        }
    }

    /// Открыт ли у адреса порт ZenTap.
    private static func answers(_ host: String) async -> Bool {
        let link = NWConnection(host: NWEndpoint.Host(host), port: 8765, using: .tcp)
        let answered = OSAllocatedUnfairLock(initialState: false)
        return await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                @Sendable func finish(_ open: Bool) {
                    let first = answered.withLock { done in
                        defer { done = true }
                        return !done
                    }
                    guard first else { return }
                    link.cancel()
                    continuation.resume(returning: open)
                }
                link.stateUpdateHandler = { state in
                    switch state {
                    case .ready: finish(true)
                    case .failed, .cancelled: finish(false)
                    default: break
                    }
                }
                let queue = DispatchQueue.global(qos: .userInitiated)
                link.start(queue: queue)
                queue.asyncAfter(deadline: .now() + 1.5) { finish(false) }
            }
        } onCancel: {
            link.cancel()
        }
    }

    /// Адреса телефона в Wi-Fi и в раздаче интернета; мобильная сеть и VPN не подходят.
    static func homeAddresses() -> [String] {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { return [] }
        defer { freeifaddrs(list) }
        return sequence(first: list, next: { $0?.pointee.ifa_next }).compactMap { item in
            guard let entry = item?.pointee, let raw = entry.ifa_addr, raw.pointee.sa_family == UInt8(AF_INET) else { return nil }
            let name = String(cString: entry.ifa_name)
            guard name.hasPrefix("en") || name.hasPrefix("bridge") else { return nil }
            let address = raw.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { UInt32(bigEndian: $0.pointee.sin_addr.s_addr) }
            return isHome(address) ? "\(address >> 24).\(address >> 16 & 255).\(address >> 8 & 255).\(address & 255)" : nil
        }
    }

    private static func neighbours() -> [String] {
        let networks = Set(homeAddresses().map { $0.split(separator: ".").prefix(3).joined(separator: ".") })
        return networks.flatMap { network in (1...254).map { "\(network).\($0)" } }
    }

    /// Домашние сети: 192.168.x.x, 10.x.x.x и 172.16–31.x.x.
    private static func isHome(_ address: UInt32) -> Bool {
        address >> 16 == 192 << 8 | 168 || address >> 24 == 10 || address >> 20 == 172 << 4 | 1
    }

    static func isHome(_ address: String) -> Bool {
        let parts = address.split(separator: ".").compactMap { UInt32($0) }
        return parts.count == 4 && isHome(parts.reduce(0) { $0 << 8 | $1 })
    }
}
