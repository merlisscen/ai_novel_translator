@echo off
setlocal

echo ========================================================
echo   AI Novel Translator v14.0 - Building Windows EXE
echo ========================================================
echo.

cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found in PATH!
    pause
    exit /b 1
)

echo [1/4] Checking Python dependencies and PyInstaller...
python -m pip install --quiet -r requirements.txt pyinstaller
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies or PyInstaller.
    pause
    exit /b 1
)

if not exist "glossary_filter.dll" (
    echo [2/4] glossary_filter.dll not found, trying to compile...
    call native\build_windows.bat --nopause
) else (
    echo [2/4] glossary_filter.dll already exists - keeping it.
)

echo [3/4] Preparing application icon...
python native\make_icon.py

echo [4/4] Building AINovelTranslator.exe via PyInstaller...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "AINovelTranslator" --icon "native\app_icon.ico" --exclude-module app --distpath "." launcher.py
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed!
    pause
    exit /b 1
)

if exist "build" rmdir /s /q "build" 2>nul
if exist "AINovelTranslator.spec" del /q "AINovelTranslator.spec" 2>nul

echo.
echo ========================================================
echo   [SUCCESS] Built: %cd%\AINovelTranslator.exe
echo ========================================================
echo.
echo Double-click AINovelTranslator.exe to launch (no console window).
echo Future ZIP updates in Downloads will auto-install via the Update button
echo without needing to rebuild the EXE.
echo.
pause
exit /b 0
