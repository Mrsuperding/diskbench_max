@echo off
echo [FIO Platform] 正在清理旧进程...

REM 找到占用 5000 端口的所有进程并杀掉
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :5000 ^| findstr LISTENING') do (
    echo   杀掉 PID %%a
    taskkill /F /PID %%a >nul 2>&1
)

timeout /t 2 /nobreak >nul

REM 确认端口已释放
netstat -ano | findstr :5000 | findstr LISTENING >nul 2>&1
if %errorlevel%==0 (
    echo [错误] 端口 5000 仍被占用，请手动检查
    pause
    exit /b 1
)

echo [FIO Platform] 端口已释放，启动 Flask...
python app.py
