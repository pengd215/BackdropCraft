@echo off
rem ============================================================================
rem  BackdropCraft - one-click local start (run from source, Windows)
rem
rem  What it does:  1) find a Python 3.12-3.14
rem                 2) create / refresh .venv from requirements-inference.lock
rem                 3) build frontend\dist if it is missing
rem                 4) start the loopback-only server and open the one-time link
rem
rem  What it never does on its own: download model weights, touch system proxy
rem  settings, write outside this folder and %LOCALAPPDATA%\BackdropCraft.
rem  Weights are fetched only when you run "--install-model <name>" and type y.
rem
rem  Keep this file ASCII-only: cmd.exe tracks its position in a .bat by bytes,
rem  so non-ASCII text under a non-UTF-8 console codepage cuts lines in half.
rem  The program itself prints Chinese; that goes through Python, not cmd.
rem
rem  Usage:  double-click this file
rem          start_local.bat --check              diagnose only, do not start
rem          start_local.bat --install-model u2netp   download + verify one
rem                                       weight after a y/N prompt, then start
rem          start_local.bat --choose-on-startup  ask which model again
rem          start_local.bat --forget-startup-choice
rem  Every other argument is forwarded to "python -m backdropcraft".
rem ============================================================================

setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0" || (echo Failed to enter the script folder. & exit /b 1)

set "ROOT=%~dp0"
set "VENV=%ROOT%.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "LOCK=%ROOT%requirements-inference.lock"
set "STAMP=%VENV%\.startup-stamp"
set "PYTHONUTF8=1"
set "MODE=run"
if /i "%~1"=="--check" set "MODE=check"
if /i "%~1"=="--help" set "MODE=help"
if /i "%~1"=="/?" set "MODE=help"
set "INSTALL_MODEL="
set "INSTALL_DECLINED="
if /i "%~1"=="--install-model" (
    if "%~2"=="" goto :usage
    if not "%~3"=="" goto :extra_args
    set "INSTALL_MODEL=%~2"
)
if defined INSTALL_MODEL if /i not "%INSTALL_MODEL%"=="u2net" if /i not "%INSTALL_MODEL%"=="u2netp" goto :unknown_model

if "%MODE%"=="help" goto :usage

echo ==========================================================
echo   BackdropCraft local start
echo   Source available, NOT licensed for commercial use
echo   (PolyForm Noncommercial 1.0.0). Loopback 127.0.0.1 only.
echo   Weights download only with --install-model after you type y.
echo ==========================================================

call :pick_python || goto :fail
call :ensure_env || goto :fail
if defined INSTALL_MODEL call :install_model || goto :fail
if defined INSTALL_DECLINED exit /b 0
call :ensure_frontend || goto :fail
call :report_models

if "%MODE%"=="check" (
    echo.
    echo Diagnosis finished, server not started.
    exit /b 0
)

echo.
echo Starting the local server. Press Ctrl+C in this window to stop it.
echo.
if defined INSTALL_MODEL (
    "%VPY%" -m backdropcraft --desktop --model %INSTALL_MODEL% --acknowledge-experimental
) else (
    "%VPY%" -m backdropcraft --desktop %*
)
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo The server exited with code %RC%. Usual causes: missing dependencies,
    echo another instance holding the data directory, weights missing or changed.
    echo Run "start_local.bat --check" to see the diagnosis.
    pause
)
exit /b %RC%

:usage
echo Usage:
echo   start_local.bat                       prepare env, start, open the browser
echo   start_local.bat --check               only check Python, deps, frontend, weights
echo   start_local.bat --install-model u2netp  download and verify one weight
echo                                         after a y/N prompt, then start
echo       model names: u2netp ^(fast, 4.4 MB^) or u2net ^(quality, 168 MB^)
echo   start_local.bat --choose-on-startup   ignore the remembered model choice
echo   start_local.bat --forget-startup-choice   delete the remembered choice
echo.
echo Without --install-model this script does not download weights and does not
echo change proxy settings. Nothing is installed unless you type y at the prompt.
exit /b 0

:extra_args
echo --install-model takes exactly one model name and cannot be combined
echo with other arguments. Use it on its own, then run the script again.
exit /b 1

:unknown_model
echo Unknown model name "%INSTALL_MODEL%".
echo Choose u2netp ^(fast, 4.4 MB^) or u2net ^(quality, 168 MB^).
exit /b 1

:install_model
set "WDIR=%LOCALAPPDATA%\BackdropCraft\models"
if /i "%INSTALL_MODEL%"=="u2net" (
    set "WNAME=u2net.onnx"
    set "WSIZE=about 168 MB"
) else (
    set "WNAME=u2netp.onnx"
    set "WSIZE=about 4.4 MB"
)
echo.
echo Model install requested: %WNAME% ^(%WSIZE%^)
echo   Download: rembg release asset via https://api.github.com
echo   Target  : %WDIR%\%WNAME%
echo   The file is checked against a pinned SHA-256 before it is kept.
echo   This is an experimental U2Net conversion for local experiments only,
echo   covered by PolyForm Noncommercial 1.0.0. It is NOT a commercial licence.
set "ANS="
set /p "ANS=Type y and press Enter to download and confirm the notice: "
if /i not "%ANS%"=="y" (
    echo Nothing was downloaded.
    set "INSTALL_DECLINED=1"
    exit /b 0
)
if not exist "%WDIR%" mkdir "%WDIR%" || (echo Could not create "%WDIR%". & exit /b 1)
"%VPY%" -m backdropcraft.models install --model %INSTALL_MODEL% --model-dir "%WDIR%" --acknowledge-experimental
if errorlevel 1 (
    echo Model install failed. Nothing else was started.
    exit /b 1
)
echo Model %WNAME% is installed and verified. Starting with it now.
exit /b 0

