@echo off
rem Double-click to start the Solar Panel Controller.
rem First run: creates a private Python environment and installs the libraries (needs internet, ~1-2 min).
rem The environment lives in your user folder (not OneDrive) so OneDrive does not sync thousands of library files.
setlocal
cd /d "%~dp0"

set "VENV=%USERPROFILE%\SolarController\venv"
set "PY=%VENV%\Scripts\python.exe"
if exist "%PY%" goto :run

set "SYSPY="
where python >nul 2>&1 && set "SYSPY=python"
if not defined SYSPY (
    where py >nul 2>&1 && set "SYSPY=py -3"
)
if not defined SYSPY (
    echo Python 3.10 or newer is required but was not found.
    echo Download it from https://www.python.org/downloads/ and tick "Add python.exe to PATH" during setup.
    pause
    exit /b 1
)

%SYSPY% -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)"
if errorlevel 1 (
    echo Your Python is older than 3.10. Please install a newer version from https://www.python.org/downloads/
    pause
    exit /b 1
)

echo Setting up for the first time. Please wait...
%SYSPY% -m venv "%VENV%"
if errorlevel 1 (
    echo Could not create the Python environment.
    pause
    exit /b 1
)
"%PY%" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo Could not install the required libraries. Check your internet connection and try again.
    pause
    exit /b 1
)

:run
if exist "%VENV%\Scripts\pythonw.exe" (
    start "" "%VENV%\Scripts\pythonw.exe" -m solar_app
) else (
    "%PY%" -m solar_app
)
endlocal
