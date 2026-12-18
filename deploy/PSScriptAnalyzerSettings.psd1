@{
    Severity     = @('Error', 'Warning')
    ExcludeRules = @(
        'PSAvoidUsingWriteHost',                       # Write-Host — намеренно: ::error:: и ==> в лог Actions
        'PSReviewUnusedParameter',                     # не видит параметры скрипта внутри его функций
        'PSUseShouldProcessForStateChangingFunctions'  # -WhatIf внутренним функциям деплоя не нужен
    )
}
