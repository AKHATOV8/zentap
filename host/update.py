"""Номер версии ZenTap и проверка, не вышла ли новая."""
import json
import subprocess
import sys
import urllib.request

VERSION = "1.3.0"  # меняет release.command — вручную не править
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
    """(версия, ссылка для скачивания, что нового), если вышла версия новее этой; иначе None. Нет сети — тоже None."""
    try:
        release = json.loads(_fetch())
        version = release["tag_name"].lstrip("v")
        if numbers(version) <= numbers(VERSION):
            return None
        links = [asset["browser_download_url"] for asset in release["assets"] if asset["name"] == FILE]
        link = (links + [release["html_url"]])[0]
        # Открываем только страницы своего хранилища: ответ сети не должен увести на чужой сайт
        notes = " ".join(str(release.get("body") or "").split())[:300]  # описание выпуска одной строкой
        return (version, link, notes) if link.startswith(HOME) else None
    except Exception:  # shortcut: любая ошибка сети или ответа — просто «обновлений нет», следующая проверка через 6 часов
        return None
