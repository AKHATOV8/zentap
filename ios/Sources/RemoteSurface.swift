import SwiftUI

struct RemoteSurface: UIViewRepresentable {
    let connection: Connection
    @Binding var typing: Bool
    /// Режим «Касание»: курсор прыгает туда, куда коснулись, как на сенсорном экране.
    let directTouch: Bool

    func makeUIView(context: Context) -> RemoteView {
        let view = RemoteView()
        view.send = connection.send
        view.toggleKeyboard = { typing.toggle() }
        return view
    }

    func updateUIView(_ view: RemoteView, context: Context) {
        view.directTouch = directTouch
        view.show(connection.frame, cursor: connection.cursor)
        if typing != view.isFirstResponder {
            _ = typing ? view.becomeFirstResponder() : view.resignFirstResponder()
        }
    }
}

/// Экран компьютера, который принимает жесты, и невидимое поле ввода для клавиатуры.
///
/// Жесты те же, что в AnyDesk, TeamViewer и Microsoft Remote Desktop:
/// касание — клик, удержание — правый клик, касание и сразу удержание — перетаскивание,
/// два пальца — прокрутка, щипок — масштаб, три пальца — клавиатура.
final class RemoteView: UIView, UIKeyInput, UIGestureRecognizerDelegate {
    var send: ([String: Any]) -> Void = { _ in }
    var toggleKeyboard: () -> Void = {}
    var directTouch = false

    private let picture = UIImageView()
    private let pointer = UIImageView(image: UIImage(systemName: "cursorarrow"))
    private var cursor = CGPoint(x: 0.5, y: 0.5)
    private var zoom: CGFloat = 1
    private var dragPoint = CGPoint.zero
    private var isDragging = false
    private var lastTap = Date.distantPast
    private var tapTime = Date.distantPast
    private let dragPress = UILongPressGestureRecognizer()

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = UIColor(named: "Ink")
        clipsToBounds = true
        picture.layer.cornerRadius = 10
        picture.layer.cornerCurve = .continuous
        picture.layer.masksToBounds = true
        picture.layer.borderWidth = 1
        picture.layer.borderColor = UIColor.white.withAlphaComponent(0.08).cgColor
        pointer.tintColor = .white
        pointer.layer.shadowOpacity = 1
        pointer.layer.shadowRadius = 1.5
        pointer.layer.shadowOffset = .zero
        pointer.isHidden = true
        addSubview(picture)
        addSubview(pointer)

        isAccessibilityElement = true
        accessibilityLabel = "Экран компьютера"
        accessibilityTraits = .allowsDirectInteraction

