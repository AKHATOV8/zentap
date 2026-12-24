import SwiftUI

/// Фирменный стиль ZenTap: чернильный фон, индиго для действий, мятный — «на связи».
enum Theme {
    static let ink = Color("Ink")
    static let surface = Color(red: 0.075, green: 0.082, blue: 0.122)
    static let raised = Color(red: 0.118, green: 0.129, blue: 0.188)
    static let pressed = Color(red: 0.180, green: 0.196, blue: 0.290)
    /// Заливка кнопок; белый текст на ней читается с контрастом 4,8:1.
    static let accent = Color(red: 0.373, green: 0.384, blue: 0.941)
    static let indigo = Color(red: 0.486, green: 0.498, blue: 1)
    static let mint = Color(red: 0.369, green: 0.902, blue: 0.753)
    static let secondaryText = Color(red: 0.608, green: 0.639, blue: 0.718)
    static let hairline = Color.white.opacity(0.08)
    static let corner: CGFloat = 14
}

/// Знак ZenTap: незамкнутый круг-энсо и точка касания.
struct ZenMark: View {
    var body: some View {
        GeometryReader { geometry in
            let size = min(geometry.size.width, geometry.size.height)
            ZStack {
                Circle()
                    .trim(from: 0, to: 0.847)
                    .stroke(
                        LinearGradient(colors: [Theme.indigo, Theme.mint], startPoint: .topTrailing, endPoint: .bottomLeading),
                        style: StrokeStyle(lineWidth: size * 0.12, lineCap: .round)
                    )
                    .rotationEffect(.degrees(-20))
                    .padding(size * 0.06)
                Circle().fill(.white).frame(width: size * 0.2)
            }
        }
        .aspectRatio(1, contentMode: .fit)
        .accessibilityHidden(true)
    }
}

/// Знак плавно вращается, пока идёт ожидание; при «Уменьшении движения» стоит на месте.
struct Spin: ViewModifier {
    var active = true
    @State private var turned = false
    @Environment(\.accessibilityReduceMotion) private var calm

    func body(content: Content) -> some View {
        content
            .rotationEffect(.degrees(turned ? 360 : 0))
            .animation(turned ? .linear(duration: 1.6).repeatForever(autoreverses: false) : .smooth(duration: 0.4), value: turned)
            .onAppear { turned = active && !calm }
            .onChange(of: active) { turned = active && !calm }
    }
}

extension View {
    /// Часть экрана всплывает снизу и проявляется; delay задаёт очерёдность частей.
    func appearing(_ shown: Bool, delay: Double) -> some View {
        opacity(shown ? 1 : 0).offset(y: shown ? 0 : 18).animation(.smooth(duration: 0.5).delay(delay), value: shown)
    }
}

/// Вид клавиши панели: плашка, которая светлеет и чуть сжимается под пальцем.
private struct KeyFace: ViewModifier {
    var selected = false
    var isPressed = false
    @Environment(\.isEnabled) private var isEnabled

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: Theme.corner, style: .continuous)
        content
            .foregroundStyle(.white)
            .background(selected ? Theme.accent : isPressed ? Theme.pressed : Theme.raised, in: shape)
            .overlay(shape.strokeBorder(Theme.hairline))
            .scaleEffect(isPressed ? 0.95 : 1)
            .opacity(isEnabled ? 1 : 0.4)
            .animation(.easeOut(duration: 0.12), value: isPressed)
    }
}

extension View {
    func keyFace(selected: Bool = false) -> some View { // для надписей, которые не являются кнопками
        modifier(KeyFace(selected: selected))
    }
}

struct KeyStyle: ButtonStyle {
    var selected = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.modifier(KeyFace(selected: selected, isPressed: configuration.isPressed))
    }
}
