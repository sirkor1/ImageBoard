# Подключается только из Test-VM.ps1. В рабочем Start.ps1 нет тестового режима.
function Get-MatrixCommit([string]$Repository) {
    $dirty = git -C $Repository status --porcelain
    if ($LASTEXITCODE -or $dirty) { throw 'Для двух клонов нужен чистый коммит.' }
    $revision = git -C $Repository rev-parse HEAD
    if ($LASTEXITCODE -or $revision -notmatch '^[0-9a-f]{40}$') { throw 'Нет исходного коммита.' }
    return $revision
}

function New-Workplace([string]$Computer) {
    $clone = Join-Path $run "clone-$Computer"
    git clone --quiet --no-hardlinks --single-branch -- $root $clone
    if ($LASTEXITCODE -or (Get-MatrixCommit $clone) -ne $commit) { throw 'Клон не совпадает с исходным коммитом.' }
    Write-Host "ПК $Computer, чистый клон $commit"
}

function Invoke-Fixture([string]$Case) {
    docker exec $labId python -u -m lab.matrix_host $pc $Case
    if ($LASTEXITCODE) { throw "Ошибка независимой проверки ВМ $Case." }
}

function Invoke-Scenario([string]$Mode, [string]$Case, [string]$Target = '', [switch]$Plan, [switch]$Owner) {
    $entry = Join-Path $run "clone-$pc/infrastructure/bootstrap/Start.ps1"
    $params = @{ Environment='demo'; Mode=$Mode; ProfileDirectory=(Join-Path $exchange $pc) }
    if ($Case -eq 'register') { $params.RegisterActions = $true }
    if ($Case -in 'rotate','rotate-repeat') { $params.Rotate = $true }
    if ($Target) { $params.Node = $Target }
    if ($Plan) { $params.PlanOnly = $true }
    if ($Owner) { $params.RecoveryKey = Join-Path $exchange 'owner.age' }

    # Локальная подмена только транспорта внешних служб и сборки в режиме кэша.
    # Start.ps1 по-прежнему формирует команду, проверяет пути и определяет права монтирования.
    $cli = (Get-Command docker -CommandType Application | Select-Object -First 1).Source
    function docker {
        if ($args[0] -eq 'build' -and $Cached) {
            & $cli image inspect ib-ansible:139 --format '{{.Id}}'
        } elseif ($args[0] -eq 'run') {
            $index = [array]::IndexOf($args, 'python')
            if ($index -lt 2 -or $args[$index+1] -ne 'run.py') { throw 'Изменился контракт Start.ps1.' }
            $options = $args[1..($index-1)]
            $command = $args[($index+2)..($args.Length-1)]
            $services = "type=bind,source=$exchange/fixtures,target=/fixtures"
            & $cli run --pull never --network "container:$labId" --mount $services @toolsMount @options python -u -m lab.matrix_client $Case @command
        } else {
            & $cli @args
        }
    }

    Write-Host "ПК $pc $Mode $Target $Case PlanOnly=$Plan"
    $raw = & $entry @params
    $code = $LASTEXITCODE
    $report = $raw | Select-Object -Last 1 | ConvertFrom-Json
    if (-not $report -or $report.mode -ne $Mode) { throw "Нет отчёта Start.ps1 ($code)." }
    Write-Host ($report | ConvertTo-Json -Compress)
    if ($Case -in 'access-cut','data-cut') {
        $reason = if ($Case -eq 'access-cut') { 'lab_access_cut' } else { 'lab_commit_cut' }
        if ($code -ne 2 -or $report.reason -ne $reason -or $report.restores -ne [int]($Case -eq 'data-cut')) {
            throw "Не достигнута граница $Case."
        }
        return
    }
    $expected = if (-not $Plan) { 'verified' } elseif ($Mode -eq 'Install') { 'partial' } else { 'planned' }
    if ($code -or $report.result -ne $expected -or $report.restores -or
        $report.dispatches -ne [int]($Case -eq 'install')) { throw "Ошибка $Mode $Case." }
    if ($Case -in 'repeat','rotate-repeat' -and ($report.changes.Count -or $report.approvals.Count)) {
        throw 'Повтор требует изменений или допуска.'
    }
    if ($Case -eq 'drift' -and ($report.changes -join ',') -cne 'APP-01/ib-telemetry/recreate') {
        throw 'Отклонение затронуло другие службы.'
    }
    if ($Case -eq 'resume' -and (-not $report.resume -or ($report.approvals -join ',') -ne 'replace,enable_writes' -or
        $report.rpo_seconds -le 0 -or $report.rpo_seconds -gt 3600 -or
        $report.rto_seconds -le 0 -or $report.rto_seconds -gt 86400)) {
        throw 'Не подтверждены возобновление и показатели восстановления DB.'
    }
}