        let move = UIPanGestureRecognizer(target: self, action: #selector(movePointer))
        move.maximumNumberOfTouches = 1
        let scroll = UIPanGestureRecognizer(target: self, action: #selector(scroll))
        scroll.minimumNumberOfTouches = 2
        scroll.maximumNumberOfTouches = 2
        let pinch = UIPinchGestureRecognizer(target: self, action: #selector(pinch))
        let tap = UITapGestureRecognizer(target: self, action: #selector(tap))
        let twoFingerTap = UITapGestureRecognizer(target: self, action: #selector(rightClick))
        twoFingerTap.numberOfTouchesRequired = 2
        let threeFingerTap = UITapGestureRecognizer(target: self, action: #selector(keyboardTap))
        threeFingerTap.numberOfTouchesRequired = 3
        let hold = UILongPressGestureRecognizer(target: self, action: #selector(hold))
        hold.minimumPressDuration = 0.5
        // Касание и сразу удержание — так перетаскивают на трекпаде ноутбука
        dragPress.addTarget(self, action: #selector(drag))
        dragPress.minimumPressDuration = 0.1
        for gesture in [move, scroll, pinch, tap, twoFingerTap, threeFingerTap, hold, dragPress] {
            gesture.delegate = self
            addGestureRecognizer(gesture)
        }
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    func show(_ image: UIImage?, cursor: CGPoint) {
        if picture.image !== image { picture.image = image }
        self.cursor = cursor
        pointer.isHidden = image == nil
        setNeedsLayout()
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        guard let image = picture.image else { return }
        let scale = min(bounds.width / image.size.width, bounds.height / image.size.height) * zoom
        let size = CGSize(width: image.size.width * scale, height: image.size.height * scale)
        // Увеличенная картинка следует за курсором и не отходит от краёв.
        func origin(_ view: CGFloat, _ content: CGFloat, _ point: CGFloat) -> CGFloat {
            content <= view ? (view - content) / 2 : min(0, max(view - content, view / 2 - point * content))
        }
        picture.frame = CGRect(
            origin: CGPoint(x: origin(bounds.width, size.width, cursor.x), y: origin(bounds.height, size.height, cursor.y)),
            size: size)
        // Остриё стрелки находится у левого верхнего угла значка.
        pointer.frame.origin = CGPoint(
            x: picture.frame.minX + cursor.x * size.width - 3, y: picture.frame.minY + cursor.y * size.height - 2)
    }

    // MARK: Жесты

    func gestureRecognizer(_ a: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith b: UIGestureRecognizer) -> Bool {
        // Прокрутка и масштаб двумя пальцами могут переходить друг в друга.
        a.numberOfTouches == 2 && b.numberOfTouches == 2 && !(a is UITapGestureRecognizer) && !(b is UITapGestureRecognizer)
    }

    override func gestureRecognizerShouldBegin(_ gesture: UIGestureRecognizer) -> Bool {
        // Перетаскивание — только если удержание началось сразу после касания.
        // Встроенный счётчик касаний UIKit допускает паузу в секунды, и тогда любое движение после клика тащило бы окно.
        gesture !== dragPress || Date.now.timeIntervalSince(tapTime) < 0.4
    }

    private func sendMove(_ delta: CGPoint) {
        guard picture.frame.width > 0 else { return }
        send(["t": "move", "dx": delta.x / picture.frame.width, "dy": delta.y / picture.frame.height])
    }

    /// В режиме «Касание» сначала переносит курсор под палец.
    private func jump(to gesture: UIGestureRecognizer) {
        guard directTouch, picture.frame.width > 0 else { return }
        let point = gesture.location(in: picture)
        send(["t": "pos", "x": point.x / picture.bounds.width, "y": point.y / picture.bounds.height])
    }

    @objc private func movePointer(_ gesture: UIPanGestureRecognizer) {
        if directTouch {
            jump(to: gesture)
        } else {
            sendMove(gesture.translation(in: self))
            gesture.setTranslation(.zero, in: self)
        }
    }

    @objc private func scroll(_ gesture: UIPanGestureRecognizer) {
        let delta = gesture.translation(in: self)
        gesture.setTranslation(.zero, in: self)
        send(["t": "scroll", "dx": delta.x, "dy": delta.y])
    }

    @objc private func pinch(_ gesture: UIPinchGestureRecognizer) {
        zoom = min(max(zoom * gesture.scale, 1), 6)
        gesture.scale = 1
        setNeedsLayout()
    }

    @objc private func tap(_ gesture: UITapGestureRecognizer) {
        jump(to: gesture)
        tapTime = .now
        let isDouble = Date.now.timeIntervalSince(lastTap) < 0.35
        lastTap = isDouble ? .distantPast : .now
        send(["t": "click", "b": "left", "n": isDouble ? 2 : 1])
    }

    @objc private func rightClick(_ gesture: UIGestureRecognizer) {
        send(["t": "click", "b": "right"])
    }

    @objc private func keyboardTap() {
        toggleKeyboard()
    }

    @objc private func hold(_ gesture: UILongPressGestureRecognizer) {
        guard gesture.state == .began, !isDragging else { return }
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        jump(to: gesture)
        send(["t": "click", "b": "right"])
    }

    @objc private func drag(_ gesture: UILongPressGestureRecognizer) {
        let point = gesture.location(in: self)
        switch gesture.state {
        case .began:
            isDragging = true
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            jump(to: gesture)
            send(["t": "down"])
        case .changed:
            if directTouch { jump(to: gesture) } else { sendMove(CGPoint(x: point.x - dragPoint.x, y: point.y - dragPoint.y)) }
        default:
            isDragging = false
            send(["t": "up"])
        }
        dragPoint = point
    }

    // MARK: Клавиатура

    override var canBecomeFirstResponder: Bool { true }
    var hasText: Bool { true }
    var autocorrectionType: UITextAutocorrectionType { get { .no } set {} }
    var autocapitalizationType: UITextAutocapitalizationType { get { .none } set {} }
    var smartQuotesType: UITextSmartQuotesType { get { .no } set {} }
    var smartDashesType: UITextSmartDashesType { get { .no } set {} }

    func insertText(_ text: String) {
        send(text == "\n" ? ["t": "key", "k": "enter"] : ["t": "text", "s": text])
    }

    /// «Вставить» печатает буфер обмена iPhone на компьютере.
    override func paste(_ sender: Any?) {
        if let text = UIPasteboard.general.string, !text.isEmpty { insertText(text) }
    }

    func deleteBackward() {
        send(["t": "key", "k": "backspace"])
    }
}
