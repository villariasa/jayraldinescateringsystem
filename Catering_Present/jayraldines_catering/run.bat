@echo off
cd /d "%~dp0"
if exist "venv\Scripts\activate.bat" (
    call "venv\Scripts\activate.bat"
)
rem Uses database engine configured in Settings (default: SQLite embedded)
rem set DB_ENGINE=postgres

python -c "import PySide6" >nul 2>&1
if %errorlevel%==0 (
    python main.py
    goto :done
)

py -3.13 -c "import PySide6" >nul 2>&1
if %errorlevel%==0 (
    py -3.13 main.py
    goto :done
)

python main.py

:done
pause
