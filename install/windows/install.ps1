# ИИ Репетитор (ai-for-study): установка и обновление. Windows 10/11 x64, PowerShell 5.1+.
# Repository: https://github.com/ConstantinePluss/ai-for-study
#
# Вариант 1 (предпочтительный). Одной командой в PowerShell, без скачивания архива:
#
#   irm https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/windows/install.ps1 | iex
#
# Вариант 2. Из распакованного архива: двойной щелчок по install\windows\install.bat (этот файл лежит рядом).
#
# Переменные (необязательно):
#   AITUTOR_DIR        папка установки (только латиница в пути)
#   AITUTOR_REPO       аккаунт/репозиторий GitHub (по умолчанию ConstantinePluss/ai-for-study)
#   AITUTOR_BRANCH     ветка (по умолчанию main)
#   AITUTOR_LANG       язык сообщений: ru, en, de, bg (по умолчанию язык системы)
#   AITUTOR_NO_LAUNCH  1 = не предлагать запуск после установки
# Права администратора не нужны. Данные (data, models) при обновлении сохраняются.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # без встроенного прогресса: в PowerShell 5 он сильно замедляет загрузку

$Repo      = if ($env:AITUTOR_REPO)   { $env:AITUTOR_REPO }   else { 'ConstantinePluss/ai-for-study' }
$Branch    = if ($env:AITUTOR_BRANCH) { $env:AITUTOR_BRANCH } else { 'main' }
$MinFreeGB = 3

# ---------- язык сообщений ----------
$Lang = if ($env:AITUTOR_LANG) { $env:AITUTOR_LANG } else { [Globalization.CultureInfo]::CurrentUICulture.TwoLetterISOLanguageName }
$Lang = "$Lang".ToLower()
if ($Lang.Length -gt 2) { $Lang = $Lang.Substring(0, 2) }
if ($Lang -notin 'ru', 'bg', 'de') { $Lang = 'en' }
$env:AITUTOR_LANG = $Lang   # setup_env.py говорит на том же языке

