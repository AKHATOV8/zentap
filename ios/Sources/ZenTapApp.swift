import SwiftUI

@main
struct ZenTapApp: App {
    #if DEBUG
    init() { Pairing.checkIDs() }
    #endif

    var body: some Scene {
        WindowGroup {
            RootView().preferredColorScheme(.dark).tint(Theme.indigo)
        }
    }
}

struct RootView: View {
    @State private var pairing = Pairing.load()
    @State private var offered: Pairing?
    @State private var badLink = false

    var body: some View {
        Group {
            if let pairing {
                RemoteScreen(pairing: pairing) {
                    Pairing.forget()
                    self.pairing = nil
                }
                .id(pairing.link)
                .transition(.opacity.combined(with: .scale(scale: 1.05)))
            } else {
                WelcomeView(connect: use)
                    .transition(.opacity.combined(with: .scale(scale: 0.94)))
            }
        }
        .background(Theme.ink.ignoresSafeArea())  // во время перехода по краям не мелькает чёрное
        .animation(.smooth(duration: 0.45), value: pairing != nil)  // вход и выход — плавный переход, а не скачок
        .onOpenURL { link in
            offered = Pairing(link)
            badLink = offered == nil
        }
        // Спрашиваем всегда: чужая ссылка могла бы подключить телефон не к тому компьютеру.
        .alert("Подключиться к «\(offered?.name ?? "")»?", isPresented: .constant(offered != nil), presenting: offered) { new in
            Button("Подключиться") {
                use(new)
                offered = nil
            }
            Button("Отмена", role: .cancel) { offered = nil }
        } message: { new in
            Text("Адрес: \(new.address). Соглашайтесь, только если QR-код показал ваш компьютер.")
        }
        .alert("Это не ссылка ZenTap", isPresented: $badLink) {}
    }

    private func use(_ new: Pairing) {
        new.save()
        pairing = new
    }
}

struct WelcomeView: View {
    let connect: (Pairing) -> Void

    private enum Field { case id, password }

    @State private var id = ""
    @State private var password = ""
    @State private var problem: String?
    @State private var isBusy = false
    @State private var fresh: Update.Release?
    @State private var offersUpdate = false
    @Environment(\.openURL) private var openURL
    @State private var failed: Field?  // поле, из-за которого не вышло подключиться
    @State private var shakes = 0
    @State private var succeeded = false
    @State private var shown = false
    @State private var breathing = false
    @Environment(\.accessibilityReduceMotion) private var calm
    @FocusState private var focus: Field?

