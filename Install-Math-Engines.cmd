@echo off
setlocal
cd /d "%~dp0"
set "SHORTS_RUNTIME=%~dp0.runtime"
python -m pip install --disable-pip-version-check --no-cache-dir --target "%SHORTS_RUNTIME%" sympy==1.14.0 manim==0.22.1 matplotlib==3.11.2 plotly==6.9.0 kaleido==1.5.2
if errorlevel 1 (
    echo Math engine setup failed. The built-in vector renderer is still available.
    pause
    exit /b 1
)
echo Math engines installed. Start Shorts Maker again.
pause
