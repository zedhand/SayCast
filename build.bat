@echo off
rem Builds dist\SayCast.exe (single file, no console). Needs Python on PATH.
python -m pip install faster-whisper sounddevice numpy pynput pyperclip pystray pillow pyinstaller || exit /b 1
python make_icon.py || exit /b 1
python -m PyInstaller --noconfirm --onefile --noconsole --name SayCast --icon saycast.ico ^
  --add-data "assets;assets" --add-data "docs/wow-glossary-classic.md;docs" --add-data "docs/wow-acronyms-slang.md;docs" ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all onnxruntime ^
  saycast.py || exit /b 1
echo.
echo Done: dist\SayCast.exe
