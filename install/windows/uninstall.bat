@echo off
rem ИИ Репетитор: удаление. Запускайте двойным щелчком из папки установки: install\windows\uninstall.bat.
rem Параметры: --keep-data (оставить data: чаты, настройки, ключ), --yes (без вопросов).
chcp 65001 >nul
setlocal
rem Копия этого файла запускается из %TEMP%, потому что исходный файл удаляется вместе с папкой программы.
if /i not "%~dp0"=="%TEMP%\" (
    copy /y "%~f0" "%TEMP%\aitutor-uninstall.bat" >nul
    for %%I in ("%~dp0..\..") do set "AITUTOR_ROOT=%%~fI\"
    call "%TEMP%\aitutor-uninstall.bat" %*
    exit /b
)
set "ROOT=%AITUTOR_ROOT%"
if "%ROOT%"=="" (
    echo Run uninstall.bat from the ИИ Репетитор folder.
    pause
    exit /b 1
)
set "PYTHONUTF8=1"
set "UV_PYTHON_INSTALL_DIR=%ROOT%runtime\python"
set "UV_CACHE_DIR=%ROOT%runtime\cache\uv"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_PYTHON_DOWNLOADS=never"
if exist "%ROOT%.venv\Scripts\python.exe" (
    "%ROOT%.venv\Scripts\python.exe" "%ROOT%scripts\setup_env.py" --uninstall %*
) else if exist "%ROOT%tools\uv.exe" (
    "%ROOT%tools\uv.exe" run --no-project --python 3.12 "%ROOT%scripts\setup_env.py" --uninstall %*
) else (
    python "%ROOT%scripts\setup_env.py" --uninstall %*
)
echo.
pause
(goto) 2>nul & del "%~f0"