    var body: some View {
        ScrollView {
            VStack(spacing: 28) {
                VStack(spacing: 14) {
                    ZenMark()
                        .frame(width: 96)
                        .modifier(Spin(active: isBusy))  // пока подключаемся, знак вращается
                        .background {
                            // Свечение «дышит»; при успехе становится мятным
                            Circle()
                                .fill((succeeded ? Theme.mint : Theme.indigo).opacity(breathing ? 0.6 : 0.35))
                                .blur(radius: 44)
                                .scaleEffect(breathing ? 1.15 : 0.9)
                        }
                    Text("ZenTap").font(.largeTitle.weight(.bold))
                    Text("Ваш компьютер — под пальцем")
                        .font(.title3)
                        .foregroundStyle(Theme.secondaryText)
                        .multilineTextAlignment(.center)
                    if let fresh {
                        Link(destination: fresh.page) {
                            Label("Вышла версия \(fresh.version) — скачать", systemImage: "arrow.down.circle.fill")
                                .font(.subheadline.weight(.semibold))
                                .padding(.horizontal, 16)
                                .frame(minHeight: 44)
                                .background(Theme.accent, in: .capsule)
                                .foregroundStyle(Theme.onAccent)
                        }
                        if !fresh.notes.isEmpty {
                            Text("Что нового: \(fresh.notes)")
                                .font(.footnote)
                                .foregroundStyle(Theme.secondaryText)
                                .multilineTextAlignment(.center)
                        }
                    } else {
                        Text("Версия \(Update.current)").font(.footnote).foregroundStyle(Theme.secondaryText)
                    }
                }
                .task {
                    let found = await Update.latest()
                    withAnimation(.smooth) { fresh = found }
                    offersUpdate = found != nil  // один раз говорим заметно, окном
                }
                .sheet(isPresented: $offersUpdate) {
                    if let fresh {
                        UpdateCard(fresh: fresh) { offersUpdate = false }
                            .presentationDetents([.medium])
                            .presentationBackground(Theme.surface)
                            .presentationCornerRadius(28)
                    }
                }
                .appearing(shown, delay: 0)

                VStack(alignment: .leading, spacing: 16) {
                    field("ID компьютера", prompt: "123 456 789", text: $id, focus: .id)
                        .keyboardType(.numberPad)
                        .onChange(of: id) { failed = nil }  // начали исправлять — красный уходит
                    field("Пароль", prompt: "1234", text: $password, focus: .password)
                        .keyboardType(.numberPad)
                        .submitLabel(.go)
                        .onSubmit(enter)
                    if let problem {
                        Label(problem, systemImage: "exclamationmark.circle.fill")
                            .font(.footnote)
                            .foregroundStyle(.orange)
                            .transition(.opacity.combined(with: .move(edge: .top)))
                    }
                    Button(action: enter) {
                        Group {
                            if succeeded {
                                Label("Подключено", systemImage: "checkmark.circle.fill").transition(.scale.combined(with: .opacity))
                            } else if isBusy {
                                ProgressView().tint(Theme.onAccent).transition(.opacity)
                            } else {
                                Text("Подключиться").transition(.opacity)
                            }
                        }
                        .font(.headline)
                        .frame(maxWidth: .infinity, minHeight: 52)
                    }
                    .buttonStyle(KeyStyle(selected: true))
                    .shadow(color: Theme.accent.opacity(0.5), radius: 14, y: 6)
                    .overlay {
                        // Успех: кнопка на миг заливается мятным
                        RoundedRectangle(cornerRadius: Theme.corner, style: .continuous)
                            .fill(Theme.mint.opacity(succeeded ? 0.55 : 0))
                            .allowsHitTesting(false)
                    }
                    .disabled(isBusy || id.isEmpty || password.isEmpty)
                }
                .padding(18)
                .background(Theme.surface, in: .rect(cornerRadius: 20, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).strokeBorder(Theme.hairline))
                .appearing(shown, delay: 0.08)
                .sensoryFeedback(.error, trigger: shakes)
                .sensoryFeedback(.success, trigger: succeeded) { _, new in new }
                .sensoryFeedback(.selection, trigger: focus)

                Text("ID и пароль показывает ZenTap на компьютере. ID постоянный: телефон сам найдёт компьютер в своей сети Wi-Fi. Из другой сети вводите «ID через интернет». Можно и просто навести «Камеру» на QR-код.")
                    .font(.footnote)
                    .foregroundStyle(Theme.secondaryText)
                    .multilineTextAlignment(.center)
                    .appearing(shown, delay: 0.16)

                Text("App by AKHATOV")
                    .font(.caption)
                    .foregroundStyle(Theme.secondaryText.opacity(0.7))
                    .appearing(shown, delay: 0.2)
            }
            .padding(24)
            .frame(maxWidth: 480)
            .frame(maxWidth: .infinity)
        }
        .onAppear {
            // Экран собирается по частям, свечение знака начинает «дышать»
            withAnimation(calm ? nil : .smooth(duration: 0.5)) { shown = true }
            if !calm {
                withAnimation(.easeInOut(duration: 2.4).repeatForever(autoreverses: true)) { breathing = true }
            }
        }
        .defaultScrollAnchor(.center)
        .scrollDismissesKeyboard(.interactively)
        .background {
            // Фиолетовое свечение сверху, как в макете; фон под ним — почти чёрный
            ZStack(alignment: .top) {
                Theme.ink
                Ellipse()
                    .fill(Theme.accent.opacity(0.55))
                    .frame(width: 420, height: 360)
                    .blur(radius: 110)
                    .offset(y: -170)
            }
            .ignoresSafeArea()
        }
    }

