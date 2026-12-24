import SwiftUI

@main
struct ZenTapApp: App {
    var body: some Scene {
        WindowGroup {
            RootView().preferredColorScheme(.dark).fontDesign(.rounded).tint(Theme.indigo)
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
            } else {
                WelcomeView(connect: use)
            }
        }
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
    @FocusState private var focus: Field?

    var body: some View {
        ScrollView {
            VStack(spacing: 28) {
                VStack(spacing: 14) {
                    ZenMark()
                        .frame(width: 96)
                        .background { Circle().fill(Theme.accent.opacity(0.45)).blur(radius: 44) }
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
                                .foregroundStyle(.white)
                        }
                    } else {
                        Text("Версия \(Update.current)").font(.footnote).foregroundStyle(Theme.secondaryText)
                    }
                }
                .task { fresh = await Update.latest() }

                VStack(alignment: .leading, spacing: 16) {
                    field("ID компьютера", prompt: "123 456", text: $id, focus: .id)
                        .keyboardType(.numberPad)
                    field("Пароль", prompt: "1234", text: $password, focus: .password)
                        .keyboardType(.numberPad)
                        .submitLabel(.go)
                        .onSubmit(enter)
                    if let problem {
                        Label(problem, systemImage: "exclamationmark.circle.fill")
                            .font(.footnote)
                            .foregroundStyle(.orange)
                    }
                    Button(action: enter) {
                        Group {
                            if isBusy { ProgressView().tint(.white) } else { Text("Подключиться") }
                        }
                        .font(.headline)
                        .frame(maxWidth: .infinity, minHeight: 52)
                    }
                    .buttonStyle(KeyStyle(selected: true))
                    .disabled(isBusy || id.isEmpty || password.isEmpty)
                }
                .padding(18)
                .background(Theme.surface, in: .rect(cornerRadius: 22, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(Theme.hairline))

                Text("ID и пароль показывает ZenTap на компьютере. Телефон и компьютер должны быть в одной сети Wi-Fi. Можно и просто навести «Камеру» на QR-код.")
                    .font(.footnote)
                    .foregroundStyle(Theme.secondaryText)
                    .multilineTextAlignment(.center)
            }
            .padding(24)
            .frame(maxWidth: 480)
            .frame(maxWidth: .infinity)
        }
        .defaultScrollAnchor(.center)
        .scrollDismissesKeyboard(.interactively)
        .background(Theme.ink)
    }

    private func field(_ title: String, prompt: String, text: Binding<String>, focus field: Field) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.subheadline.weight(.medium)).foregroundStyle(Theme.secondaryText)
            TextField(title, text: text, prompt: Text(prompt).foregroundStyle(Theme.secondaryText.opacity(0.5)))
                .font(.title3.monospaced())
                .autocorrectionDisabled()
                .focused($focus, equals: field)
                .padding(.horizontal, 14)
                .frame(minHeight: 52)
                .background(Theme.raised, in: .rect(cornerRadius: Theme.corner, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: Theme.corner, style: .continuous)
                        .strokeBorder(focus == field ? Theme.indigo : Theme.hairline))
        }
    }

    private func enter() {
        guard !isBusy, !id.isEmpty, !password.isEmpty else { return }
        focus = nil
        problem = nil
        isBusy = true
        Task {
            switch await Pairing.enter(id: id, password: password) {
            case .success(let pairing): connect(pairing)
            case .failure(.badID): problem = "Проверьте ID: это число из окна ZenTap на компьютере."
            case .failure(.unreachable): problem = "Компьютер с таким ID не отвечает. Проверьте ID, что ZenTap на нём запущен и что вы в одной сети Wi-Fi."
            }
            isBusy = false
        }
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
            .presentationDetents([.height(330), .large])
            .presentationBackgroundInteraction(.enabled)
            .presentationDragIndicator(.visible)
            .presentationBackground(Theme.surface)
            .presentationCornerRadius(26)
        }
    }

    @ViewBuilder private var notice: some View {
        if let note = connection.note {
            // Ход передачи файла; сам исчезает через несколько секунд
            Label(note, systemImage: "doc.fill")
                .font(.footnote.weight(.medium))
                .padding(14)
                .background(Theme.raised, in: .rect(cornerRadius: 18, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).strokeBorder(Theme.hairline))
                .padding(10)
                .task(id: note) {
                    try? await Task.sleep(for: .seconds(6))
                    connection.clearNote()
                }
        } else if connection.viewOnly {
            Label("Только просмотр: на компьютере отключено управление.", systemImage: "eye.fill")
                .font(.footnote.weight(.medium))
                .padding(14)
                .background(Theme.raised, in: .rect(cornerRadius: 18, style: .continuous))
                .padding(10)
        } else if connection.inputBlocked {
            Label(
                "Компьютер не выполняет нажатия. На Mac включите «Универсальный доступ» для ZenTap — это сообщение исчезнет само.",
                systemImage: "hand.raised.fill"
            )
            .font(.footnote.weight(.medium))
            .padding(14)
            .background(.orange, in: .rect(cornerRadius: 18, style: .continuous))
            .foregroundStyle(.black)
            .padding(10)
        } else if showsName {
            // Короткое подтверждение, что связь есть; потом не мешает экрану
            HStack(spacing: 8) {
                Circle().fill(Theme.mint).frame(width: 8, height: 8)
                Text(pairing.name).font(.footnote.weight(.semibold)).lineLimit(1)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(Theme.raised, in: .capsule)
            .overlay(Capsule().strokeBorder(Theme.hairline))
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
                Image(systemName: "wifi.exclamationmark")
                    .font(.title)
                    .foregroundStyle(Theme.indigo)
                    .frame(width: 72, height: 72)
                    .background(Theme.raised, in: .circle)
                    .accessibilityHidden(true)
                Text(reason).multilineTextAlignment(.center)
                if reason != Connection.deniedText {
                    Text("Пробую подключиться снова…").font(.footnote).foregroundStyle(Theme.secondaryText)
                }
                Button("Войти заново", role: .destructive, action: forget)
                    .buttonStyle(.bordered)
                    .buttonBorderShape(.capsule)
            }
            .padding(28)
            .frame(maxWidth: 420)
        default:
            VStack(spacing: 18) {
                ZenMark().frame(width: 56).opacity(0.9)
                ProgressView()
                Text(connection.state == .waiting
                    ? "Ждём разрешения. Нажмите «Разрешить» в ZenTap на компьютере или на телефоне его хозяина."
                    : "Подключаюсь к «\(pairing.name)»…")
                    .multilineTextAlignment(.center)
                    .foregroundStyle(Theme.secondaryText)
                    .padding(.horizontal, 28)
            }
            .accessibilityElement(children: .combine)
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
        .padding(.horizontal, 10)
        .padding(.top, 10)
        .padding(.bottom, 6)
        .background(Theme.surface)
        .overlay(alignment: .top) { Theme.hairline.frame(height: 1) }
    }

    private func barButton(_ symbol: String, _ title: String, selected: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 6) {
                Image(systemName: symbol)
                Text(title).lineLimit(1).minimumScaleFactor(0.7)
            }
            .font(.subheadline.weight(.semibold))
            .frame(maxWidth: .infinity, minHeight: 50)
        }
        .buttonStyle(KeyStyle(selected: selected))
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

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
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
                    .tint(Theme.accent)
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

                Button("Отключиться от «\(pairing.name)»", systemImage: "rectangle.portrait.and.arrow.right", role: .destructive, action: forget)
                    .frame(maxWidth: .infinity, minHeight: 44)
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
        Text(title.uppercased())
            .font(.caption.weight(.semibold))
            .foregroundStyle(Theme.secondaryText)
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
