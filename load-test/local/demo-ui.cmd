@echo off
rem Double-click to open the load demo page. Close this window to stop the page.
node "%~dp0demo-ui.mjs"
if errorlevel 1 pause
