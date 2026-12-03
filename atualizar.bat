@echo off
rem Baixa a versao mais nova do painel do GitHub e reinicia.
rem config.json, token.json e os caches ficam como estao: o git nao mexe neles.
cd /d "%~dp0"
chcp 65001 >nul

where git >nul 2>nul
if errorlevel 1 goto semgit
if not exist ".git" goto semrepo

echo Buscando a versao mais nova do painel...
git pull --ff-only
if errorlevel 1 goto falhou

echo.
echo Painel atualizado. Reiniciando...
call "%~dp0iniciar.bat"
goto fim

:semgit
echo O Git nao esta instalado neste computador.
echo Instale pelo site https://git-scm.com/download/win e rode este arquivo de novo.
pause
goto fim

:semrepo
echo Esta pasta ainda nao esta ligada ao GitHub.
echo Veja no README a secao "Receber atualizacoes automaticamente".
pause
goto fim

:falhou
echo.
echo Nao foi possivel atualizar. Se voce alterou algum arquivo do painel nesta pasta,
echo o Git nao sobrescreve. Feche esta janela e me mande um print desta mensagem.
pause

:fim
