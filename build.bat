@echo off
cd /d "%~dp0"
uv venv --clear --python 3.12 .venv-build
uv pip install --python .venv-build\Scripts\python.exe --upgrade PySide6-Essentials pyinstaller
.venv-build\Scripts\python.exe -m PyInstaller --onefile --noconsole --name XHWcomp ^
  --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick ^
  --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtCharts ^
  --exclude-module PySide6.QtDataVisualization --exclude-module PySide6.QtMultimedia ^
  --exclude-module PySide6.QtNetwork --exclude-module PySide6.QtSql ^
  --exclude-module PySide6.QtTest --exclude-module PySide6.QtXml ^
  --exclude-module PySide6.QtSvg --exclude-module PySide6.QtOpenGL ^
  --exclude-module tkinter --exclude-module unittest --exclude-module test ^
  twitter_video_hw.py
echo.
echo BUILD DONE: %~dp0dist\XHWcomp.exe
pause
