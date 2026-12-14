@echo off
rem build_windows.cmd — cmd.exe wrapper for the Windows build matrix leg.
rem The real logic lives in build_windows.sh (Git Bash); this wrapper only
rem launches it so the owner can run it from cmd or a double-click.
setlocal
set SCRIPT_DIR=%~dp0
bash "%SCRIPT_DIR%build_windows.sh" %*
endlocal
