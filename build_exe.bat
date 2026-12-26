@echo off
cd /d "%~dp0"
title Building ReFill Standalone EXE

echo ========================================================
echo   Closing running instances...
echo ========================================================
taskkill /f /im GenFillStudio.exe >nul 2>&1
taskkill /f /im ReFill.exe >nul 2>&1
timeout /t 1 /nobreak >nul

echo ========================================================
echo   Cleaning build folders...
echo ========================================================
if exist build rmdir /s /q build >nul 2>&1

echo ========================================================
echo   Building Optimized Single Standalone EXE (ReFill.exe)...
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

echo.
if exist "dist\ReFill.exe" (
    echo ========================================================
    echo   Updating Ver.json SHA-256 hash...
    echo ========================================================
    powershell -NoProfile -NonInteractive -Command "$h = (Get-FileHash 'dist\ReFill.exe' -Algorithm SHA256).Hash.ToLower(); $v = Get-Content 'Ver.json' -Raw | ConvertFrom-Json; $v.sha256 = $h; $json = $v | ConvertTo-Json -Depth 4; [IO.File]::WriteAllText((Resolve-Path 'Ver.json').Path, $json + \"`n\"); [IO.File]::WriteAllText((Join-Path (Resolve-Path 'dist').Path 'Ver.json'), $json + \"`n\"); Write-Host ('SHA256: ' + $h)"
    echo ========================================================
    echo   Success! Your optimized standalone EXE is ready:
    echo   %~dp0dist\ReFill.exe
    echo ========================================================
    explorer /select,"%~dp0dist\ReFill.exe"
) else (
    echo ========================================================
    echo   Build failed!
    echo ========================================================
)

pause
