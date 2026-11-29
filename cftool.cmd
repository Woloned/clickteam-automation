@echo off
python "%~dp0tool\cftool.py" %*
exit /b %errorlevel%