    private func field(_ title: String, prompt: String, text: Binding<String>, focus field: Field) -> some View {
        let still = calm
        return VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.subheadline.weight(.medium)).foregroundStyle(Theme.secondaryText)
            TextField(title, text: text, prompt: Text(prompt).foregroundStyle(Theme.secondaryText.opacity(0.5)))
                .font(.title3.monospaced())
                .autocorrectionDisabled()
                .focused($focus, equals: field)
                .padding(.horizontal, 14)
                .frame(minHeight: 52)
                .background(Theme.field, in: .rect(cornerRadius: Theme.corner, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: Theme.corner, style: .continuous)
                        .strokeBorder(failed == field ? Color.red : focus == field ? Theme.indigo : Theme.hairline, lineWidth: focus == field || failed == field ? 1.5 : 1))
                // Поле в работе мягко светится; свет перетекает из ID в пароль
                .shadow(color: failed == field ? Color.red.opacity(0.45) : focus == field ? Theme.indigo.opacity(0.45) : .clear, radius: 12)
                .animation(.easeOut(duration: 0.22), value: focus)
                .animation(.easeOut(duration: 0.22), value: failed)
                // Ошибка: поле вздрагивает
                .keyframeAnimator(initialValue: CGFloat.zero, trigger: failed == field ? shakes : 0) { view, x in
                    view.offset(x: still ? 0 : x)
                } keyframes: { _ in
                    KeyframeTrack {
                        CubicKeyframe(10, duration: 0.07)
                        CubicKeyframe(-8, duration: 0.08)
                        CubicKeyframe(6, duration: 0.08)
                        CubicKeyframe(-3, duration: 0.08)
                        CubicKeyframe(0, duration: 0.08)
                    }
                }
        }
    }

    private func enter() {
        guard !isBusy, !id.isEmpty, !password.isEmpty else { return }
        focus = nil
        withAnimation(.smooth(duration: 0.25)) {
            problem = nil
            failed = nil
            isBusy = true
        }
        Task {
            let result = await Pairing.enter(id: id, password: password)
            switch result {
            case .success(let pairing):
                // Успех: мятная вспышка и галочка, и только потом открывается экран компьютера
                withAnimation(.smooth(duration: 0.3)) { succeeded = true }
                try? await Task.sleep(for: .seconds(0.55))
                connect(pairing)
            case .failure(let reason):
                withAnimation(.smooth(duration: 0.25)) {
                    problem = reason == .badID
                        ? "Проверьте ID: это число из окна ZenTap на компьютере."
                        : "Компьютер с таким ID не отвечает. Проверьте ID, что ZenTap на нём запущен и что вы в одной сети Wi-Fi. Из другой сети вводите «ID через интернет»."
                    failed = .id
                    isBusy = false
                }
                shakes += 1
            }
        }
    }
}

/// Уведомление о новой версии: что в ней нового и кнопка загрузки.
private struct UpdateCard: View {
    let fresh: Update.Release
    let close: () -> Void
    @Environment(\.openURL) private var openURL

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 14) {
                Image(systemName: "arrow.up")
                    .font(.system(size: 20, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 48, height: 48)
                    .background(Theme.accent, in: .rect(cornerRadius: 13, style: .continuous))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 6) {
                    Text("Доступно обновление").font(.title3.bold())
                    Text("версия \(fresh.version)")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(Theme.indigo)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4)
                        .background(Theme.accent.opacity(0.25), in: .capsule)
                }
            }
            ScrollView {
                Text((fresh.notes.isEmpty ? "" : "Что нового:\n\(fresh.notes)\n\n") + "У вас версия \(Update.current).")
                    .font(.subheadline)
                    .foregroundStyle(Theme.secondaryText)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack(spacing: 10) {
                Button(action: close) {
                    Text("Позже").font(.headline).frame(maxWidth: .infinity, minHeight: 50)
                }
                .foregroundStyle(.white)
                .background(Theme.raised, in: .rect(cornerRadius: Theme.corner, style: .continuous))
                Button {
                    openURL(fresh.page)
                    close()
                } label: {
                    Text("Скачать").font(.headline).frame(maxWidth: .infinity, minHeight: 50)
                }
                .foregroundStyle(Theme.onAccent)
                .background(Theme.accent, in: .rect(cornerRadius: Theme.corner, style: .continuous))
                .shadow(color: Theme.accent.opacity(0.5), radius: 14, y: 6)
            }
        }
        .padding(24)
        .preferredColorScheme(.dark)
    }
}

