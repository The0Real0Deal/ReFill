@echo off
cd /d "%~dp0"
title Building ReFill Application and Installer

echo ========================================================
echo   Step 1: Closing running instances...
echo ========================================================
taskkill /f /im GenFillStudio.exe >nul 2>&1
taskkill /f /im ReFill.exe >nul 2>&1
taskkill /f /im ReFill_Setup.exe >nul 2>&1
timeout /t 1 /nobreak >nul

echo ========================================================
echo   Step 2: Cleaning build folders...
echo ========================================================
if exist build rmdir /s /q build >nul 2>&1

echo ========================================================
echo   Step 3: Building Main Standalone Application (ReFill.exe)...
echo ========================================================
".venv\Scripts\python.exe" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --windowed ^
    --noupx ^
    --icon="assets\app_icon.ico" ^
    --add-data="assets;assets" ^
    --collect-binaries pymupdf ^
    --collect-data pymupdf ^
    --hidden-import pymupdf ^
    --hidden-import PyQt6.QtSvg ^
    --hidden-import mask_processor ^
    --hidden-import pdf_engine ^
    --hidden-import canvas_view ^
    --hidden-import huggingface_worker ^
    --hidden-import proxy_client ^
    --hidden-import hwid ^
    --hidden-import license_manager ^
    --hidden-import license_dialog ^
    --hidden-import trial_dialog ^
    --hidden-import theme ^
    --hidden-import ui_icons ^
    --hidden-import updater ^
    --hidden-import analytics ^
    --exclude-module onnxruntime ^
    --exclude-module pymupdf_layout ^
    --exclude-module pymupdf4llm ^
    --exclude-module huggingface_hub ^
    --exclude-module networkx ^
    --exclude-module flatbuffers ^
    --exclude-module protobuf ^
    --exclude-module tqdm ^
    --exclude-module tabulate ^
    --name "ReFill" ^
    main.py

if not exist "dist\ReFill.exe" (
    echo [ERROR] Failed to build dist\ReFill.exe
    pause
    exit /b 1
)

echo.
echo ========================================================
echo   Step 4: Updating Ver.json SHA-256 ^& Preparing Payload...
echo ========================================================
powershell -NoProfile -NonInteractive -Command "$h = (Get-FileHash 'dist\ReFill.exe' -Algorithm SHA256).Hash.ToLower(); $v = Get-Content 'Ver.json' -Raw | ConvertFrom-Json; $v.sha256 = $h; $json = $v | ConvertTo-Json -Depth 4; [IO.File]::WriteAllText((Resolve-Path 'Ver.json').Path, $json + \"`n\"); [IO.File]::WriteAllText((Join-Path (Resolve-Path 'dist').Path 'Ver.json'), $json + \"`n\"); Write-Host ('SHA256: ' + $h)"
if not exist "payload" mkdir "payload"
copy /y "dist\ReFill.exe" "payload\ReFill.exe" >nul

echo.
echo ========================================================
echo   Step 5: Building Graphical Setup Installer (ReFill_Setup.exe)...
echo ========================================================
".venv\Scripts\python.exe" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --windowed ^
    --noupx ^
    --icon="assets\app_icon.ico" ^
    --add-data="assets;assets" ^
    --add-data="payload;payload" ^
    --name "ReFill_Setup" ^
    installer.py

echo.
if exist "dist\ReFill_Setup.exe" (
    echo ========================================================
    echo   Success! Installer created:
    echo   %~dp0dist\ReFill_Setup.exe
    echo ========================================================
    explorer /select,"%~dp0dist\ReFill_Setup.exe"
) else (
    echo [ERROR] Installer build failed!
)

pause
