@echo off
echo ========================================
echo Task 332 Web Refresh Script
echo ========================================
echo.

echo Step 1: Stop Flask Application
echo Please manually stop the Flask application if it's running
echo Press Ctrl+C in the running terminal
echo.
pause

echo Step 2: Clean Python Cache
echo Removing __pycache__ directories...
for /d /r %%i in (__pycache__) do @if exist "%%i" rd /s /q "%%i"
echo Removing .pyc files...
for /r %%i in (*.pyc) do @if exist "%%i" del /q "%%i"
echo Cache cleaned successfully

echo Step 3: Start Flask Application
echo Starting Flask application with fresh code...
echo.
python app.py

pause