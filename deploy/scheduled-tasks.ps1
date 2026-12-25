param(
    [string]$App = 'E:\glessgroupfastapi',
    [string]$MihomoDir = 'E:\mihomo'
)

# Задачи Планировщика в папке \GlessAPI\ — ровно по списку $Jobs: новые создаются, изменённые
# обновляются, задачи не из списка удаляются. Запускается деплоем после проверки /health
# (deploy.ps1), можно и вручную от администратора.
#
# Виды задач:
#   Path    — вызов ручки API через call-endpoint.ps1 (повторы, если сервис не ответил; Attempts, NoNotify);
#   Script  — скрипт из папки deploy;
#   Program — программа при старте сервера (mihomo), перезапуск раз в минуту, если упала.
# Время: At — ежедневно; Hourly — каждый час с At; Weekly — раз в неделю в указанный день; AtStartup — при старте.
# Внутри нет exit: при ошибке — исключение, его ловит deploy.ps1.

$ErrorActionPreference = 'Stop'
$TaskFolder = '\GlessAPI\'

$Jobs = @(
    @{ Name = 'Активация менеджеров call-центра'; Path = '/api/v1/activatemanagersonday'; At = '00:30' },
    @{ Name = 'Разбор выгрузки из 1С в базу данных'; Path = '/api/v1/syncproducts'; At = '00:00' },
    @{ Name = 'Статистика звонков'; Path = '/api/v1/callstats'; At = '00:15' },
    @{ Name = 'Схемы из каталога Mazda EPC'; Path = '/api/v1/epcphotos'; At = '00:45' },
    @{ Name = 'Прайс-лист Дром';  Path = '/api/v1/createpricelistdrom';  At = '01:00' },
    @{ Name = 'Прайс-лист Авито'; Path = '/api/v1/createpricelistavito'; At = '01:10' },
    @{ Name = 'Прайс-лист ВК';    Path = '/api/v1/createpricelistvk';    At = '01:20' },
    @{ Name = 'Прайс-лист 2ГИС';  Path = '/api/v1/createpricelist2gis';  At = '01:30' },
    @{ Name = 'Ночная проверка файлов'; Path = '/api/v1/checkpricelists'; At = '02:00' },
    @{ Name = 'Баланс Авито';     Path = '/api/v1/balanceavito';        At = '11:00' },
    @{ Name = 'Баланс Дром';      Path = '/api/v1/balancedrom';         At = '11:05' },
    @{ Name = 'Баланс Яндекс Директ'; Path = '/api/v1/balanceyandexdirect'; At = '11:10' },
    @{ Name = 'Чистка журналов';  Script = 'cleanup-logs.ps1';            At = '04:30' },
    # Разбор фото: без повторов и без карточки о сбое — через час он запустится снова
    @{ Name = 'Разбор фото товаров'; Path = '/api/v1/processphotos';    At = '00:00'; Hourly = $true; Attempts = 1; NoNotify = $true },
    @{ Name = 'Фото за неделю';   Path = '/api/v1/weeklyphotos';        At = '02:10'; Weekly = 'Saturday' },
    # Telegram на сервере закрыт провайдером — прокси mihomo. Прямой запуск mihomo.exe не поднимал порт,
    # поэтому через cmd.exe с журналом
    @{ Name = 'Прокси для Telegram (mihomo)'; Program = 'cmd.exe'; AtStartup = $true;
       Arguments = "/c $MihomoDir\mihomo.exe -d $MihomoDir >> $MihomoDir\mihomo.log 2>&1" }
)

# Защита: пустой или обрезанный список удалил бы все задачи
if ($Jobs.Count -lt 10) { throw "В списке задач всего $($Jobs.Count) — похоже на ошибку, задачи не тронуты" }

$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest

foreach ($job in $Jobs) {
    if ($job.Program) {
        $action = New-ScheduledTaskAction -Execute $job.Program -Argument $job.Arguments
        $what = "$($job.Program) $($job.Arguments)"
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartInterval (New-TimeSpan -Minutes 1) -RestartCount 999
    } elseif ($job.Script) {
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
            -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$App\deploy\$($job.Script)`""
        $what = "скрипт $($job.Script)"
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
    } else {
        $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$App\deploy\call-endpoint.ps1`" -Path $($job.Path) -Name `"$($job.Name)`""
        if ($job.Attempts) { $arguments += " -Attempts $($job.Attempts)" }
        if ($job.NoNotify) { $arguments += ' -NoNotify' }
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
        $what = "POST $($job.Path)"
        # Час: три попытки по 10 минут ожидания ответа и паузы между ними
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
            -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    }

    if ($job.AtStartup) {
        $trigger = New-ScheduledTaskTrigger -AtStartup
        $when = 'при старте сервера'
    } elseif ($job.Hourly) {
        $trigger = New-ScheduledTaskTrigger -Once -At $job.At -RepetitionInterval (New-TimeSpan -Hours 1)
        $when = "каждый час с $($job.At)"
    } elseif ($job.Weekly) {
        $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $job.Weekly -At $job.At
        $when = "еженедельно ($($job.Weekly)) в $($job.At)"
    } else {
        $trigger = New-ScheduledTaskTrigger -Daily -At $job.At
        $when = "ежедневно в $($job.At)"
    }

    # Работающую программу (mihomo) не пересоздаём, если её действие не изменилось: прокси не прерывается
    $existing = Get-ScheduledTask -TaskPath $TaskFolder -TaskName $job.Name -ErrorAction SilentlyContinue
    $unchanged = $job.Program -and $existing -and $existing.Actions.Count -eq 1 -and
                 $existing.Actions[0].Execute -eq $job.Program -and $existing.Actions[0].Arguments -eq $job.Arguments
    if (-not $unchanged) {
        Register-ScheduledTask -TaskPath $TaskFolder -TaskName $job.Name `
            -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    }

    if ($job.Disabled) {
        Disable-ScheduledTask -TaskPath $TaskFolder -TaskName $job.Name | Out-Null
        $when += ' (выключена)'
    }

    # Программа при старте должна работать и сейчас, не дожидаясь перезагрузки
    if ($job.AtStartup -and -not $job.Disabled -and
        (Get-ScheduledTask -TaskPath $TaskFolder -TaskName $job.Name).State -ne 'Running') {
        Start-ScheduledTask -TaskPath $TaskFolder -TaskName $job.Name
        $when += ' (запущена)'
    }

    $state = if ($unchanged) { 'без изменений' } else { 'обновлена' }
    Write-Host "Задача '$($job.Name)': $what $when — $state"
}

# Задачи не из списка удаляются
$names = $Jobs | ForEach-Object { $_.Name }
Get-ScheduledTask -TaskPath $TaskFolder -ErrorAction SilentlyContinue |
    Where-Object { $names -notcontains $_.TaskName } |
    ForEach-Object {
        Unregister-ScheduledTask -TaskPath $TaskFolder -TaskName $_.TaskName -Confirm:$false
        Write-Host "Задача '$($_.TaskName)' удалена: её нет в списке"
    }
