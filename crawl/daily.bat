@echo off
rem BuyOrWait (salkka) daily crawl. Windows Task Scheduler runs this file every day.
rem It uses the same Python as PyCharm: anaconda3\envs\py311
rem If your Python is somewhere else, change PYENV below.

set "PYENV=%USERPROFILE%\anaconda3\envs\py311"
if not exist "%PYENV%\python.exe" (
  echo [daily.bat] Python not found: %PYENV%\python.exe
  echo Open crawl\daily.bat and change PYENV to your Python folder.
  exit /b 1
)

rem Same PATH that "conda activate" sets, so the SSL libraries for https load correctly
set "PATH=%PYENV%;%PYENV%\Library\mingw-w64\bin;%PYENV%\Library\usr\bin;%PYENV%\Library\bin;%PYENV%\Scripts;%PATH%"

cd /d "%~dp0.."
"%PYENV%\python.exe" "%~dp0daily.py" %*
