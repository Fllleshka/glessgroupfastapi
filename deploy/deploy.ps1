<#
  Обновление GlessGroup API на IIS до указанного коммита.
  Запускается раннером GitHub Actions из deploy.yml, можно и вручную:
    powershell -ExecutionPolicy Bypass -File .\deploy\deploy.ps1 -Commit <sha>

  Шаги:
    1. проверка, что в рабочей копии сервера нет ручных правок;
    2. резервная копия баз SQLite;
    3. переход на коммит, номер сборки в файл VERSION, остановка пула, pip install, запуск пула;
    4. проверка /api/v1/health, затем задачи Планировщика (scheduled-tasks.ps1 новой версии)
       и запись коммитов для дашборда (record_commits.py);
    5. если /health не прошёл — откат на прежний коммит (VERSION тоже пересчитывается).

  Итог пишется в GITHUB_OUTPUT (result = ok | tasks_failed | rollback | rollback_failed | error,
  detail, previous, version, seconds) —
  по нему шаг «Уведомление в Telegram» собирает сообщение.
#>
param(
    [Parameter(Mandatory = $true)][string]$Commit,
    [string]$App = 'E:\glessgroupfastapi',
    [string]$Backups = 'E:\glessgroupfastapi-backups',
    [string]$Pool = 'glessapi',
    [string]$Site = 'glessapi',
    [int]$LocalPort = 8090,
    [string]$HostName = 'apigless.gless.group',
    [int]$KeepBackups = 20
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Import-Module WebAdministration

$Python = Join-Path $App '.venv\Scripts\python.exe'
$Watch = [Diagnostics.Stopwatch]::StartNew()
$Previous = ''
$Version = ''

# Итог деплоя для следующих шагов GitHub Actions (вне Actions ничего не пишет)
function Write-Result($result, $detail = '') {
    if (-not $env:GITHUB_OUTPUT) { return }
    $firstLine = ($detail -split "`r?`n")[0]
    $text = "result=$result`ndetail=$firstLine`nprevious=$Previous`nversion=$Version`nseconds=$([int]$Watch.Elapsed.TotalSeconds)`n"
    [IO.File]::AppendAllText($env:GITHUB_OUTPUT, $text, (New-Object Text.UTF8Encoding $false))
}

function Step($text) { Write-Host "==> $text" }

function Invoke-Git {
    & git.exe -C $App @args
    if ($LASTEXITCODE -ne 0) { throw "git $args завершился с кодом $LASTEXITCODE" }
}

# Версия = <VERSION_BASE из version.py>.<число коммитов>. Число пишем в файл VERSION (в .gitignore,
# поэтому проверка «рабочая копия чистая» его не видит) — приложение читает его при старте.
# Ошибка — только предупреждение: деплой идёт дальше, приложение покажет «<база>.dev»
function Write-Version {
    try {
        $count = (Invoke-Git rev-list --count HEAD).Trim()
        [IO.File]::WriteAllText((Join-Path $App 'VERSION'), $count, (New-Object Text.UTF8Encoding $false))
        $versionPy = Get-Content -Raw -Encoding UTF8 (Join-Path $App 'version.py')
        $base = if ($versionPy -match 'VERSION_BASE\s*=\s*"([^"]+)"') { $Matches[1] } else { '?' }
        $script:Version = "$base.$count"
        Write-Host "   версия $script:Version"
    }
    catch {
        Write-Host "::warning::Версия не записана: $($_.Exception.Message)"
        $script:Version = ''
    }
}

function Stop-Pool {
    if ((Get-WebAppPoolState -Name $Pool).Value -ne 'Stopped') {
        Stop-WebAppPool -Name $Pool
        for ($i = 0; $i -lt 30 -and (Get-WebAppPoolState -Name $Pool).Value -ne 'Stopped'; $i++) { Start-Sleep 1 }
    }
}

function Install-AndStart {
    Stop-Pool
    & $Python -m pip install --disable-pip-version-check -q -r (Join-Path $App 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'pip install не удался' }
    Start-WebAppPool -Name $Pool
}

# Локальная привязка сайта http://127.0.0.1:$LocalPort — по ней задачи Планировщика вызывают ручки без TLS
# (call-endpoint.ps1). Снаружи не доступна: слушает только 127.0.0.1. Есть — ничего не делает
function Add-LocalBinding {
    if (Get-WebBinding -Name $Site -Protocol http -IPAddress '127.0.0.1' -Port $LocalPort) { return }
    New-WebBinding -Name $Site -Protocol http -IPAddress '127.0.0.1' -Port $LocalPort
    Write-Host "   добавлена привязка http://127.0.0.1:$LocalPort"
}

# Запрос к своему сайту по HTTPS через 127.0.0.1 — с правильным SNI
function Test-Healthy {
    for ($i = 1; $i -le 10; $i++) {
        Start-Sleep 3
        # на сервере задан HTTPS_PROXY (mihomo для Telegram) — к своему сайту ходим напрямую
        $out = & curl.exe -fsS --noproxy '*' --max-time 15 --resolve "${HostName}:443:127.0.0.1" "https://$HostName/api/v1/health"
        if ($LASTEXITCODE -eq 0 -and ($out | Out-String) -match '"status":\s*"ok"') { return $true }
        Write-Host "   попытка $i — сервис пока не отвечает"
    }
    return $false
}

try {
# 1. Рабочая копия чистая
Step "Проверка рабочей копии $App"
$dirty = Invoke-Git status --porcelain --untracked-files=no
if ($dirty) { throw "В $App есть незакоммиченные правки, деплой остановлен:`n$dirty" }
$Previous = (Invoke-Git rev-parse HEAD).Trim()
Write-Host "   сейчас: $Previous"

# 2. Резервная копия баз (sqlite3.backup — корректно и при работающем сервере)
$Data = Join-Path $App 'databasedata'
if (Test-Path $Data) {
    $Backup = Join-Path $Backups ("{0}-{1}" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $Commit.Substring(0, 7))
    Step "Резервная копия баз → $Backup"
    New-Item -ItemType Directory -Force -Path $Backup | Out-Null
    Get-ChildItem $Data -Filter '*.sqlite3' | ForEach-Object {
        & $Python -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $_.FullName (Join-Path $Backup $_.Name)
        if ($LASTEXITCODE -ne 0) { throw "Не удалось скопировать $($_.Name)" }
        Write-Host "   $($_.Name)"
    }
    Get-ChildItem $Backups -Directory | Sort-Object Name -Descending |
        Select-Object -Skip $KeepBackups | Remove-Item -Recurse -Force
}

# 3. Новая версия
Step "Переход на $Commit"
Invoke-Git fetch -q --prune origin
Invoke-Git checkout -q --force --detach $Commit
Write-Version
Add-LocalBinding
Install-AndStart

# 4. Проверка
Step 'Проверка /api/v1/health'
$healthy = Test-Healthy
}
catch {
    Write-Host "::error::$($_.Exception.Message)"
    Write-Result 'error' $_.Exception.Message
    exit 1
}
if ($healthy) {
    Step "GlessGroup API работает на $Commit"
    # Задачи Планировщика — по списку новой версии. Не обновились — код не откатываем: сервис работает
    Step 'Задачи Планировщика'
    try {
        & (Join-Path $App 'deploy\scheduled-tasks.ps1') -App $App
    }
    catch {
        Write-Host "::error::Задачи Планировщика не обновлены: $($_.Exception.Message)"
        Write-Result 'tasks_failed' $_.Exception.Message
        exit 1
    }
    # Лента коммитов на дашборде. Не записалась — деплой всё равно успешен
    Step 'Коммиты для дашборда'
    try {
        Push-Location $App
        try {
            # -X utf8 — чтобы кириллица в логе Actions не превращалась в кракозябры
            & $Python -X utf8 -m deploy.record_commits --repo glessgroupfastapi --path $App
            if ($LASTEXITCODE -ne 0) { throw "record_commits завершился с кодом $LASTEXITCODE" }
        }
        finally { Pop-Location }
    }
    catch {
        Write-Host "::warning::Коммиты для дашборда не записаны: $($_.Exception.Message)"
    }
    Step 'Готово'
    Write-Result 'ok'
    exit 0
}

# 5. Откат
Write-Host "::error::Новая версия не прошла проверку — откат на $Previous"
Invoke-Git checkout -q --force --detach $Previous
Write-Version
Install-AndStart
if (Test-Healthy) {
    Write-Host '   откат выполнен, старая версия отвечает'
    Write-Result 'rollback'
}
else {
    Write-Host '::error::Сервис не отвечает и после отката'
    Write-Result 'rollback_failed'
}
exit 1