param(
    [string]$App = 'E:\glessgroupfastapi',
    [string]$MihomoDir = 'E:\mihomo',
    [string]$SiteName = 'glessapi',
    [int]$Days = 30,
    [int]$MaxSizeMB = 50
)

# Чистка журналов сервиса: запускается задачей Планировщика каждую ночь.
# 1. Большие журналы, в которые пишут постоянно (fastapi.log, mihomo.log, logs\scheduled\*.log),
#    не удаляются: копия с датой в имени, затем файл очищается. Переименовать открытый файл
#    на Windows нельзя, а копировать и очищать — можно.
# 2. Копии с датой (*.log.ГГГГ-ММ-ДД), журналы IIS python.log* и журналы запросов IIS сайта
#    (W3SVC<id>\u_ex*.log) старше $Days дней удаляются.

$ErrorActionPreference = 'Continue'
$LogDir = Join-Path $App 'logs'
$ScheduledDir = Join-Path $LogDir 'scheduled'
New-Item -ItemType Directory -Force -Path $ScheduledDir | Out-Null
$Journal = Join-Path $ScheduledDir 'cleanup-logs.log'
$Cutoff = (Get-Date).AddDays(-$Days)
$Today = Get-Date -Format 'yyyy-MM-dd'

function Write-Journal([string]$Text) {
    Add-Content -Path $Journal -Encoding UTF8 -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Text"
}

# 1. Обрезка больших живых журналов
$Live = @(Join-Path $LogDir 'fastapi.log'; Join-Path $MihomoDir 'mihomo.log')
$Live += Get-ChildItem -Path $ScheduledDir -Filter '*.log' -File -ErrorAction SilentlyContinue |
    ForEach-Object { $_.FullName }

$Trimmed = 0
foreach ($File in $Live) {
    $Item = Get-Item -LiteralPath $File -ErrorAction SilentlyContinue
    if ($null -eq $Item -or $Item.Length -le $MaxSizeMB * 1MB) { continue }
    $Copy = "$File.$Today"
    try {
        Copy-Item -LiteralPath $File -Destination $Copy -Force -ErrorAction Stop
        Clear-Content -LiteralPath $File -ErrorAction Stop
        $Trimmed++
        Write-Journal "обрезан $File ($([math]::Round($Item.Length / 1MB)) МБ), копия $Copy"
    } catch {
        Write-Journal "не удалось обрезать ${File}: $($_.Exception.Message)"
    }
}

# 2. Удаление старых копий и журналов IIS
# Имена сверяются регулярным выражением: маска '*.log.*' в Windows совпала бы и с самим 'x.log'
$Copies = '\.log\.\d{4}-\d{2}-\d{2}$'
$Targets = @(
    @{ Path = $LogDir;       Match = '^python\.log' },
    @{ Path = $LogDir;       Match = $Copies },
    @{ Path = $ScheduledDir; Match = $Copies },
    @{ Path = $MihomoDir;    Match = $Copies }
)

# Журналы запросов IIS: каталог из настроек сайта (logFile.directory + W3SVC<id сайта>).
# Текущий файл дня IIS держит открытым, но он и не старше $Days — до него очередь не дойдёт
try {
    Import-Module WebAdministration -ErrorAction Stop
    $Site = Get-Website | Where-Object { $_.Name -eq $SiteName }
    if ($Site) {
        $IisRoot = [Environment]::ExpandEnvironmentVariables($Site.logFile.directory)
        $Targets += @{ Path = (Join-Path $IisRoot "W3SVC$($Site.id)"); Match = '^u_ex\d+\.log$' }
    } else {
        Write-Journal "сайт IIS $SiteName не найден — журналы W3SVC не чистятся"
    }
} catch {
    Write-Journal "журналы IIS не определены: $($_.Exception.Message)"
}

$Removed = 0
foreach ($Target in $Targets) {
    Get-ChildItem -Path $Target.Path -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match $Target.Match -and $_.LastWriteTime -lt $Cutoff } |
        ForEach-Object {
            $Old = $_.FullName
            try {
                Remove-Item -LiteralPath $Old -Force -ErrorAction Stop
                $Removed++
            } catch {
                Write-Journal "не удалось удалить ${Old}: $($_.Exception.Message)"
            }
        }
}

Write-Journal "готово: обрезано $Trimmed, удалено $Removed (старше $Days дн.)"
exit 0
