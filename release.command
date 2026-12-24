#!/bin/bash
# Выпуск новой версии ZenTap: ./release.command 1.2.0 "Что нового одной-двумя фразами"
# Текст «что нового» приложения показывают в уведомлении об обновлении.
# Ставит номер версии везде, проверяет, собирает Mac и iPhone, выкладывает выпуск; Windows дособирает GitHub.
cd "$(dirname "$0")" || exit 1
V="$1"
NOTES="$2"
[ -n "$NOTES" ] || { echo "Добавьте, что нового: ./release.command 1.2.0 \"Что исправлено и добавлено\""; exit 1; }
echo "$V" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || { echo "Укажите номер версии, например: ./release.command 1.2.0"; exit 1; }
sed -i '' "s/^VERSION = \"[0-9.]*\"/VERSION = \"$V\"/" host/update.py
sed -i '' "s/^AppVersion=.*/AppVersion=$V/" host/installer.iss
sed -i '' "s/MARKETING_VERSION: \".*\"/MARKETING_VERSION: \"$V\"/" ios/project.yml
grep -q "VERSION = \"$V\"" host/update.py && grep -q "AppVersion=$V" host/installer.iss && grep -q "MARKETING_VERSION: \"$V\"" ios/project.yml || { echo "Номер версии не встал во все файлы."; exit 1; }
(cd host && .venv/bin/python -m unittest) || exit 1
host/build_app.command || exit 1
(cd ios && xcodegen generate -q && xcodebuild -project ZenTap.xcodeproj -scheme ZenTap -configuration Release \
  -destination 'generic/platform=iOS' -derivedDataPath build CODE_SIGNING_ALLOWED=NO -quiet build) || exit 1
rm -rf ios/build/ipa && mkdir -p ios/build/ipa/Payload && cp -R ios/build/Build/Products/Release-iphoneos/ZenTap.app ios/build/ipa/Payload/ || exit 1
(cd ios/build/ipa && zip -qry ZenTap-unsigned.ipa Payload) && cp ios/build/ipa/ZenTap-unsigned.ipa host/dist/ || exit 1
git add -A && git commit -q -m "ZenTap $V"
git push -q origin main || exit 1
gh release create "v$V" host/dist/ZenTap.dmg host/dist/ZenTap-unsigned.ipa --title "ZenTap $V" \
  --notes "$NOTES" || exit 1
echo "Готово: версия $V выложена."
