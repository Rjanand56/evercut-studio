@echo off
rem EverCut Studio launcher - starts the GUI with no console window when pythonw is available.
setlocal
cd /d "%~dp0"
if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "main.py" %*
    goto :eof
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "main.py" %*
) else (
    python "main.py" %*
)
endlocal
