@echo off
setlocal
cd /d "%~dp0"
set "SHORTS_RUNTIME=%~dp0.runtime"
python -m pip install --disable-pip-version-check --target "%SHORTS_RUNTIME%" faster-whisper==1.2.1
if errorlevel 1 (
    echo Narration setup failed.
    pause
    exit /b 1
)
echo Narration support installed. Start Shorts Maker again.
pause
