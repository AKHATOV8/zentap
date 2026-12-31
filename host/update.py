"""Номер версии ZenTap, проверка, не вышла ли новая, и её установка."""
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
import subprocess
import sys
import urllib.request

VERSION = "1.10.0"  # меняет release.command — вручную не править
HOME = "https://github.com/AKHATOV8/zentap/"
LATEST = "https://api.github.com/repos/AKHATOV8/zentap/releases/latest"
FILE = "ZenTap.dmg" if sys.platform == "darwin" else "ZenTap-Setup.exe"


def numbers(version):
    return tuple(int(part) for part in version.lstrip("v").split("."))


def _fetch():
    if sys.platform == "darwin":  # у собранной программы на Mac нет своего списка доверенных сертификатов, у curl он системный
        return subprocess.run(["/usr/bin/curl", "-fsSL", "-m", "10", "-A", "ZenTap", LATEST], capture_output=True, timeout=15).stdout
    request = urllib.request.Request(LATEST, headers={"User-Agent": "ZenTap"})
    return urllib.request.urlopen(request, timeout=10).read()


def check():
    """(версия, ссылка для скачивания, что нового, размер файла, контрольная сумма), если вышла версия новее этой; иначе None. Нет сети — тоже None."""
    try:
        release = json.loads(_fetch())
        version = release["tag_name"].lstrip("v")
        if numbers(version) <= numbers(VERSION):
            return None
        files = [asset for asset in release["assets"] if asset["name"] == FILE]
        link = files[0]["browser_download_url"] if files else release["html_url"]
        size, digest = (files[0].get("size", 0), files[0].get("digest") or "") if files else (0, "")
        # Открываем только страницы своего хранилища: ответ сети не должен увести на чужой сайт
        notes = " ".join(str(release.get("body") or "").split())[:300]  # описание выпуска одной строкой
        return (version, link, notes, size, digest) if link.startswith(HOME) else None
    except Exception:  # shortcut: любая ошибка сети или ответа — просто «обновлений нет», следующая проверка через 15 минут
        return None


_file = None  # куда сейчас скачивается обновление


def downloaded():
    """Сколько байт обновления уже скачано: окно показывает по этому ход загрузки."""
    try:
        return _file.stat().st_size
    except (AttributeError, OSError):
        return 0


def automatic(release):
    """Можно ли поставить это обновление самим: нужна установленная программа, прямой файл и его контрольная сумма."""
    return bool(getattr(sys, "frozen", False) and release[1].endswith("/" + FILE) and release[4].startswith("sha256:"))


def install_now(release, guests, viewing, tried):
    """Ставить ли новую версию самой, без нажатия: только когда это никому не помешает и ещё не пробовали."""
    return bool(release) and automatic(release) and not tried and not guests and not viewing


def team(app):
    """Чьей подписью подписана программа Mac; пусто — подписи нет или она испорчена."""
    if subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], capture_output=True).returncode:
        return ""
    lines = subprocess.run(["/usr/bin/codesign", "-dv", str(app)], capture_output=True, text=True).stderr.splitlines()
    found = [line.split("=", 1)[1] for line in lines if line.startswith("TeamIdentifier=")]
    return found[0] if found and found[0] != "not set" else ""


def prepare(release, app=None):
    """Скачивает и проверяет обновление; возвращает то, что нужно передать в launch. Ошибка — исключение.

    Файл принимается, только если его контрольная сумма совпала с объявленной в выпуске.
    На Mac новая программа должна быть подписана той же подписью, что и установленная.
    """
    global _file
    for old in Path(tempfile.gettempdir()).glob("zentap-update-*"):  # прошлые обновления своё отработали
        shutil.rmtree(old, ignore_errors=True)
    folder = Path(tempfile.mkdtemp(prefix="zentap-update-"))
    _file = folder / FILE
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/curl", "-fsSL", "-m", "900", "-A", "ZenTap", "-o", str(_file), release[1]], check=True)
    else:
        urllib.request.urlretrieve(release[1], _file)
    with open(_file, "rb") as file:
        if "sha256:" + hashlib.file_digest(file, "sha256").hexdigest() != release[4]:
            raise ValueError("контрольная сумма обновления не совпала")
    if sys.platform != "darwin":
        return _file
    app = Path(app or sys.executable).resolve()
    app = app if app.suffix == ".app" else app.parents[2]  # .../ZenTap.app/Contents/MacOS/ZenTap
    mount, new = folder / "disk", app.with_name(app.name + ".new")
    subprocess.run(["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-quiet", "-mountpoint", str(mount), str(_file)], check=True)
    try:
        if not team(app) or team(mount / "ZenTap.app") != team(app):
            raise ValueError("обновление подписано не той подписью")
        subprocess.run(["/bin/rm", "-rf", str(new)], check=True)
        subprocess.run(["/usr/bin/ditto", str(mount / "ZenTap.app"), str(new)], check=True)
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", str(mount)])
    return app


MAC_SWAP = """#!/bin/sh
# $1 — номер закрывающейся программы, $2 — программа (уже новая), $3 — открыть ли её
while kill -0 "$1" 2>/dev/null; do sleep 0.2; done
rm -rf "$2.old"
[ "$3" = open ] && open "$2"
"""
WINDOWS_SWAP = """@echo off
rem %1 - installer, %2 - program to start afterwards
ping -n 3 127.0.0.1 >nul
start /wait "" "%~1" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
if exist "%LOCALAPPDATA%\\Programs\\ZenTap\\ZenTap.exe" (start "" "%LOCALAPPDATA%\\Programs\\ZenTap\\ZenTap.exe") else (start "" "%~2")
"""


def fresh_environment():
    """Окружение для запуска новой версии без служебных переменных собранной программы.

    С ними новая ZenTap.exe считает себя частью старой и ищет свои файлы в её временной папке,
    уже удалённой: «Failed to load Python DLL».
    """
    return {name: value for name, value in os.environ.items() if not name.upper().startswith(("_PYI_", "_MEIPASS"))} | {"PYINSTALLER_RESET_ENVIRONMENT": "1"}


def launch(ready, pid=None, reopen=True):
    """Запускает замену программы; сразу после этого программа должна закрыться — замена её ждёт.

    На Mac сама замена делается здесь же, до закрытия: если система её не разрешит, будет исключение,
    и старая программа останется на месте — а не молчаливый перезапуск той же версии.
    """
    folder = Path(tempfile.mkdtemp(prefix="zentap-swap-"))
    if sys.platform == "darwin":
        new, old = ready.with_name(ready.name + ".new"), ready.with_name(ready.name + ".old")
        subprocess.run(["/bin/rm", "-rf", str(old)])
        os.rename(ready, old)  # работающей программе это не мешает: её файлы остаются открытыми
        try:
            os.rename(new, ready)
        except OSError:
            os.rename(old, ready)
            raise
        script = folder / "swap.sh"
        script.write_text(MAC_SWAP)
        return subprocess.Popen(["/bin/sh", str(script), str(pid or os.getpid()), str(ready), "open" if reopen else "stay"], start_new_session=True)
    script = folder / "swap.bat"
    script.write_text(WINDOWS_SWAP, encoding="ascii")
    return subprocess.Popen(["cmd", "/c", str(script), str(ready), sys.executable], env=fresh_environment(), creationflags=subprocess.CREATE_NO_WINDOW)