$M = @{
    en = @{
        arch      = 'Only 64-bit Windows (x64) is supported.'
        nl_def    = 'Your user name contains non-Latin characters, installing to {0}'
        nl_custom = 'The install path must contain only Latin characters (the speech libraries fail otherwise): {0}'
        installing = 'Installing AI Tutor to {0}'
        low_disk  = 'Low disk space: {0} GB free, at least {1} GB needed. Installation will continue but may fail.'
        stopping  = 'Closing the running program...'
        s1        = '[1/3] Downloading uv (Python manager)...'
        s2_dl     = '[2/3] Downloading the program from GitHub ({0})...'
        s2_local  = '[2/3] Copying program files from the unpacked archive...'
        s3        = '[3/3] Setting up (Python and libraries, internet required)...'
        sum_bad   = 'The uv checksum does not match, installation aborted.'
        no_uv     = 'uv.exe was not found in the uv archive.'
        bad_arch  = 'The program archive has an unexpected structure.'
        fail      = 'Setup did not finish (code {0}). Log: {1}'
        done      = 'Done. The "AI Tutor" shortcut was created on the desktop and in the Start menu.'
        models    = 'Speech models are downloaded on the first launch (internet required, progress is shown in the app window).'
        ask       = 'Launch AI Tutor now? [Y/n]'
        err       = 'Error: '
    }
    ru = @{
        arch      = 'Поддерживается только 64-разрядная Windows (x64).'
        nl_def    = 'В имени пользователя есть не-латинские символы, ставим в {0}'
        nl_custom = 'Путь установки должен содержать только латиницу (иначе библиотеки речи не работают): {0}'
        installing = 'Установка ИИ Репетитора в {0}'
        low_disk  = 'Мало места на диске: свободно {0} ГБ, нужно не менее {1} ГБ. Установка продолжится, но может не завершиться.'
        stopping  = 'Закрываем запущенную программу...'
        s1        = '[1/3] Загрузка uv (менеджер Python)...'
        s2_dl     = '[2/3] Загрузка программы с GitHub ({0})...'
        s2_local  = '[2/3] Копирование файлов программы из распакованного архива...'
        s3        = '[3/3] Настройка (Python и библиотеки, нужен интернет)...'
        sum_bad   = 'Контрольная сумма uv не совпала, установка прервана.'
        no_uv     = 'В архиве uv не найден uv.exe.'
        bad_arch  = 'Архив программы имеет неожиданную структуру.'
        fail      = 'Настройка не завершена (код {0}). Журнал: {1}'
        done      = 'Готово. Ярлык «ИИ Репетитор» создан на рабочем столе и в меню «Пуск».'
        models    = 'Модели речи скачаются при первом запуске (нужен интернет, прогресс виден в окне программы).'
        ask       = 'Запустить ИИ Репетитора сейчас? [Y/n]'
        err       = 'Ошибка: '
    }
    bg = @{
        arch      = 'Поддържа се само 64-битов Windows (x64).'
        nl_def    = 'В потребителското име има нелатински знаци, инсталираме в {0}'
        nl_custom = 'Пътят за инсталиране трябва да съдържа само латиница (иначе речевите библиотеки не работят): {0}'
        installing = 'Инсталиране на ИИ Репетитор в {0}'
        low_disk  = 'Малко място на диска: свободни са {0} GB, нужни са поне {1} GB. Инсталацията ще продължи, но може да не завърши.'
        stopping  = 'Затваряме работещата програма...'
        s1        = '[1/3] Изтегляне на uv (мениджър на Python)...'
        s2_dl     = '[2/3] Изтегляне на програмата от GitHub ({0})...'
        s2_local  = '[2/3] Копиране на файловете на програмата от разархивирания архив...'
        s3        = '[3/3] Настройка (Python и библиотеки, нужен е интернет)...'
        sum_bad   = 'Контролната сума на uv не съвпада, инсталацията е прекъсната.'
        no_uv     = 'В архива на uv не е намерен uv.exe.'
        bad_arch  = 'Архивът на програмата има неочаквана структура.'
        fail      = 'Настройката не завърши (код {0}). Журнал: {1}'
        done      = 'Готово. Прекият път „ИИ Репетитор“ е създаден на работния плот и в менюто „Старт“.'
        models    = 'Речевите модели се изтеглят при първото стартиране (нужен е интернет, напредъкът се вижда в прозореца на програмата).'
        ask       = 'Да стартирам ли ИИ Репетитор сега? [Y/n]'
        err       = 'Грешка: '
    }
    de = @{
        arch      = 'Es wird nur 64-Bit-Windows (x64) unterstützt.'
        nl_def    = 'Ihr Benutzername enthält nicht-lateinische Zeichen, daher wird nach {0} installiert'
        nl_custom = 'Der Installationspfad darf nur lateinische Zeichen enthalten (sonst funktionieren die Sprachbibliotheken nicht): {0}'
        installing = 'KI-Tutor wird nach {0} installiert'
        low_disk  = 'Wenig Speicherplatz: {0} GB frei, mindestens {1} GB nötig. Die Installation läuft weiter, kann aber scheitern.'
        stopping  = 'Das laufende Programm wird beendet...'
        s1        = '[1/3] uv (Python-Manager) wird heruntergeladen...'
        s2_dl     = '[2/3] Programm wird von GitHub heruntergeladen ({0})...'
        s2_local  = '[2/3] Programmdateien werden aus dem entpackten Archiv kopiert...'
        s3        = '[3/3] Einrichtung (Python und Bibliotheken, Internet nötig)...'
        sum_bad   = 'Die Prüfsumme von uv stimmt nicht, die Installation wurde abgebrochen.'
        no_uv     = 'Im uv-Archiv wurde keine uv.exe gefunden.'
        bad_arch  = 'Das Programmarchiv hat eine unerwartete Struktur.'
        fail      = 'Die Einrichtung wurde nicht abgeschlossen (Code {0}). Protokoll: {1}'
        done      = 'Fertig. Die Verknüpfung „KI-Tutor“ wurde auf dem Desktop und im Startmenü angelegt.'
        models    = 'Die Sprachmodelle werden beim ersten Start heruntergeladen (Internet nötig, der Fortschritt wird im Programmfenster angezeigt).'
        ask       = 'KI-Tutor jetzt starten? [Y/n]'
        err       = 'Fehler: '
    }
}

