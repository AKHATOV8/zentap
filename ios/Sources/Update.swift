import Foundation

/// Номер версии и проверка, не вышла ли новая.
enum Update {
    struct Release { let version: String; let page: URL; let notes: String }

    static let current = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0"
    private static let home = "https://github.com/AKHATOV8/zentap/"

    static func isNewer(_ version: String, than current: String) -> Bool {
        version.compare(current, options: .numeric) == .orderedDescending
    }

    /// Новая версия, если она вышла; нет сети или новее нет — nil.
    static func latest() async -> Release? {
        struct Answer: Decodable { let tag_name: String; let html_url: URL; let body: String? }
        guard let url = URL(string: "https://api.github.com/repos/AKHATOV8/zentap/releases/latest"),
              let (data, _) = try? await URLSession.shared.data(from: url),
              let answer = try? JSONDecoder().decode(Answer.self, from: data) else { return nil }
        let version = String(answer.tag_name.trimmingPrefix("v"))
        // Открываем только страницу своего хранилища: ответ сети не должен увести на чужой сайт
        guard isNewer(version, than: current), answer.html_url.absoluteString.hasPrefix(home) else { return nil }
        return Release(version: version, page: answer.html_url, notes: String((answer.body ?? "").prefix(300)))
    }
}