:pick_python
set "PYVER="
if not exist "%VPY%" goto :pick_bootstrap
"%VPY%" -c "import sys; raise SystemExit(0 if (3, 12) <= sys.version_info[:2] <= (3, 14) else 1)" >nul 2>&1
if errorlevel 1 (
    echo The Python inside .venv is not 3.12-3.14, or the interpreter is broken.
    echo Delete this folder and run the script again: "%VENV%"
    exit /b 1
)
for /f "tokens=2" %%V in ('"%VPY%" -V') do set "PYVER=%%V"
echo Interpreter: .venv (Python %PYVER%)
exit /b 0

:pick_bootstrap
set "BOOT="
for %%V in (3.14 3.13 3.12) do if not defined BOOT call :try_launcher %%V
if defined BOOT goto :boot_ready
call :try_plain
if defined BOOT goto :boot_ready
echo No Python 3.12, 3.13 or 3.14 was found.
echo Install one from https://www.python.org/downloads/windows/ and tick
echo "Add python.exe to PATH", then run this script again.
echo No Python at all? Use the packaged build instead: download the zip from
echo the Releases page, unzip it and double-click the exe inside.
exit /b 1

:boot_ready
echo Interpreter: %BOOT% (will create .venv)
exit /b 0

:try_launcher
py -%1 -c "import sys" >nul 2>&1 && set "BOOT=py -%1"
exit /b 0

:try_plain
python -c "import sys; raise SystemExit(0 if (3, 12) <= sys.version_info[:2] <= (3, 14) else 1)" >nul 2>&1 && set "BOOT=python"
exit /b 0

:ensure_env
if not exist "%VPY%" (
    echo First run: creating the virtual environment .venv ...
    %BOOT% -m venv "%VENV%" || (echo Failed to create the virtual environment. & exit /b 1)
)
set "LOCKHASH="
for /f "delims=" %%H in ('certutil -hashfile "%LOCK%" SHA256 2^>nul') do (
    echo %%H|findstr /r /i "^[0-9a-f][0-9a-f][0-9a-f][0-9a-f]*$">nul && set "LOCKHASH=%%H"
)
if not defined LOCKHASH (
    echo Could not hash "%LOCK%", so dependency state cannot be judged.
    exit /b 1
)
set "WANT=%LOCKHASH% %PYVER%"
if exist "%STAMP%" (
    set "HAVE="
    for /f "usebackq delims=" %%S in ("%STAMP%") do set "HAVE=%%S"
    if "!HAVE!"=="!WANT!" (
        echo Dependencies match the current lock file, skipping install.
        exit /b 0
    )
    echo The lock file or the Python version changed, reinstalling dependencies.
) else (
    echo Installing inference dependencies. The first run downloads packages,
    echo so it can take a few minutes depending on your network.
)
"%VPY%" -m pip install --disable-pip-version-check --no-input -r "%LOCK%" || (echo Dependency install failed. Check the network and run again. & exit /b 1)
"%VPY%" -c "import setuptools" >nul 2>&1 || "%VPY%" -m pip install --disable-pip-version-check --no-input "setuptools>=77" || (echo The build backend setuptools is unavailable. & exit /b 1)
"%VPY%" -m pip install --disable-pip-version-check --no-input --no-deps --no-build-isolation -e "%ROOT%." || (echo Failed to install backdropcraft in editable mode. & exit /b 1)
"%VPY%" -m pip check >nul || "%VPY%" -m pip check
>"%STAMP%" echo %WANT%
echo Dependencies are ready.
exit /b 0

:ensure_frontend
if exist "%ROOT%frontend\dist\index.html" exit /b 0
echo frontend\dist\index.html is missing, building the frontend now
echo (needs Node 22 and npm, about one minute) ...
where npm >nul 2>&1
if errorlevel 1 (
    echo npm was not found. Either install Node 22 LTS and run this script again,
    echo or use the packaged build, which ships the frontend next to its exe.
    exit /b 1
)
pushd "%ROOT%frontend"
call npm ci --no-audit --no-fund
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    popd
    echo npm ci failed with exit code %RC%.
    exit /b %RC%
)
call npm run build
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" (
    echo The frontend build failed with exit code %RC%.
    exit /b %RC%
)
echo Frontend build finished.
exit /b 0

:report_models
echo Weights found by name only, the program verifies SHA-256 before use:
set "FOUND=0"
for %%D in ("%LOCALAPPDATA%\BackdropCraft\models" "%ROOT%models") do (
    for %%M in (u2net.onnx u2netp.onnx) do (
        if exist "%%~FD\%%M" (
            echo   found %%M  in %%~FD
            set "FOUND=1"
        )
    )
)
if "%FOUND%"=="0" (
    echo   No usable weight on this machine yet. Nothing is downloaded automatically.
    echo   Option A: run "start_local.bat --install-model u2netp" ^(asks y/N first^).
    echo   Option B: put u2net.onnx or u2netp.onnx in:
    echo     %LOCALAPPDATA%\BackdropCraft\models
    echo   Without a weight the workbench still opens, but no job can run.
    echo   Weights elsewhere? Pass --model-dir, or browse to them in the picker.
)
exit /b 0

:fail
echo.
echo Startup did not finish. Follow the message above, then run the script again.
pause
exit /b 1
