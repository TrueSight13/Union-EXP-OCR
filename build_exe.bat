@echo off
setlocal
cd /d "%~dp0"

set "DO_SYNC=0"
set "NO_PAUSE=0"
set "DO_ZIP=0"
set "SKIP_PRECHECK=0"

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="--sync" set "DO_SYNC=1"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"
if /I "%~1"=="--zip" set "DO_ZIP=1"
if /I "%~1"=="--skip-precheck" set "SKIP_PRECHECK=1"
shift
goto :parse_args

:args_done
set "PYTHON_EXE=.venv\Scripts\python.exe"
set "PYINSTALLER_EXE=.venv\Scripts\pyinstaller.exe"
if not exist "%PYTHON_EXE%" (
    echo [ERROR] Khong tim thay %PYTHON_EXE%. Hay kich hoat .venv truoc.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
if not exist "%PYINSTALLER_EXE%" (
    echo [ERROR] Khong tim thay %PYINSTALLER_EXE%. Hay kich hoat .venv va cai pyinstaller truoc.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

set "APP_VER=1.0.3"
for /f "delims=" %%V in ('%PYTHON_EXE% -c "import re; print(re.search(r'APP_VERSION[^=\n]*=\s*\x22([^\x22]+)\x22', open('main.py', encoding='utf-8').read()).group(1))"') do set "APP_VER=%%V"
set "APP_NAME=Union EXP OCR v%APP_VER%"

echo ==================================================
echo   Dong goi %APP_NAME% (.onedir / --windowed)
echo ==================================================

if "%SKIP_PRECHECK%"=="0" (
    echo.
    echo   [1/5] Kiem tra nhanh hygiene ^& unit test ...
    if exist "scripts\check_hygiene.py" (
        "%PYTHON_EXE%" scripts\check_hygiene.py
        if errorlevel 1 (
            echo [ERROR] Kiem tra hygiene that bai!
            if "%NO_PAUSE%"=="0" pause
            exit /b 1
        )
    )
    if exist "tests" (
        "%PYTHON_EXE%" -m unittest discover -s tests
        if errorlevel 1 (
            echo [ERROR] Unit test that bai!
            if "%NO_PAUSE%"=="0" pause
            exit /b 1
        )
    )
) else (
    echo.
    echo   [1/5] Bo qua pre-check ^(--skip-precheck^).
)

if "%DO_SYNC%"=="1" (
    echo.
    echo   [2/5] Dong bo bo loc tu Google Drive -^> glossaries\wuthering_waves.dat ...
    "%PYTHON_EXE%" src\glossary.py --sync-drive
    if errorlevel 1 (
        echo [ERROR] Dong bo bo loc that bai!
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
) else (
    echo.
    echo   [2/5] Bo qua sync Drive ^(dung glossaries\wuthering_waves.dat hien co^).
)

if not exist "glossaries\wuthering_waves.dat" (
    echo [ERROR] Thieu glossaries\wuthering_waves.dat! Hay chay: %~nx0 --sync
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

if not exist "build" mkdir "build"

tasklist /FI "IMAGENAME eq %APP_NAME%.exe" /FO CSV /NH 2>nul | find /I "%APP_NAME%.exe" >nul
if not errorlevel 1 (
    echo [ERROR] Ung dung "%APP_NAME%.exe" dang mo. Hay tat ung dung truoc khi dong goi!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

echo.
echo   [3/5] Dong goi PyInstaller ...
"%PYINSTALLER_EXE%" ^
    --noconfirm ^
    --clean ^
    --onedir ^
    --windowed ^
    --specpath build ^
    --name "%APP_NAME%" ^
    --icon "%CD%\assets\app_icon.ico" ^
    --add-data "%CD%\assets\Union.PNG;assets" ^
    --add-data "%CD%\assets\app_icon.ico;assets" ^
    --add-data "%CD%\glossaries\wuthering_waves.dat;glossaries" ^
    --collect-all rapidocr_onnxruntime ^
    --collect-binaries onnxruntime ^
    --collect-data certifi ^
    --exclude-module matplotlib ^
    --exclude-module scipy ^
    --exclude-module tkinter ^
    --exclude-module openpyxl ^
    --exclude-module et_xmlfile ^
    --exclude-module deep_translator ^
    --exclude-module bs4 ^
    --exclude-module soupsieve ^
    main.py

if errorlevel 1 (
    echo.
    echo [ERROR] Dong goi that bai!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

set "SELFTEST_LOG=%TEMP%\%APP_NAME%_selftest.log"
if exist "%SELFTEST_LOG%" del /f /q "%SELFTEST_LOG%" >nul 2>&1
echo.
echo   [4/5] Tu dong kiem tra .exe (--self-test)...
start "" /wait "dist\%APP_NAME%\%APP_NAME%.exe" --self-test "%SELFTEST_LOG%"
if errorlevel 1 (
    echo [ERROR] Self-test .exe that bai!
    if exist "%SELFTEST_LOG%" type "%SELFTEST_LOG%"
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
findstr /C:"SELF_TEST_OK" "%SELFTEST_LOG%" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Khong tim thay SELF_TEST_OK trong %SELFTEST_LOG%!
    if exist "%SELFTEST_LOG%" type "%SELFTEST_LOG%"
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

echo.
echo   [5/5] Kiem tra sach thu muc dist\%APP_NAME% ...
if exist "scripts\check_hygiene.py" (
    "%PYTHON_EXE%" scripts\check_hygiene.py --check-dist "dist\%APP_NAME%"
    if errorlevel 1 (
        echo [ERROR] Kiem tra sach thu muc dist that bai!
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
)
if not exist "dist\%APP_NAME%\_internal\glossaries\wuthering_waves.dat" (
    echo [ERROR] Thieu _internal\glossaries\wuthering_waves.dat trong dist\%APP_NAME%!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
if exist "dist\%APP_NAME%\_internal\glossaries\wuthering_waves.json" (
    echo [ERROR] Phat hien file .json khong hop le trong dist\%APP_NAME%\_internal\glossaries\!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
if exist "dist\%APP_NAME%\_internal\glossaries\source_url.txt" (
    echo [ERROR] Phat hien source_url.txt bi dong nham vao dist\%APP_NAME%!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
if exist "dist\%APP_NAME%\cache" (
    echo [ERROR] Phat hien thu muc cache du trong dist\%APP_NAME%!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
if exist "dist\%APP_NAME%\config.json" (
    echo [ERROR] Phat hien file config.json du trong dist\%APP_NAME%!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
if exist "dist\%APP_NAME%\update_glossary.bat" (
    echo [ERROR] Phat hien update_glossary.bat bi dong nham vao dist\%APP_NAME%!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
if exist "dist\%APP_NAME%\_internal\update_glossary.bat" (
    echo [ERROR] Phat hien update_glossary.bat bi dong nham vao _internal!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
for %%D in (scripts tests .agents versions) do (
    if exist "dist\%APP_NAME%\%%D" (
        echo [ERROR] Phat hien thu muc dev %%D bi dong nham vao dist\%APP_NAME%!
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
)
for /r "dist\%APP_NAME%" %%F in (*.xlsx *.xlsm *.csv) do (
    echo [ERROR] Phat hien file du lieu cam trong dist\%APP_NAME%!
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

if "%DO_ZIP%"=="1" (
    echo.
    echo   [+] Dang nen dist\%APP_NAME%.zip va tao ma SHA-256 ...
    if exist "dist\%APP_NAME%.zip" del /f /q "dist\%APP_NAME%.zip" >nul 2>&1
    if exist "dist\%APP_NAME%.zip.sha256" del /f /q "dist\%APP_NAME%.zip.sha256" >nul 2>&1
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path 'dist\%APP_NAME%' -DestinationPath 'dist\%APP_NAME%.zip' -Force"
    if errorlevel 1 (
        echo [ERROR] Nen .zip that bai!
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$h = (Get-FileHash -Path 'dist\%APP_NAME%.zip' -Algorithm SHA256).Hash; Set-Content -Path 'dist\%APP_NAME%.zip.sha256' -Value ($h + '  %APP_NAME%.zip') -Encoding ASCII; Write-Output ('  SHA256: ' + $h)"
    if errorlevel 1 (
        echo [ERROR] Tao SHA-256 that bai!
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
    echo [OK] Da tao goi phat hanh: dist\%APP_NAME%.zip
) else (
    echo.
    echo [OK] San sang nen gui di: dist\%APP_NAME%\
)

if "%NO_PAUSE%"=="0" pause
exit /b 0
