@echo off
rem Starts Gamepad Bridge. THE ESP32 TRANSMITS while it is open.
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw gamepad.py %*) || (python gamepad.py %*)