function T {
    param([string]$Key)
    $s = $M[$Lang][$Key]
    if ($args.Count) { return ($s -f $args) }
    return $s
}

# ---------- вспомогательное ----------
function Get-Download($Url, $OutFile) {
    Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
}

# Копирует содержимое программы; пользовательские и служебные папки не трогает.
function Copy-ProgramFiles($From, $To) {
    $skip = '.git', '.github', '.venv', 'data', 'models', 'logs', 'runtime', 'tools'
    Get-ChildItem -LiteralPath $From -Force | Where-Object { $skip -notcontains $_.Name } | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $To -Recurse -Force
    }
}

function Test-SameDir($A, $B) {
    $x = [IO.Path]::GetFullPath($A).TrimEnd('\')
    $y = [IO.Path]::GetFullPath($B).TrimEnd('\')
    return ($x -ieq $y)
}

function Install-AITutor {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

    $arch = $env:PROCESSOR_ARCHITECTURE
    if ($env:PROCESSOR_ARCHITEW6432) { $arch = $env:PROCESSOR_ARCHITEW6432 }
    if ($arch -ne 'AMD64') { throw (T 'arch') }

    # Папка с распакованным архивом (install.bat передаёт её в AITUTOR_SRC; при запуске файла напрямую это два уровня выше $PSScriptRoot)
    $localSrc = $env:AITUTOR_SRC
    if (-not $localSrc -and $PSScriptRoot) { $localSrc = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent }
    if ($localSrc -and -not (Test-Path (Join-Path $localSrc 'scripts\setup_env.py'))) { $localSrc = $null }

    # Папка установки: только латиница в пути (иначе C++ библиотеки речи работают нестабильно)
    $dir = $env:AITUTOR_DIR
    if ($dir) {
        if ($dir -match '[^\x00-\x7F]') { throw (T 'nl_custom' $dir) }
    }
    else {
        $dir = Join-Path $env:LOCALAPPDATA 'AITutor'
        if ($dir -match '[^\x00-\x7F]') {
            $dir = 'C:\AITutor'
            Write-Host (T 'nl_def' $dir) -ForegroundColor Yellow
        }
    }
    Write-Host (T 'installing' $dir) -ForegroundColor Cyan

    try {
        $free = (New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($dir))).AvailableFreeSpace / 1GB
        if ($free -lt $MinFreeGB) { Write-Host (T 'low_disk' ([math]::Round($free, 1)) $MinFreeGB) -ForegroundColor Yellow }
    }
    catch { }

    # Обновление поверх запущенной программы: сначала закрываем её, иначе файлы заняты
    if (Test-Path $dir) {
        $running = Get-Process -Name pythonw, python -ErrorAction SilentlyContinue | Where-Object {
            try { $_.Path -and $_.Path.StartsWith($dir, [StringComparison]::OrdinalIgnoreCase) } catch { $false }
        }
        if ($running) {
            Write-Host (T 'stopping')
            $running | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
    }

    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('aitutor-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    try {
        # 1. uv (менеджер Python), с проверкой контрольной суммы
        Write-Host (T 's1')
        $uvUrl = 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip'
        $uvZip = Join-Path $tmp 'uv.zip'
        Get-Download $uvUrl $uvZip
        $sum = (Invoke-WebRequest -Uri "$uvUrl.sha256" -UseBasicParsing).Content
        if ($sum -is [byte[]]) { $sum = [Text.Encoding]::ASCII.GetString($sum) }
        $expected = ($sum.Trim() -split '\s+')[0].ToLower()
        $actual = (Get-FileHash -Path $uvZip -Algorithm SHA256).Hash.ToLower()
        if ($expected -ne $actual) { throw (T 'sum_bad') }
        Expand-Archive -Path $uvZip -DestinationPath (Join-Path $tmp 'uv') -Force
        $uvExe = Get-ChildItem -Path (Join-Path $tmp 'uv') -Recurse -Filter 'uv.exe' | Select-Object -First 1
        if (-not $uvExe) { throw (T 'no_uv') }
        New-Item -ItemType Directory -Path (Join-Path $dir 'tools') -Force | Out-Null
        Copy-Item $uvExe.FullName (Join-Path $dir 'tools\uv.exe') -Force

        # 2. Файлы программы (код заменяется, data / models / logs / runtime / .venv остаются)
        if ($localSrc) {
            Write-Host (T 's2_local')
            $source = $localSrc
        }
        else {
            Write-Host (T 's2_dl' "$Repo@$Branch")
            $zip = Join-Path $tmp 'app.zip'
            Get-Download "https://github.com/$Repo/archive/refs/heads/$Branch.zip" $zip
            Expand-Archive -Path $zip -DestinationPath (Join-Path $tmp 'src') -Force
            $top = Get-ChildItem -Path (Join-Path $tmp 'src') -Directory | Select-Object -First 1
            if (-not $top -or -not (Test-Path (Join-Path $top.FullName 'scripts\setup_env.py'))) { throw (T 'bad_arch') }
            $source = $top.FullName
        }
        if (-not (Test-SameDir $source $dir)) {
            foreach ($sub in 'app', 'static', 'prompts', 'scripts', 'install', 'docs') {
                Remove-Item (Join-Path $dir $sub) -Recurse -Force -ErrorAction SilentlyContinue
            }
            Copy-ProgramFiles $source $dir
            # файлы старых версий, лежавшие в корне
            foreach ($old in 'install.bat', 'install.ps1', 'install.sh', 'install.command', 'uninstall.bat', 'uninstall.sh', 'uninstall.command', 'README.ru.md', 'README.bg.md', 'README.de.md') {
                Remove-Item (Join-Path $dir $old) -Force -ErrorAction SilentlyContinue
            }
        }

        # 3. Python, библиотеки, ярлыки
        Write-Host (T 's3')
        $env:UV_PYTHON_INSTALL_DIR = Join-Path $dir 'runtime\python'
        $env:UV_CACHE_DIR = Join-Path $dir 'runtime\cache\uv'
        $env:UV_PYTHON_PREFERENCE = 'only-managed'
        $env:PYTHONUTF8 = '1'
        & (Join-Path $dir 'tools\uv.exe') run --no-project --python 3.12 (Join-Path $dir 'scripts\setup_env.py')
        if ($LASTEXITCODE -ne 0) { throw (T 'fail' $LASTEXITCODE (Join-Path $dir 'logs\setup.log')) }
    }
    finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }

    Write-Host ''
    Write-Host (T 'done') -ForegroundColor Green
    Write-Host (T 'models')
    if ($env:AITUTOR_NO_LAUNCH -ne '1') {
        $answer = Read-Host (T 'ask')
        if ($answer -notmatch '^[nNнН]') {
            Start-Process -FilePath (Join-Path $dir '.venv\Scripts\pythonw.exe') -ArgumentList ('"' + (Join-Path $dir 'scripts\start.py') + '"') -WorkingDirectory $dir
        }
    }
}

# exit здесь нельзя: при запуске через iex он закрыл бы окно PowerShell пользователя
try { Install-AITutor }
catch { Write-Host ''; Write-Host ((T 'err') + $_.Exception.Message) -ForegroundColor Red }
