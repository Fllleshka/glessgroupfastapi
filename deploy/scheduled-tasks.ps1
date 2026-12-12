$ErrorActionPreference = 'Stop'

$App = 'E:\glessgroupfastapi'
$TaskFolder = '\GlessAPI\'

$Jobs = @(
    @{ Name = 'Активация менеджеров call-центра'; Path = '/api/v1/activatemanagersonday'; At = '00:30' },
    @{ Name = 'Разбор выгрузки из 1С в базу данных'; Path = '/api/v1/syncproducts'; At = '00:00' },
    @{ Name = 'Прайс-лист Дром';  Path = '/api/v1/createpricelistdrom';  At = '01:00' },
    @{ Name = 'Прайс-лист Авито'; Path = '/api/v1/createpricelistavito'; At = '01:10' },
    @{ Name = 'Прайс-лист ВК';    Path = '/api/v1/createpricelistvk';    At = '01:20' },
    @{ Name = 'Прайс-лист 2ГИС';  Path = '/api/v1/createpricelist2gis';  At = '01:30' },
    @{ Name = 'Баланс Авито';     Path = '/api/v1/balanceavito';        At = '11:00' },
    @{ Name = 'Баланс Дром';      Path = '/api/v1/balancedrom';         At = '11:05' },
    @{ Name = 'Баланс Яндекс Директ'; Path = '/api/v1/balanceyandexdirect'; At = '11:10' },
    @{ Name = 'Чистка журналов';  Script = 'cleanup-logs.ps1';            At = '04:30' },
    # Disabled: задача создаётся выключенной, пока работает старый скрипт разбора фото
    @{ Name = 'Разбор фото товаров'; Path = '/api/v1/processphotos';    At = '00:00'; Hourly = $true; Disabled = $true },
    @{ Name = 'Фото за неделю';   Path = '/api/v1/weeklyphotos';        At = '02:00'; Weekly = 'Saturday' }
)


foreach ($job in $Jobs) {
    # Задача либо вызывает ручку API (Path), либо запускает скрипт из папки deploy (Script)
    if ($job.Script) {
        $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$App\deploy\$($job.Script)`""
        $what = "скрипт $($job.Script)"
    } else {
        $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$App\deploy\call-endpoint.ps1`" -Path $($job.Path)"
        $what = "POST $($job.Path)"
    }
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
    # Hourly — каждый час, начиная с At; Weekly — раз в неделю в указанный день в At; иначе раз в день в At
    if ($job.Hourly) {
        $trigger = New-ScheduledTaskTrigger -Once -At $job.At -RepetitionInterval (New-TimeSpan -Hours 1)
        $when = "каждый час с $($job.At)"
    } elseif ($job.Weekly) {
        $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $job.Weekly -At $job.At
        $when = "еженедельно ($($job.Weekly)) в $($job.At)"
    } else {
        $trigger = New-ScheduledTaskTrigger -Daily -At $job.At
        $when = "ежедневно в $($job.At)"
    }
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount
    $settings = New-ScheduledTaskSettingsSet `
        -StartWhenAvailable `
        -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

    Register-ScheduledTask -TaskPath $TaskFolder -TaskName $job.Name `
        -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null

    if ($job.Disabled) {
        Disable-ScheduledTask -TaskPath $TaskFolder -TaskName $job.Name | Out-Null
        $when += ' (выключена)'
    }

    Write-Host "Задача '$($job.Name)': $what $when"
}