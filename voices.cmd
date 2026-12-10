@echo off
rem Britannia Relit Voice Studio:  voices --help
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Run setup.ps1 first: right-click it, Run with PowerShell.
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -m relit_voices %*