/// Уведомление поверх экрана компьютера: значок в цветной плашке и текст на карточке.
private struct Banner: View {
    let text: String
    let symbol: String
    var color = Theme.indigo

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol)
                .font(.footnote.weight(.bold))
                .foregroundStyle(color)
                .frame(width: 30, height: 30)
                .background(color.opacity(0.18), in: .rect(cornerRadius: 9, style: .continuous))
                .accessibilityHidden(true)
            Text(text).font(.footnote.weight(.medium)).frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(10)
        .background(Theme.surface, in: .rect(cornerRadius: 16, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(Theme.hairline))
        .shadow(color: .black.opacity(0.4), radius: 14, y: 6)
        .padding(10)
        .accessibilityElement(children: .combine)
    }
}

/// Кнопка нижней панели: без своей подложки, но с откликом на нажатие и бледная, когда недоступна.
private struct BarStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .opacity(enabled ? (configuration.isPressed ? 0.6 : 1) : 0.4)
            .scaleEffect(configuration.isPressed ? 0.96 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

private extension View {
    /// Карточка состояния посреди экрана: «подключаюсь», «ждём разрешения», ошибка.
    func statusCard() -> some View {
        padding(24)
            .frame(maxWidth: 360)
            .background(Theme.surface, in: .rect(cornerRadius: 20, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).strokeBorder(Theme.hairline))
            .padding(24)
    }
}

struct RemoteScreen: View {
    let pairing: Pairing
    let forget: () -> Void

    @Environment(\.scenePhase) private var phase
    @State private var connection = Connection()
    @State private var typing = false
    @State private var showsKeys = false
    @State private var showsName = false
    @AppStorage("directTouch") private var directTouch = false

    var body: some View {
        VStack(spacing: 0) {
            RemoteSurface(connection: connection, typing: $typing, directTouch: directTouch)
                .overlay { status }
                .overlay(alignment: .top) { notice }
            bar
        }
        .background(Theme.ink)
        .animation(.easeOut(duration: 0.25), value: showsName)
        .animation(.smooth(duration: 0.35), value: connection.state)  // «подключаюсь», ошибка и экран сменяют друг друга плавно
        .animation(.smooth(duration: 0.3), value: connection.inputBlocked)
        .animation(.smooth(duration: 0.3), value: connection.ownerBusy)
        .animation(.smooth(duration: 0.3), value: connection.incoming)
        .sensoryFeedback(.impact(weight: .light), trigger: connection.chat.count)
        .sensoryFeedback(trigger: connection.state) { _, new in
            switch new {
            case .connected: .success
            case .failed: .error
            default: nil
            }
        }
        .task(id: connection.state) {
            showsName = connection.state == .connected
            try? await Task.sleep(for: .seconds(2.5))
            showsName = false
        }
        .task(id: phase == .background) {
            if phase != .background { await connection.run(pairing) }
        }
        // Наша защита: новое устройство войдёт на компьютер, только если хозяин разрешит его здесь или на самом компьютере.
        .alert(
            "«\(connection.request?.name ?? "")» хочет управлять компьютером",
            isPresented: Binding(get: { connection.request != nil }, set: { if !$0 { connection.answer(false) } })
        ) {
            Button("Разрешить") { connection.answer(true) }
            Button("Отклонить", role: .cancel) { connection.answer(false) }
        } message: {
            Text("Разрешайте, только если это ваше устройство. Пароль оно уже ввело верно.")
        }
        .onAppear { UIApplication.shared.isIdleTimerDisabled = true }
        .onDisappear { UIApplication.shared.isIdleTimerDisabled = false }
        // Раздел не перекрывает работу: экран компьютера под ним продолжает принимать жесты.
        .sheet(isPresented: $showsKeys) {
            KeysSheet(connection: connection, pairing: pairing, directTouch: $directTouch) {
                showsKeys = false
                forget()
            }
            .presentationDetents([.height(400), .large])
            .presentationBackgroundInteraction(.enabled)
            .presentationDragIndicator(.visible)
            .presentationBackground(Theme.surface)
            .presentationCornerRadius(26)
        }
    }

    @ViewBuilder private var notice: some View {
        if let incoming = connection.incoming {
            // Сообщение хозяина видно сразу, поверх экрана; ответить можно в разделе клавиш, в «Чате»
            Banner(text: "Хозяин: \(incoming)", symbol: "message.fill", color: Theme.mint)
                .transition(.move(edge: .top).combined(with: .opacity))
                .onTapGesture { showsKeys = true }
                .task(id: incoming) {
                    try? await Task.sleep(for: .seconds(8))
                    connection.clearIncoming()
                }
        } else if connection.ownerBusy {
            Banner(text: "Хозяин сейчас управляет сам — ваши нажатия ждут.", symbol: "person.fill")
                .transition(.opacity)
        } else if let note = connection.note {
            // Ход передачи файла; сам исчезает через несколько секунд
            Banner(text: note, symbol: "doc.fill")
                .task(id: note) {
                    try? await Task.sleep(for: .seconds(6))
                    connection.clearNote()
                }
        } else if connection.viewOnly {
            Banner(text: "Только просмотр: на компьютере отключено управление.", symbol: "eye.fill", color: .orange)
        } else if connection.inputBlocked {
            Banner(
                text: "Компьютер не выполняет нажатия. На Mac включите «Универсальный доступ» для ZenTap — это сообщение исчезнет само.",
                symbol: "hand.raised.fill", color: .orange
            )
        } else if showsName {
            // Короткое подтверждение, что связь есть; потом не мешает экрану
            HStack(spacing: 8) {
                Circle().fill(Theme.mint).frame(width: 8, height: 8)
                Text(pairing.name).font(.footnote.weight(.semibold)).lineLimit(1)
                Text("на связи").font(.footnote).foregroundStyle(Theme.mint)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(Theme.surface, in: .capsule)
            .overlay(Capsule().strokeBorder(Theme.hairline))
            .shadow(color: .black.opacity(0.4), radius: 14, y: 6)
            .padding(10)
            .transition(.opacity.combined(with: .move(edge: .top)))
            .accessibilityLabel("Подключено к \(pairing.name)")
        }
    }

    @ViewBuilder private var status: some View {
        switch connection.state {
        case .connected where connection.frame != nil:
            EmptyView()
        case .failed(let reason):
            VStack(spacing: 18) {
                Image(systemName: reason == Connection.kickedText || reason == Connection.deniedText ? "person.fill.xmark" : "wifi.exclamationmark")
                    .symbolEffect(.bounce, value: reason)
                    .font(.title2.weight(.semibold))
                    .foregroundStyle(Theme.indigo)
                    .frame(width: 60, height: 60)
                    .background(Theme.accent.opacity(0.22), in: .rect(cornerRadius: 16, style: .continuous))
                    .accessibilityHidden(true)
                Text(reason).multilineTextAlignment(.center)
                if reason != Connection.deniedText && reason != Connection.kickedText {
                    Text("Пробую подключиться снова…").font(.footnote).foregroundStyle(Theme.secondaryText)
                }
                Button(action: forget) {
                    Text("Войти заново").font(.headline).frame(maxWidth: .infinity, minHeight: 50)
                }
                .buttonStyle(KeyStyle())
            }
            .statusCard()
            .transition(.opacity.combined(with: .scale(scale: 0.94)))
        default:
            VStack(spacing: 18) {
                ZenMark().frame(width: 56).opacity(0.9).modifier(Spin())
                Text(connection.state == .waiting
                    ? "Ждём разрешения. Нажмите «Разрешить» в ZenTap на компьютере или на телефоне его хозяина."
                    : "Подключаюсь к «\(pairing.name)»…")
                    .multilineTextAlignment(.center)
                    .foregroundStyle(Theme.secondaryText)
                    .contentTransition(.opacity)
            }
            .statusCard()
            .accessibilityElement(children: .combine)
            .transition(.opacity.combined(with: .scale(scale: 0.94)))
        }
    }

    private var bar: some View {
        HStack(spacing: 8) {
            barButton(typing ? "keyboard.chevron.compact.down" : "keyboard", "Клавиатура", selected: typing) {
                typing.toggle()
            }
            barButton("doc.on.clipboard", "Вставить") {
                UIImpactFeedbackGenerator(style: .light).impactOccurred()
                connection.paste()
            }
            .disabled(connection.state != .connected)
            barButton("square.grid.2x2", "Кнопки", selected: showsKeys) { showsKeys.toggle() }
        }
        .padding(6)
        .background(Theme.surface, in: .rect(cornerRadius: 22, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(Theme.hairline))
        .padding(.horizontal, 10)
        .padding(.top, 8)
        .padding(.bottom, 4)
    }

    private func barButton(_ symbol: String, _ title: String, selected: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 4) {
                Image(systemName: symbol).font(.body.weight(.semibold)).frame(height: 22)
                Text(title).font(.caption.weight(.medium)).lineLimit(1).minimumScaleFactor(0.7)
            }
            .foregroundStyle(selected ? Theme.indigo : .white)
            .frame(maxWidth: .infinity, minHeight: 52)
            .background(selected ? Theme.accent.opacity(0.28) : .clear, in: .rect(cornerRadius: 16, style: .continuous))
            .contentShape(.rect)
        }
        .buttonStyle(BarStyle())
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

/// Выдвижной раздел со всеми остальными кнопками, жестами и настройками.
private struct KeysSheet: View {
    let connection: Connection
    let pairing: Pairing
    @Binding var directTouch: Bool
    let forget: () -> Void

    private let columns = [GridItem(.adaptive(minimum: 62), spacing: 6)]
    @State private var picksFile = false
    @State private var draft = ""

    private func sendDraft() {
        connection.say(draft)
        draft = ""
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 8) {
                    header("Чат с хозяином компьютера")
                    ForEach(connection.chat.suffix(3)) { line in
                        Text(line.text)
                            .font(.subheadline)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .foregroundStyle(line.mine ? Theme.onAccent : .white)
                            .background(line.mine ? Theme.accent : Theme.raised, in: .rect(cornerRadius: 14, style: .continuous))
                            .frame(maxWidth: .infinity, alignment: line.mine ? .trailing : .leading)
                            .transition(.scale(scale: 0.9, anchor: line.mine ? .bottomTrailing : .bottomLeading).combined(with: .opacity))
                            .accessibilityLabel(line.mine ? "Вы: \(line.text)" : "Хозяин: \(line.text)")
                    }
                    HStack(spacing: 6) {
                        TextField("Сообщение", text: $draft)
                            .submitLabel(.send)
                            .onSubmit(sendDraft)
                            .padding(.horizontal, 12)
                            .frame(minHeight: 44)
                            .background(Theme.field, in: .rect(cornerRadius: 12, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Theme.hairline))
                        Button("Отправить", systemImage: "arrow.up.circle.fill", action: sendDraft)
                            .labelStyle(.iconOnly)
                            .font(.title)
                            .tint(Theme.accent)
                            .frame(minWidth: 44, minHeight: 44)
                            .disabled(draft.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                }
                .animation(.smooth(duration: 0.25), value: connection.chat.count)
                .disabled(connection.state != .connected)

                ForEach(KeyGroup.allCases, id: \.self) { group in
                    VStack(alignment: .leading, spacing: 8) {
                        header(group.rawValue)
                        LazyVGrid(columns: columns, spacing: 6) {
                            ForEach(group.keys, id: \.name, content: keyButton)
                        }
                    }
                }
                .disabled(connection.state != .connected)

                VStack(alignment: .leading, spacing: 8) {
                    header("Звук")
                    Toggle(isOn: Binding(get: { connection.soundOn }, set: { connection.setSound($0) })) {
                        Label("Слушать компьютер", systemImage: connection.soundOn ? "speaker.wave.2.fill" : "speaker.slash")
                    }
                    .tint(Theme.mint)
                    .frame(minHeight: 44)
                    Text("Всё, что играет на компьютере, слышно на телефоне. Сам компьютер при этом звучать не перестаёт.")
                        .font(.footnote)
                        .foregroundStyle(Theme.secondaryText)
                }
                .disabled(connection.state != .connected)

                VStack(alignment: .leading, spacing: 8) {
                    header("Файлы")
                    HStack(spacing: 6) {
                        fileButton("Отправить на компьютер", "arrow.up.doc") { picksFile = true }
                        fileButton(connection.remoteFiles.first.map { "Забрать «\($0)»" } ?? "Забрать с компьютера", "arrow.down.doc") {
                            connection.fetchFiles()
                        }
                        .disabled(connection.remoteFiles.isEmpty)
                    }
                    // Раздел закрывает экран с уведомлением, поэтому ход передачи виден и здесь
                    Text(connection.note ?? (connection.remoteFiles.isEmpty
                        ? "Чтобы забрать файл, скопируйте его на компьютере: выделите и нажмите «Копировать». Текст копировать и вставлять можно сразу — буфер обмена общий."
                        : "Файл скопирован на компьютере и готов к передаче."))
                        .font(.footnote)
                        .foregroundStyle(connection.note == nil ? Theme.secondaryText : Theme.mint)
                }
                .disabled(connection.state != .connected || connection.viewOnly)
                .fileImporter(isPresented: $picksFile, allowedContentTypes: [.item]) { result in
                    if case .success(let url) = result {
                        Task { await connection.upload(url) }
                    }
                }

                VStack(alignment: .leading, spacing: 8) {
                    header("Управление")
                    Picker("Управление", selection: $directTouch) {
                        Text("Трекпад").tag(false)
                        Text("Касание").tag(true)
                    }
                    .pickerStyle(.segmented)
                    Text(directTouch ? "Курсор прыгает туда, куда вы коснулись экрана." : "Экран работает как трекпад ноутбука: палец двигает курсор.")
                        .font(.footnote)
                        .foregroundStyle(Theme.secondaryText)
                }

                VStack(alignment: .leading, spacing: 10) {
                    header("Жесты")
                    ForEach(Self.gestures, id: \.0) { symbol, text in
                        Label(text, systemImage: symbol).font(.subheadline)
                    }
                }

                Button(role: .destructive, action: forget) {
                    Label("Отключиться от «\(pairing.name)»", systemImage: "rectangle.portrait.and.arrow.right")
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(Color.red.opacity(0.12), in: .rect(cornerRadius: Theme.corner, style: .continuous))
                        .contentShape(.rect)
                }
            }
            .padding(.horizontal, 14)
            .padding(.top, 26)
            .padding(.bottom, 20)
        }
    }

    private static let gestures = [
        ("hand.point.up.left", "Касание — клик, два касания — двойной клик"),
        ("hand.tap", "Удержание или касание двумя пальцами — правый клик"),
        ("hand.draw", "Касание и сразу удержание — перетаскивание"),
        ("arrow.up.and.down", "Два пальца — прокрутка"),
        ("arrow.up.left.and.arrow.down.right", "Щипок — масштаб"),
        ("keyboard", "Касание тремя пальцами — клавиатура"),
    ]

    private func header(_ title: String) -> some View {
        Text(title)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(.white)
            .accessibilityAddTraits(.isHeader)
    }

    private func fileButton(_ title: String, _ symbol: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(title, systemImage: symbol)
                .font(.subheadline.weight(.medium))
                .lineLimit(2)
                .minimumScaleFactor(0.8)
                .multilineTextAlignment(.leading)
                .padding(.horizontal, 10)
                .frame(maxWidth: .infinity, minHeight: 56)
        }
        .buttonStyle(KeyStyle())
    }

    private func keyButton(_ key: PanelKey) -> some View {
        Button {
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            if key.name == "paste" { connection.paste() } else { connection.key(key.name) }
        } label: {
            VStack(spacing: 3) {
                // У клавиши Esc нет понятного значка
                Group {
                    if key.symbol == "esc" { Text("esc") } else { Image(systemName: key.symbol) }
                }
                .font(.body.weight(.medium))
                .frame(height: 22)
                Text(key.title)
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(Theme.secondaryText)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
                    .padding(.horizontal, 4)
            }
            .frame(maxWidth: .infinity, minHeight: 56)
        }
        .buttonStyle(KeyStyle())
        .buttonRepeatBehavior(key.repeats ? .enabled : .disabled)
        .accessibilityLabel(key.title)
    }
}

private struct PanelKey {
    let title: String
    let symbol: String
    /// Имя команды, которое понимает компьютер.
    let name: String
    /// Повторять, пока кнопку держат.
    var repeats = false
}

private enum KeyGroup: String, CaseIterable {
    case keys = "Клавиши"
    case edit = "Правка"
    case media = "Медиа"

    var keys: [PanelKey] {
        switch self {
        case .keys: [
            PanelKey(title: "Закрыть", symbol: "esc", name: "esc"),
            PanelKey(title: "Tab", symbol: "arrow.right.to.line", name: "tab", repeats: true),
            PanelKey(title: "Стереть", symbol: "delete.left", name: "backspace", repeats: true),
            PanelKey(title: "Ввод", symbol: "return", name: "enter"),
            PanelKey(title: "Поиск", symbol: "magnifyingglass", name: "search"),
            PanelKey(title: "Влево", symbol: "arrow.left", name: "left", repeats: true),
            PanelKey(title: "Вверх", symbol: "arrow.up", name: "up", repeats: true),
            PanelKey(title: "Вниз", symbol: "arrow.down", name: "down", repeats: true),
            PanelKey(title: "Вправо", symbol: "arrow.right", name: "right", repeats: true),
            PanelKey(title: "Все окна", symbol: "rectangle.3.group", name: "windows"),
        ]
        case .edit: [
            PanelKey(title: "Выделить", symbol: "character.textbox", name: "all"),
            PanelKey(title: "Копировать", symbol: "doc.on.doc", name: "copy"),
            PanelKey(title: "Вырезать", symbol: "scissors", name: "cut"),
            PanelKey(title: "Вставить", symbol: "doc.on.clipboard", name: "paste"),
            PanelKey(title: "Шаг назад", symbol: "arrow.uturn.backward", name: "undo", repeats: true),
        ]
        case .media: [
            PanelKey(title: "Пред. трек", symbol: "backward.fill", name: "prev"),
            PanelKey(title: "Пуск/пауза", symbol: "playpause.fill", name: "play"),
            PanelKey(title: "След. трек", symbol: "forward.fill", name: "next"),
            PanelKey(title: "Тише", symbol: "speaker.minus.fill", name: "voldown", repeats: true),
            PanelKey(title: "Без звука", symbol: "speaker.slash.fill", name: "mute"),
            PanelKey(title: "Громче", symbol: "speaker.plus.fill", name: "volup", repeats: true),
        ]
        }
    }
}
