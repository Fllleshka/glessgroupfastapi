param(
    [Parameter(Mandatory)] [string]$Path,
    [string]$Name = '',
    [string]$BaseUrl = 'http://127.0.0.1:8090',
    [string]$App = 'E:\glessgroupfastapi',
    [string]$LogDir = 'E:\glessgroupfastapi\logs\scheduled',
    [int]$TimeoutSec = 600,
    [int]$Attempts = 3,
    [int]$RetryDelaySec = 300,
    [switch]$NoNotify
)

# Вызов ручки API из задачи Планировщика, журнал — logs\scheduled\<ручка>.log.
# Ручки вызываются по локальной привязке сайта http://127.0.0.1:8090 (её создаёт deploy.ps1), без TLS:
# ночью 17–18.12 рукопожатие с самим собой по HTTPS зависало ~38 с и падало (curl 35).
# Сервис не ответил (нет соединения, таймаут, 503) — повтор до $Attempts раз через $RetryDelaySec секунд.
# Ручка ответила ошибкой (4xx, 5xx кроме 503) — без повтора: причина в данных или во внешнем сервисе,
# а карточку об ошибке ручка уже прислала сама.
# Все попытки не удались — карточка в Telegram на рабочий аккаунт (ADMINTELEGRAMID) через TELEGRAMPROXY.

$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$logName = ($Path.Trim('/') -replace '[^\w]+', '_') + '.log'
$logFile = Join-Path $LogDir $logName
if (-not $Name) { $Name = $Path }

function Write-Journal([string]$Text) {
    Add-Content -Path $logFile -Encoding UTF8 -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Text"
}

# Один вызов ручки: код ответа, код выхода curl, тело ответа, текст ошибки curl.
# Текст ошибки — через --stderr в файл (перенаправление 2> в PowerShell 5.1 при Stop даёт исключение)
function Invoke-Endpoint {
    $bodyFile = New-TemporaryFile
    $errFile = New-TemporaryFile
    # на сервере задан HTTPS_PROXY (mihomo для Telegram) — к своему сайту ходим напрямую
    $code = & curl.exe -sS --noproxy '*' -X POST --max-time $TimeoutSec `
        -H "Content-Length: 0" `
        --stderr $errFile.FullName `
        -o $bodyFile.FullName -w '%{http_code}' "$BaseUrl$Path"
    $curlExit = $LASTEXITCODE
    $body = Get-Content $bodyFile.FullName -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
    $err = Get-Content $errFile.FullName -Raw -ErrorAction SilentlyContinue
    Remove-Item $bodyFile.FullName, $errFile.FullName -Force
    $err = if ($err) { $err.Trim() } else { '' }
    return @{ Code = "$code"; Exit = $curlExit; Body = $body; Error = $err }
}

# Почему сервис не ответил — по коду curl
function Get-Reason($result) {
    if ($result.Exit -eq 0) { return "HTTP $($result.Code)" }
    $known = @{ 6 = 'не найден адрес'; 7 = 'нет соединения'; 28 = 'таймаут'; 35 = 'ошибка TLS';
                52 = 'пустой ответ'; 56 = 'соединение оборвалось' }
    $reason = if ($known.ContainsKey([int]$result.Exit)) { "$($known[[int]$result.Exit]) (curl $($result.Exit))" } else { "curl $($result.Exit)" }
    if ($result.Error) { $reason += "`n$(($result.Error -split "`n")[0])" }
    return $reason
}

function Get-AttemptsWord([int]$Count) {
    if ($Count % 10 -eq 1 -and $Count % 100 -ne 11) { return 'попытка' }
    if ((2..4) -contains ($Count % 10) -and (12..14) -notcontains ($Count % 100)) { return 'попытки' }
    return 'попыток'
}

# Карточка в Telegram. Токен и получатель — из .env приложения; значения не пишем в журнал
function Send-Failure([string]$Reason) {
    try {
        $config = @{}
        Get-Content (Join-Path $App '.env') -Encoding UTF8 | ForEach-Object {
            if ($_ -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$') { $config[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'") }
        }
        $token = $config['TELEGRAMBOTKEY']
        $chat = $config['ADMINTELEGRAMID']
        if (-not $token -or -not $chat) {
            Write-Journal 'уведомление не отправлено: в .env нет TELEGRAMBOTKEY или ADMINTELEGRAMID'
            return
        }
        $text = "❌ Задача «$Name» не выполнена: сервис не отвечал ($Attempts $(Get-AttemptsWord $Attempts))`n" +
                "Причина: $Reason`n$(Get-Date -Format 'dd.MM.yyyy HH:mm')"
        $json = @{ chat_id = $chat; text = $text } | ConvertTo-Json -Compress
        $jsonFile = New-TemporaryFile
        [IO.File]::WriteAllText($jsonFile.FullName, $json, (New-Object Text.UTF8Encoding $false))
        $curlArgs = @('-sS', '-o', 'NUL', '-w', '%{http_code}', '--max-time', '30',
                      '-H', 'Content-Type: application/json', '--data-binary', "@$($jsonFile.FullName)")
        if ($config['TELEGRAMPROXY']) { $curlArgs += @('-x', $config['TELEGRAMPROXY']) }
        $code = & curl.exe @curlArgs "https://api.telegram.org/bot$token/sendMessage"
        Remove-Item $jsonFile.FullName -Force
        Write-Journal "уведомление о сбое отправлено: HTTP $code"
    }
    catch {
        Write-Journal "уведомление не отправлено: $($_.Exception.GetType().Name)"
    }
}

for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
    $result = Invoke-Endpoint
    $note = if ($Attempts -gt 1) { " [попытка $attempt из $Attempts]" } else { '' }
    $curlError = if ($result.Error) { "`r`ncurl: $($result.Error)" } else { '' }
    Write-Journal "POST $Path -> HTTP $($result.Code) (curl exit $($result.Exit))$note$curlError`r`n$($result.Body)`r`n"

    $unanswered = $result.Exit -ne 0 -or $result.Code -eq '000' -or $result.Code -eq '503'
    if (-not $unanswered) {
        if ([int]$result.Code -ge 200 -and [int]$result.Code -lt 300) { exit 0 }
        exit 1    # ручка ответила ошибкой — не повторяем
    }
    if ($attempt -lt $Attempts) { Start-Sleep -Seconds $RetryDelaySec }
}

if (-not $NoNotify) { Send-Failure (Get-Reason $result) }
exit 1
