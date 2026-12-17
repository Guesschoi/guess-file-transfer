@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   文件互传服务器 正在启动...
echo   启动后浏览器会自动打开 http://localhost:5500
echo   手机与电脑在同一网络，扫码即可互传文件
echo   关闭此窗口即停止服务
echo ============================================
echo.
dist\FileTransferServer.exe
pause
