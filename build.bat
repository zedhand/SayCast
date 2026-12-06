@echo off
rem Builds dist\SayCast.exe (single file, no console). Needs Python on PATH.
python -m pip install -r requirements.txt || exit /b 1
python make_icon.py || exit /b 1
python make_build_info.py || exit /b 1
python -m PyInstaller --noconfirm --onefile --noconsole --name SayCast --icon saycast.ico ^
  --add-data "assets;assets" --add-data "build_info.txt;." --add-data "docs/wow-glossary-classic.md;docs" --add-data "docs/wow-acronyms-slang.md;docs" ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all onnxruntime --exclude-module av ^
  saycast.py || exit /b 1
echo.
echo Done: dist\SayCast.exe
