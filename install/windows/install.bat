@echo off
rem ИИ Репетитор (ai-for-study): установка двойным щелчком. https://github.com/ConstantinePluss/ai-for-study
rem Если Windows показывает "Защитник Windows предотвратил запуск": Подробнее -> Выполнить в любом случае.
chcp 65001 >nul
setlocal
for %%I in ("%~dp0..\..") do set "AITUTOR_SRC=%%~fI"
set "PYTHONUTF8=1"
rem install\windows\install.ps1 (рядом с этим файлом) читается как UTF-8 и выполняется напрямую: политика выполнения скриптов (ExecutionPolicy) не мешает.
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Console]::OutputEncoding=[Text.Encoding]::UTF8; iex ([IO.File]::ReadAllText((Join-Path $env:AITUTOR_SRC 'install\windows\install.ps1'),[Text.Encoding]::UTF8))"
echo.
pause
