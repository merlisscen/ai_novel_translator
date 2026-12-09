@echo off
setlocal EnableDelayedExpansion

set "NO_PAUSE=0"
if /i "%~1"=="--nopause" set "NO_PAUSE=1"

echo ========================================================
echo   AI Novel Translator - Building glossary_filter.dll
echo ========================================================

set "SRC=%~dp0glossary_filter.cpp"
set "OUT=%~dp0..\glossary_filter.dll"

where g++ >nul 2>&1
if %ERRORLEVEL%==0 (
    call :build_gcc "g++"
    if !ERRORLEVEL!==0 goto :done
)

for %%P in (
    "C:\msys64\ucrt64\bin\g++.exe"
    "C:\msys64\mingw64\bin\g++.exe"
    "C:\msys64\clang64\bin\clang++.exe"
    "C:\mingw64\bin\g++.exe"
    "C:\MinGW\bin\g++.exe"
    "C:\TDM-GCC-64\bin\g++.exe"
    "%LOCALAPPDATA%\Microsoft\WinGet\Links\g++.exe"
    "%USERPROFILE%\scoop\shims\g++.exe"
) do (
    if exist %%~P (
        echo [INFO] Found compiler at %%~P
        for %%D in ("%%~dpP.") do set "PATH=%%~fD;!PATH!"
        call :build_gcc "%%~P"
        if !ERRORLEVEL!==0 goto :done
    )
)

where cl >nul 2>&1
if %ERRORLEVEL%==0 (
    call :build_msvc
    if !ERRORLEVEL!==0 goto :done
)

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if exist "%VSWHERE%" (
    for /f "usebackq tokens=*" %%I in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do (
        set "VS_PATH=%%I"
    )
    if defined VS_PATH (
        set "VCVARS=!VS_PATH!\VC\Auxiliary\Build\vcvars64.bat"
        if exist "!VCVARS!" (
            echo [INFO] Found Visual Studio at !VS_PATH!
            call "!VCVARS!" >nul
            call :build_msvc
            if !ERRORLEVEL!==0 goto :done
        )
    )
)

where clang++ >nul 2>&1
if %ERRORLEVEL%==0 (
    echo [INFO] Found clang++. Compiling...
    clang++ -O3 -std=c++17 -shared -o "%OUT%" "%SRC%"
    if !ERRORLEVEL!==0 (
        echo [SUCCESS] Built: %OUT%
        goto :done
    )
)

if exist "C:\Program Files\LLVM\bin\clang++.exe" (
    echo [INFO] Found LLVM clang++. Compiling...
    "C:\Program Files\LLVM\bin\clang++.exe" -O3 -std=c++17 -shared -o "%OUT%" "%SRC%"
    if !ERRORLEVEL!==0 (
        echo [SUCCESS] Built: %OUT%
        goto :done
    )
)

echo.
echo [ERROR] No C++17 compiler found automatically.
echo Quick install on Windows 10/11:
echo     winget install BrechtSanders.WinLibs.POSIX.UCRT
echo.
if "%NO_PAUSE%"=="0" pause
exit /b 1

:build_gcc
set "GPP=%~1"
echo [INFO] Compiling with %GPP% (-O3 -std=c++17)...
"%GPP%" -O3 -std=c++17 -shared -static-libgcc -static-libstdc++ -Wl,-Bstatic -lwinpthread -Wl,-Bdynamic -o "%OUT%" "%SRC%"
if %ERRORLEVEL%==0 (
    echo [SUCCESS] Built: %OUT%
    exit /b 0
)
echo [WARN] Static pthread link failed, retrying standard link...
"%GPP%" -O3 -std=c++17 -shared -static-libgcc -static-libstdc++ -o "%OUT%" "%SRC%"
if %ERRORLEVEL%==0 (
    echo [SUCCESS] Built: %OUT%
    exit /b 0
)
exit /b 1

:build_msvc
echo [INFO] Compiling with MSVC cl.exe (/O2 /std:c++17)...
cl /nologo /O2 /std:c++17 /EHsc /LD "%SRC%" /Fe:"%OUT%"
if %ERRORLEVEL%==0 (
    del /q "%~dp0..\glossary_filter.exp" "%~dp0..\glossary_filter.lib" "%cd%\glossary_filter.obj" 2>nul
    echo [SUCCESS] Built: %OUT%
    exit /b 0
)
exit /b 1

:done
echo.
echo Done!
if "%NO_PAUSE%"=="0" pause
exit /b 0
