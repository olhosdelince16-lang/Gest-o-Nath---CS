@echo off
cd /d "%~dp0"
set PORTA=8787
set ACHOU=0
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORTA% " ^| findstr "LISTENING"') do call :fechar %%a
if "%ACHOU%"=="1" (echo Painel fechado.) else (echo Nenhum painel aberto na porta %PORTA%.)
timeout /t 3 >nul
goto :eof

:fechar
taskkill /F /PID %1 >nul 2>&1
set ACHOU=1
goto :eof
