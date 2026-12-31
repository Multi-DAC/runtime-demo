@echo off
rem Finds Python 3.12 or newer, and starts scripts\setup.py with it.
setlocal
cd /d "%~dp0"
for %%V in (3.12 3.13 3.14) do (
  py -%%V -c "" >nul 2>nul && (py -%%V scripts\setup.py %* & goto :end)
)
python -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>nul && (python scripts\setup.py %* & goto :end)
echo Python 3.12 or newer is needed, and it is not here.
set "YES="
set /p YES="Install Python 3.12 for you alone, with winget? (y/N) "
if /i not "%YES%"=="y" (echo Get it from https://www.python.org/downloads/ and run this again. & exit /b 1)
winget install --id Python.Python.3.12 -e --source winget --scope user
"%LocalAppData%\Programs\Python\Python312\python.exe" scripts\setup.py %*
:end
exit /b %errorlevel%
