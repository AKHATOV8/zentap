import UIKit

/// Холст, в который вклеиваются изменившиеся кусочки экрана: целый кадр ради одной буквы не пересылается.
nonisolated final class Canvas: @unchecked Sendable {  // вызовы идут строго по одному: следующий кусочек ждёт ответа на этот
    private var context: CGContext?
    private var last: UIImage?

    /// Кадр с вклеенным кусочком. Сообщение: «P», затем x, y, ширина, высота по 2 байта и JPEG.
    func paste(_ message: Data, over base: UIImage) async -> UIImage? {
        await Task.detached(priority: .userInitiated) { [self] in draw(message, over: base) }.value
    }

    private func draw(_ message: Data, over base: UIImage) -> UIImage? {
        let bytes = [UInt8](message.prefix(9))
        guard bytes.count == 9, let patch = UIImage(data: message.dropFirst(9))?.cgImage else { return nil }
        func number(_ at: Int) -> Int { Int(bytes[at]) << 8 | Int(bytes[at + 1]) }
        if last !== base {  // пришёл новый целый кадр — начинаем с него
            guard let whole = base.cgImage else { return nil }
            context = CGContext(
                data: nil, width: whole.width, height: whole.height, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
            context?.interpolationQuality = .none
            context?.draw(whole, in: CGRect(x: 0, y: 0, width: whole.width, height: whole.height))
        }
        guard let context else { return nil }
        // У холста ноль внизу, у экрана — вверху
        context.draw(patch, in: CGRect(x: number(1), y: context.height - number(3) - number(7), width: number(5), height: number(7)))
        last = context.makeImage().map { UIImage(cgImage: $0) }
        return last
    }
}
