@echo off
cd /d "%~dp0"
title Painel de Operacoes Zendesk

rem Fecha um painel que ja esteja aberto na porta 8787 (de qualquer versao)
set PORTA=8787
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORTA% " ^| findstr "LISTENING"') do call :fechar %%a
goto abrir

:fechar
echo Fechando o painel que ja estava aberto - processo %1
taskkill /F /PID %1 >nul 2>&1
timeout /t 1 /nobreak >nul
goto :eof

:abrir
where py >nul 2>nul
if %errorlevel%==0 (
  py app.py
) else (
  python app.py
)
echo.
echo O painel foi encerrado. Se apareceu algum erro acima, envie um print.
pause
