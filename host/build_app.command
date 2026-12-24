#!/bin/bash
# Собирает ZenTap для Mac. Результат: dist/ZenTap.dmg (установщик) и dist/ZenTap.app
cd "$(dirname "$0")" || exit 1
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt pyinstaller==6.22.3 || exit 1
.venv/bin/pyinstaller --noconfirm --windowed --name ZenTap --icon icons/ZenTap.icns --add-data icons:icons \
  --osx-bundle-identifier com.akhatov.zentap.mac --log-level WARN app.py || exit 1
# Номер версии в самом приложении: без этого Finder показывает «0.0.0»
V=$(sed -n 's/^VERSION = "\(.*\)".*/\1/p' update.py)
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $V" dist/ZenTap.app/Contents/Info.plist || exit 1
# Постоянная подпись: без неё macOS после каждого обновления считает программу новой и заново просит разрешения
if security find-identity -v -p codesigning | grep -q "Apple Development"; then
  codesign --force --deep -s "Apple Development" dist/ZenTap.app || exit 1
fi
# Установщик: образ диска с приложением и ярлыком папки «Программы»
rm -rf build/dmg dist/ZenTap.dmg && mkdir -p build/dmg && cp -R dist/ZenTap.app build/dmg/ && ln -s /Applications build/dmg/Applications || exit 1
hdiutil create -quiet -volname ZenTap -srcfolder build/dmg -format UDZO dist/ZenTap.dmg || exit 1
rm -rf build/dmg
echo "Готово: $(pwd)/dist/ZenTap.dmg"
