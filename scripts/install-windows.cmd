@echo off
cd /d "%~dp0\.."

python -m strata.install.windows %*
if errorlevel 1 exit /b %errorlevel%

for /f "usebackq delims=" %%I in (`python -c "import os, sysconfig; print(sysconfig.get_path('scripts', scheme=f'{os.name}_user'))"`) do set "STRATA_USER_SCRIPTS=%%I"

if not defined STRATA_USER_SCRIPTS goto :done

echo ;%PATH%; | find /I ";%STRATA_USER_SCRIPTS%;" >nul
if errorlevel 1 set "PATH=%PATH%;%STRATA_USER_SCRIPTS%"

echo Current cmd.exe PATH updated: %STRATA_USER_SCRIPTS%

:done
