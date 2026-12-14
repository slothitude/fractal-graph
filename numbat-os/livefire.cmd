@echo off
rem livefire.cmd — cmd.exe wrapper for the M7 live-fire walkthrough.
rem The real logic lives in livefire.sh (Git Bash); this wrapper only
rem launches it. Use "livefire.cmd --dry-run" to see the whole walkthrough
rem without running or prompting anything.
setlocal
set SCRIPT_DIR=%~dp0
bash "%SCRIPT_DIR%livefire.sh" %*
endlocal
