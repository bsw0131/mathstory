@echo off
setlocal
cd /d "%~dp0"
set "SHORTS_RUNTIME=%~dp0.runtime"
set "PYTHONPATH=%SHORTS_RUNTIME%"
where python >nul 2>&1
if errorlevel 1 (
    echo Python 3.10 or later is required.
    pause
    exit /b 1
)
python -c "import shutil; import importlib.util; raise SystemExit(not (shutil.which('ffmpeg') or importlib.util.find_spec('imageio_ffmpeg')))"
if errorlevel 1 (
    python -m pip install --disable-pip-version-check --target "%SHORTS_RUNTIME%" imageio-ffmpeg==0.8.2
    if errorlevel 1 (
        echo FFmpeg setup failed. Check your internet connection and run this file again.
        pause
        exit /b 1
    )
)
set "SHORTS_FONT_MISSING="
for %%F in (Pretendard-Regular.otf Pretendard-Bold.otf OFL.txt) do if not exist "%SHORTS_RUNTIME%\shorts-fonts\%%F" set "SHORTS_FONT_MISSING=1"
if defined SHORTS_FONT_MISSING python "%~dp0shorts_fonts.py" "%SHORTS_RUNTIME%"
python -c "import sympy" >nul 2>&1
if errorlevel 1 (
    python -m pip install --disable-pip-version-check --target "%SHORTS_RUNTIME%" sympy==1.14.0
    if errorlevel 1 echo Math validation package could not be installed.
)
python "%~dp0shorts_maker.py"
if errorlevel 1 pause