function Invoke-Matrix {
    $script:labId = $null
    $pc = 'a'
    New-Workplace $pc
    $exchange = (New-Item -ItemType Directory -Path (Join-Path $run 'exchange')).FullName
    $toolsMount = @()
    if ($Cached) {
        $bin = (New-Item -ItemType Directory -Path (Join-Path $run 'tools')).FullName
        docker run --pull never --network none --rm --mount "type=bind,source=$bin,target=/dest" ib-backup:139 sh -ec 'cp /usr/bin/age /usr/bin/age-keygen /dest/'
        if ($LASTEXITCODE) { throw 'Нет локального age.' }
        $toolsMount = @('--mount',"type=bind,source=$bin,target=/lab-tools,readonly",
                        '--env','PATH=/lab-tools:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin')
    }
    $shared = "type=bind,source=$exchange,target=/exchange"
    $script:labId = docker run --pull never --detach --network none --cap-add NET_ADMIN --device /dev/net/tun @mounts @toolsMount --mount $shared $image python -u -m lab.matrix_host serve
    if ($LASTEXITCODE -or $labId -notmatch '^[a-f0-9]{64}$') { throw 'Не удалось создать изолированную сеть.' }
    $deadline = (Get-Date).AddMinutes(10)
    while (-not (Test-Path -LiteralPath (Join-Path $exchange 'ready'))) {
        if ((Get-Date) -gt $deadline -or (docker inspect $labId --format '{{.State.Running}}') -ne 'true') {
            docker logs $labId
            throw 'ВМ не готовы.'
        }
        Start-Sleep -Seconds 5
    }
    docker logs $labId
    Invoke-Scenario Install before -Plan
    Invoke-Scenario Install access-cut
    Invoke-Scenario Install install
    Invoke-Fixture installed
    Invoke-Scenario Install repeat
    Invoke-Fixture repeat

    New-Workplace b
    Copy-Item -LiteralPath (Join-Path $exchange 'a') -Destination (Join-Path $exchange 'b') -Recurse
    $pc = 'b'
    Invoke-Fixture handover
    Invoke-Scenario Reconcile drift -Plan
    Invoke-Scenario Reconcile drift
    Invoke-Fixture drift
    Invoke-Scenario Reconcile repeat
    Invoke-Fixture repeat

    Invoke-Fixture enable
    Invoke-Scenario Reconcile register -Plan
    Invoke-Scenario Reconcile register
    Invoke-Fixture publish
    Invoke-Scenario Reconcile rotate -Plan
    Invoke-Scenario Reconcile rotate
    Invoke-Fixture rotated
    Invoke-Scenario Reconcile rotate-repeat
    Invoke-Scenario Reconcile repeat
    Invoke-Fixture repeat

    foreach ($target in 'APP-01','DB-01','MON-01') {
        $database = $target -eq 'DB-01'
        if ($database) {
            Invoke-Fixture checkpoint
            Invoke-Scenario Reconcile repeat
        }
        Invoke-Fixture "lose-$target"
        $ownerKey = $target -in 'APP-01','DB-01'
        Invoke-Scenario Replace before $target -Plan -Owner:$ownerKey
        if ($database) {
            Invoke-Scenario Replace data-cut $target -Owner
            Invoke-Fixture paused
            Invoke-Scenario Replace resume $target
        } else {
            Invoke-Scenario Replace apply $target -Owner:$ownerKey
        }
        Invoke-Fixture $target
        Invoke-Scenario Replace repeat $target
        Invoke-Fixture repeat
    }
    Invoke-Scenario Reconcile repeat
    Invoke-Fixture repeat
    Invoke-Fixture after-loss
    Invoke-Scenario Reconcile repeat
    Invoke-Fixture repeat
    Invoke-Fixture adopt
    Invoke-Fixture direct
    Write-Host 'OK матрица двух рабочих мест и трёх ВМ'
}

function Remove-MatrixLab {
    if ($script:labId -match '^[a-f0-9]{64}$') {
        docker container rm --force $script:labId | Out-Null
        if ($LASTEXITCODE) { throw 'Сначала необходимо остановить лабораторию.' }
    }
    $path = (Resolve-Path -LiteralPath $run.FullName).Path
    if ($path -ne (Join-Path $storage $run.Name) -or $run.LinkType -or (Get-Item -LiteralPath $storage).LinkType) {
        throw 'Неожиданный путь лаборатории.'
    }
    foreach ($name in 'clone-a','clone-b','exchange','tools') {
        $item = Join-Path $path $name
        if (Test-Path -LiteralPath $item) {
            if ((Get-Item -LiteralPath $item).LinkType -or
                (Get-ChildItem -LiteralPath $item -Recurse -Force -Attributes ReparsePoint)) {
                throw 'Ссылка в каталоге лаборатории.'
            }
            Remove-Item -LiteralPath $item -Recurse -Force
        }
    }
}
