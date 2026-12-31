"""Проверка окон вручную: python gui_check.py. Открывает главное окно со всеми разделами и окно управления
на пустой временной папке, нажимает кнопки и проверяет, что ни одна не обрезана и не налезает на соседнюю.
Не в test_zentap.py: открывает настоящие окна и запускает приём подключений."""
import collections, io, json, sys, tempfile, tkinter.font as tkfont
from pathlib import Path

import zentap

zentap.DATA = Path(tempfile.mkdtemp(prefix="zentap-check-"))
zentap.save_json(zentap.DATA / "devices.json", {"sample": "iPhone"})
import app
from PIL import Image

CONTROLS = (app.Button, app.Switch, app.Toggle, app.Pill, app.NavItem)
problems = []


class Fake:  # вместо подключения к другому компьютеру
    number, address, view_only, input_blocked, owner_busy, connected, listening = 100276, "192.168.1.20", False, False, False, True, False
    chat, remote_files, note, ask, clip, error, said = [], [], "", None, None, "", []

    patches = collections.deque()

    def __init__(self):
        data = io.BytesIO()
        Image.new("RGB", (640, 360), "#16213a").save(data, "JPEG")
        self.frame = data.getvalue()

    def is_alive(self): return True
    def send(self, command): pass
    def close(self): pass
    def listen(self, on): self.listening = on
    def say(self, text): self.said.append(text)


def walk(widget):
    yield widget
    for child in widget.winfo_children():
        if not isinstance(child, app.tk.Toplevel):
            yield from walk(child)


def box(w):
    return w.winfo_rootx(), w.winfo_rooty(), w.winfo_rootx() + w.winfo_width(), w.winfo_rooty() + w.winfo_height()


def layout(window, name):
    """Каждая кнопка видна целиком, не уже своей надписи и не пересекается с соседними."""
    window.update()
    shown = [w for w in walk(window) if isinstance(w, CONTROLS) and w.winfo_viewable()]  # viewable: в скрытом разделе кнопки числятся показанными
    wx1, wy1, wx2, wy2 = box(window)
    for w in shown:
        x1, y1, x2, y2 = box(w)
        label = getattr(w, "text", type(w).__name__)
        fills = isinstance(w, app.Button) and not w.quiet  # главная кнопка тянется по ширине карточки, её мерим по надписи
        if not fills and (w.winfo_width() < w.winfo_reqwidth() or w.winfo_height() < w.winfo_reqheight()):
            problems.append(f"{name}: «{label}» сжата до {w.winfo_width()}x{w.winfo_height()}, нужно {w.winfo_reqwidth()}x{w.winfo_reqheight()}")
        if x1 < wx1 or y1 < wy1 or x2 > wx2 or y2 > wy2:
            problems.append(f"{name}: «{label}» выходит за край окна")
        if isinstance(w, app.Button):
            need = tkfont.Font(font=(app.FONT, 13) if w.quiet else (app.FONT, 13, "bold")).measure(w.text) + 12
            if need > w.winfo_width():
                problems.append(f"{name}: надпись «{label}» шире кнопки ({need} > {w.winfo_width()})")
    for card in walk(window):  # карточка целиком в окне: иначе её низ обрезан
        if isinstance(card, app.Panel) and card.winfo_viewable() and box(card)[3] > wy2:
            problems.append(f"{name}: карточка уходит под нижний край окна на {box(card)[3] - wy2}")
    for i, a in enumerate(shown):
        for b in shown[i + 1:]:
            ax1, ay1, ax2, ay2 = box(a)
            bx1, by1, bx2, by2 = box(b)
            if ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2:
                problems.append(f"{name}: «{getattr(a, 'text', a)}» налезает на «{getattr(b, 'text', b)}»")
    if window.winfo_height() > window.winfo_screenheight() - 60:
        problems.append(f"{name}: окно выше экрана ({window.winfo_height()})")
    return shown


def expect(ok, text):
    if not ok:
        problems.append(text)


def named(controls, text):
    return next(w for w in controls if getattr(w, "text", None) == text)


