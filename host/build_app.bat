@echo off
chcp 65001 >nul
rem Собирает ZenTap.exe для Windows. Результат: dist\ZenTap-Setup.exe (установщик) и dist\ZenTap.exe
cd /d "%~dp0"
if not exist .venv py -3 -m venv .venv || goto :fail
.venv\Scripts\pip install -q -r requirements.txt pyinstaller==6.22.3 || goto :fail
.venv\Scripts\pyinstaller --noconfirm --onefile --windowed --name ZenTap --icon icons\ZenTap.ico --add-data icons:icons --collect-data soundcard --hidden-import _cffi_backend --log-level WARN app.py || goto :fail
set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% (
  echo Готово: %cd%\dist\ZenTap.exe
  echo Чтобы получить установщик, поставьте Inno Setup командой: winget install JRSoftware.InnoSetup
  echo и запустите этот файл ещё раз.
  pause
  exit /b
)
%ISCC% /Q installer.iss || goto :fail
echo Готово: %cd%\dist\ZenTap-Setup.exe
pause
exit /b
:fail
echo Сборка не удалась.
pause
