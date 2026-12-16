@echo off
chcp 65001 >nul
rem 启动 Claude × Codex 会话互通 MCP 服务（常驻，http://127.0.0.1:47821/mcp）
rem 窗口最小化运行；关掉窗口即停止服务。日志默认在 %USERPROFILE%\.mergechat\logs
cd /d "%~dp0"
start "mergechat MCP" /min "%~dp0.venv\Scripts\python.exe" "%~dp0scripts\serve.py"