def run():
    main = app.Main()
    controls = layout(main, "Главное окно")
    expect(sum(1 for w in controls if getattr(w, "text", "") == "↻") == 2, "Главное окно: нет двух кнопок обновления")
    expect(sum(1 for w in controls if getattr(w, "text", "") == "Копировать") == 2, "Главное окно: нет двух кнопок «Копировать»")
    refresh_id, refresh_password = [w for w in controls if getattr(w, "text", "") == "↻"]
    was_id, was = main.id_field.get(), main.password_field.get()
    seen = set()
    for _ in range(4):  # новый случайный пароль может совпасть с прежним, но не четыре раза подряд
        refresh_password.action()
        seen.add(main.password_field.get())
        expect(main.password_field.get().replace(" ", "").isdigit() and len(main.password_field.get()) == len(was), "Обновление пароля: не те цифры или длина")
        expect((zentap.DATA / "password").read_text() == main.password_field.get().replace(" ", ""), "Обновление пароля: на диске другой пароль")
    expect(seen != {was}, "Обновление пароля: пароль не меняется")
    refresh_id.action()
    expect(main.id_field.get() != was_id and len(main.id_field.get()) == 11, "Обновление ID: номер не сменился")
    expect(main.id_field.get() == zentap.show_id(zentap.permanent_id(zentap.credentials(zentap.DATA)[2])), "Обновление ID: на диске другой")
    main.update()
    expect(main.id_field.xview() == (0.0, 1.0), "Обновление ID: номер не помещается в поле")
    layout(main, "Главное окно с новым ID")
    zentap.internet_id = lambda folder, found: 1684366951  # окно перечитывает адреса каждые 5 секунд
    main.far = 1684366951  # как будто включён Tailscale: появляется строка «ID через интернет»
    main._show_far()
    layout(main, "Главное окно с ID через интернет")
    expect("1 684 366 951" in main.far_note["text"], "ID через интернет не показан")
    main._copy_far()
    expect(main.clipboard_get() == "1684366951", "ID через интернет не скопирован")
    for page in ("devices", "chat", "settings", "link"):  # каждый раздел открывается из меню слева
        main.nav[page].action()
        layout(main, f"Раздел {page}")
        expect(main.pages[page].winfo_ismapped() and main.nav[page].on, f"Меню: раздел «{page}» не открылся")

    main.open("settings")
    settings = main.settings
    controls = layout(main, "Настройки")
    toggles = [w for w in controls if isinstance(w, app.Toggle)]
    expect(len(toggles) == 4, f"Настройки: выключателей {len(toggles)}, а не 4")
    saved = lambda: zentap.load_json(zentap.DATA / "settings.json", {})
    for toggle, key in zip((toggles[0], toggles[1], toggles[3]), ("confirm", "view_only", "auto_update")):  # третий — автозапуск: меняет систему, не трогаем
        before = bool(toggle.on)
        toggle.flip()
        main.update()
        expect(saved().get(key) == (not before), f"Настройки: «{key}» не сохранилась")
        toggle.flip()
        main.update()
        expect(saved().get(key) == before, f"Настройки: «{key}» не вернулась")
    expect(main.auto is True, "Настройки: самообновление не вернулось в окно")
    quality, length = [w for w in controls if isinstance(w, app.Switch)]
    quality.choose(2)
    expect(saved().get("quality") == list(zentap.QUALITY)[2], "Настройки: качество не сохранилось")
    quality.choose(1)
    length.choose(1)
    expect(len(main.password_field.get().replace(" ", "")) == 6, "Длина пароля: «6 цифр» не дала шесть цифр")
    refresh_password.action()
    expect(len(main.password_field.get().replace(" ", "")) == 6, "Обновление пароля: потеряло длину 6")
    length.choose(0)
    settings.password.insert(0, "12ab")
    named(controls, "Сохранить").action()
    expect("без букв" in settings.problem["text"], "Настройки: неверный пароль не отклонён")
    layout(main, "Настройки с ошибкой")
    settings.password.delete(0, "end")
    settings.password.insert(0, "2468")
    named(controls, "Сохранить").action()
    expect(main.password_field.get() == "2468" and "сохранён" in settings.problem["text"], "Настройки: свой пароль не применился")
    layout(main, "Настройки после пароля")

    main.open("devices")
    named(layout(main, "Устройства"), "Забыть все").action()
    expect(zentap.load_json(zentap.DATA / "devices.json", None) == {}, "Устройства: знакомые не забыты")
    main.open("link")
    main._show_guests([{"name": "iPhone с очень длинным названием устройства", "address": "192.168.1.24", "device": "a"}, {"name": "Ноутбук", "address": "192.168.1.30", "device": "b"}])
    controls = layout(main, "Устройства с подключёнными")
    expect(main.pages["devices"].winfo_ismapped(), "Устройства: раздел не открылся сам при подключении")
    expect(sum(1 for w in controls if getattr(w, "text", "") == "Запретить вход") == 2, "Устройства: нет кнопок для двух устройств")
    named(controls, "Написать").action()
    layout(main, "Чат")
    expect(main.pages["chat"].winfo_ismapped(), "Устройства: «Написать» не открыла чат")
    main._show_guests([])
    main.open("link")
    layout(main, "Главное окно в конце")

    session = Fake()
    viewer = app.Viewer(main, session)
    for size in ("700x400", "1100x640"):  # первое меньше допустимого: окно само останется 1000x520
        viewer.geometry(size)
        controls = layout(viewer, f"Окно управления {size}")
    for text in ("Отправить файл", "Забрать файл", "Чат", "Отключиться", "Звук выключен"):
        expect(any(getattr(w, "text", "") == text for w in controls), f"Окно управления: нет кнопки «{text}»")
    red = io.BytesIO()
    Image.new("RGB", (20, 10), "#ff0000").save(red, "JPEG")
    session.patches = collections.deque([b"P" + app.struct.pack(">4H", 100, 50, 20, 10) + red.getvalue()])
    viewer._tick()
    expect(viewer.last.getpixel((110, 55))[0] > 200 and viewer.last.getpixel((90, 55))[0] < 60, "Окно управления: кусочек экрана не вклеился на место")
    viewer.sound.action()
    viewer._tick()
    expect(session.listening and viewer.sound.text == "Звук включён", "Окно управления: звук не включился")
    viewer.fetch.action()
    viewer._tick()
    expect("скопируйте файл" in viewer.note["text"], "Окно управления: «Забрать файл» без файла не подсказывает")
    for flag, word in (("view_only", "Только просмотр"), ("input_blocked", "Нажатия не идут"), ("owner_busy", "Хозяин занят")):
        setattr(session, flag, True)
        viewer._tick()
        layout(viewer, f"Окно управления: {word}")
        expect(word in viewer.state.shown[0], f"Окно управления: состояние «{word}» не показано")
        setattr(session, flag, False)
    named(controls, "Чат").action()
    viewer.update()
    expect(viewer.chat_window.winfo_exists(), "Окно управления: чат не открылся")
    layout(viewer.chat_window, "Чат")
    named(controls, "Отключиться").action()
    expect(not viewer.winfo_exists(), "Окно управления: «Отключиться» не закрыло окно")
    main.host.terminate()
    print("\n".join(problems) if problems else "Все проверки пройдены.")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    run()
