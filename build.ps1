# Compile l'application en un seul .exe (dist\LARP More Better Boost.exe) qui demande les droits administrateur.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --quiet -r requirements.txt pyinstaller
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed --uac-admin `
    --name "LARP More Better Boost" `
    --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtPdf `
    main.py
Write-Host "Exécutable : $PSScriptRoot\dist\LARP More Better Boost.exe"
