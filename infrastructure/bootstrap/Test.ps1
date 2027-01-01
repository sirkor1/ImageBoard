#requires -Version 7.0
param([switch]$Matrix, [switch]$Cached, [ValidateNotNullOrEmpty()][string]$CandidateZip)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
if ($Matrix) {
    & (Join-Path $PSScriptRoot 'Test-VM.ps1') @PSBoundParameters
    return
}
if ($CandidateZip) { throw 'Для комплекта Build Candidate укажите -Matrix.' }
if ($Cached) { throw 'Кэш образов поддерживается только в -Matrix.' }
$start = Join-Path $PSScriptRoot 'Start.ps1'
if (-not (Test-Path -LiteralPath $start -PathType Leaf)) {
    throw 'В чистом клоне отсутствует единая команда инфраструктуры.'
}
$root = (Get-Item -LiteralPath $PSScriptRoot).Parent.Parent.FullName
$pwsh = (Get-Process -Id $PID).Path

$exampleImage = docker build --quiet -t ib-ansible:139 (Join-Path $root 'infrastructure/ansible')
if ($LASTEXITCODE) { throw 'Не удалось собрать образ Ansible.' }

function Invoke-BootstrapExample([string[]]$Arguments, [bool]$ExpectSuccess) {
    $output = & $pwsh -NoProfile -File $start -Environment demo -Example -ExampleImage $exampleImage @Arguments 2>&1
    if (($LASTEXITCODE -eq 0) -ne $ExpectSuccess) {
        throw "Неверный результат для $Arguments. Код $LASTEXITCODE. $output"
    }
    if ($ExpectSuccess) {
        $report = $output | ConvertFrom-Json
        if ($report.result -ne 'partial' -or $report.fingerprint -notmatch '^[a-f0-9]{64}$' -or
            -not $report.unknown -or $report.mode -cne $Arguments[1]) {
            throw 'План без сети должен показывать отпечаток и неизвестные результаты.'
        }
        return $report
    }
}

Invoke-BootstrapExample @('-Mode','Replace','-PlanOnly') $false
Invoke-BootstrapExample @('-Mode','Replace','-Node','DB-*','-PlanOnly') $false
Invoke-BootstrapExample @('-Mode','Install','-Node','APP-01','-PlanOnly') $false
Invoke-BootstrapExample @('-Mode','Install') $false
$install = Invoke-BootstrapExample @('-Mode','Install','-PlanOnly') $true
$existing = Invoke-BootstrapExample @('-Mode','Reconcile','-PlanOnly') $true
$replace = Invoke-BootstrapExample @('-Mode','Replace','-Node','DB-01','-PlanOnly') $true
if ($replace.target -ne 'DB-01' -or $install.target -ne 'demo' -or
    $existing.fingerprint -eq $install.fingerprint) {
    throw 'Неверная цель или совпали отпечатки разных операций.'
}

# В тестовом образе DVP-139 уже есть sshd. Рабочему контейнеру нужен только клиент.
$image = docker build --quiet -t ib-backup:139 (Join-Path $root 'infrastructure/backup')
if ($LASTEXITCODE) { throw 'Не удалось собрать образ проверки SSH.' }
$mount = "type=bind,source=$root,target=/work,readonly"
docker run --rm --network none --mount $mount -w /work/infrastructure/bootstrap $image python -m unittest discover -v
if ($LASTEXITCODE) { throw 'Ошибка проверки подготовки стенда.' }
