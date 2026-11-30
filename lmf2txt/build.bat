@echo off
rem Builds lmf2txt.exe (x64, Release) with the MSVC compiler of Visual Studio / Build Tools 2017 or newer
rem ("Desktop development with C++" or the "MSVC ... x64/x86 build tools" component).
rem
rem Usage: build.bat [output.exe]
rem   output.exe  where the program is written, default: lmf2txt.exe next to this script
rem
rem The C++ runtime is linked statically (/MT), so the exe also runs on PCs without the VC++ Redistributable.
rem Close Ion Commander (or any running conversion) first, Windows cannot replace an exe that is running.

setlocal
set "SRC=%~dp0"
set "OUT=%~1"
if "%OUT%"=="" set "OUT=%SRC%lmf2txt.exe"
set "OBJ=%SRC%build"

rem ---------- find the compiler ----------
where cl >nul 2>nul
if not errorlevel 1 goto compile

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" (
    echo ERROR: Visual Studio / Build Tools not found ^(no vswhere.exe^).
    exit /b 1
)
set "VSPATH="
for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSPATH=%%i"
if "%VSPATH%"=="" (
    echo ERROR: Visual Studio found, but without the MSVC C++ x64 build tools.
    exit /b 1
)
rem vcvars64.bat calls vswhere.exe itself and expects it in PATH
set "PATH=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer;%PATH%"
call "%VSPATH%\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 (
    echo ERROR: vcvars64.bat failed.
    exit /b 1
)

rem ---------- compile and link ----------
:compile
if not exist "%OBJ%" mkdir "%OBJ%"
echo Building "%OUT%" ...
cl /nologo /O2 /EHsc /MT /W1 /D NDEBUG ^
   /Fo"%OBJ%\\" ^
   "%SRC%lmf2txt.cpp" "%SRC%LMF_IO.cpp" ^
   /Fe"%OUT%" /link /MACHINE:X64
if errorlevel 1 (
    echo ERROR: build failed.
    exit /b 1
)
echo Done: "%OUT%"
endlocal
