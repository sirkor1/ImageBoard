#requires -Version 7.0
param([string]$BaseRef)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$histories = @(
    'database/bootstrap'
    'src/Modules/Identity/Persistence/Migrations'
    'src/Modules/Users/Persistence/Migrations'
    'src/Modules/Communities/Persistence/Migrations'
    'src/Modules/Posts/Persistence/Migrations'
    'src/Modules/Comments/Persistence/Migrations'
    'src/Modules/Voting/Persistence/Migrations'
    'src/Modules/Moderation/Persistence/Migrations'
    'src/Modules/ReadingHistory/Persistence/Migrations'
)
$filenamePattern = '^([0-9]{14})_[a-z0-9_]+\.sql$'

foreach ($history in $histories) {
    $directory = Join-Path $root $history
    $migrations = @(Get-ChildItem -LiteralPath $directory -File -Filter '*.sql')
    if ($migrations.Count -eq 0) { throw "Пустая история миграций $history" }

    foreach ($migration in $migrations) {
        if ($migration.Name -cnotmatch $filenamePattern) { throw "Неверное имя миграции $($migration.Name)" }
        [void][DateTime]::ParseExact($Matches[1], 'yyyyMMddHHmmss', [Globalization.CultureInfo]::InvariantCulture)
    }

    if ($BaseRef) {
        $published = @(git -C $root ls-tree -r --name-only $BaseRef -- $history)
        if ($LASTEXITCODE) { throw "Не удалось прочитать миграции из $BaseRef" }
        $published = @($published | Where-Object { (Split-Path -Leaf $_) -cmatch $filenamePattern })
        $maximum = ($published | ForEach-Object { [long](Split-Path -Leaf $_).Substring(0, 14) } |
            Measure-Object -Maximum).Maximum

        foreach ($file in $published) {
            git -C $root diff --quiet $BaseRef -- $file
            if ($LASTEXITCODE) { throw "Опубликованная миграция изменена или удалена: $file" }
        }

        foreach ($migration in $migrations) {
            if ("$history/$($migration.Name)" -notin $published -and [long]$migration.Name.Substring(0, 14) -le $maximum) {
                throw "Версия $($migration.Name) должна быть выше $maximum в $history"
            }
        }
    }

    goose -dir $directory validate
    if ($LASTEXITCODE) { throw "goose отклонил миграции в $history" }
    Write-Output "$history — версий проверено $($migrations.Count)."
}
