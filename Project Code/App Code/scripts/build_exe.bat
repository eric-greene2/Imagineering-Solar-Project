@echo off
rem Builds a standalone Windows app with PyInstaller (output: dist\SolarPanelController).
setlocal
cd /d "%~dp0\.."
set "PY=%USERPROFILE%\SolarController\venv\Scripts\python.exe"
if not exist "%PY%" (
    echo Run "Launch Solar App.bat" once first to create the environment.
    pause
    exit /b 1
)
"%PY%" -m pip install --quiet --disable-pip-version-check pyinstaller
"%PY%" -m PyInstaller --noconfirm --clean --windowed --name SolarPanelController ^
    --distpath "%USERPROFILE%\SolarController\dist" --workpath "%USERPROFILE%\SolarController\build" ^
    --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets ^
    --exclude-module PySide6.QtPdf --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQml ^
    --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtCharts --exclude-module PySide6.QtMultimedia ^
    --exclude-module PySide6.QtSql --exclude-module PySide6.QtTest ^
    --exclude-module pytest ^
    run_app.py
echo.
echo Done. Open %USERPROFILE%\SolarController\dist\SolarPanelController\SolarPanelController.exe
pause
