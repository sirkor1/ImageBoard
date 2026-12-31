#requires -Version 7.0
param([switch]$Install, [switch]$Reconcile, [switch]$Replace, [switch]$RestoreDB,
      [switch]$BackupOnly, [switch]$Matrix, [ValidateNotNullOrEmpty()][string]$CandidateZip, [switch]$Actions, [switch]$Schema, [switch]$ReleaseOnly, [switch]$RotateOnly, [switch]$PreviewOnly, [switch]$ContinuityOnly, [switch]$Cached,
      [ValidatePattern('^ib-lab:[a-zA-Z0-9._-]+$')][string]$CachedLab = 'ib-lab:166')
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath $PSScriptRoot).Parent.Parent.FullName
$endpoint = docker context inspect --format '{{.Endpoints.docker.Host}}'
$localSocket = '^(npipe:////\./pipe/|unix:///)'
if ($LASTEXITCODE -or $endpoint -notmatch $localSocket -or
    ($env:DOCKER_HOST -and $env:DOCKER_HOST -notmatch $localSocket)) {
    throw 'Для испытаний нужен локальный Docker.'
}

if ($CandidateZip -and -not $Matrix) { throw 'Комплект Build Candidate используется только с -Matrix.' }
if ($BackupOnly -and (-not $Install -or $Actions -or $Matrix -or $Schema -or $Replace -or $RestoreDB -or $Reconcile)) {
    throw 'Для проверки расписания укажите только -Install -BackupOnly.'
}
if ($ContinuityOnly -and (-not $Actions -or $RotateOnly -or $ReleaseOnly -or $Schema -or $PreviewOnly)) {
    throw 'Для непрерывной нагрузки укажите только -Actions -ContinuityOnly.'
}
if ($PreviewOnly -and (-not $Actions -or $RotateOnly -or $ReleaseOnly -or $Schema)) { throw 'Для двух пар укажите только -Actions -PreviewOnly.' }
if ($RotateOnly -and (-not $Actions -or $ReleaseOnly -or $Schema)) { throw 'Для ротации укажите только -Actions -RotateOnly.' }
if ($ReleaseOnly -and -not $Actions) { throw 'Для -ReleaseOnly укажите -Actions.' }
if ($Schema -and $Actions) { throw 'Для испытания SQL укажите -Schema без -Actions.' }
if ($Schema) { $Actions = $true }
if ($Cached -and -not ($Matrix -or $Actions -or $Install)) { throw 'Для кэша нужен -Install, -Matrix или -Actions.' }
if ($Actions -and ($Matrix -or $Install -or $Reconcile -or $Replace -or $RestoreDB)) {
    throw 'Для приёмки заданий укажите только -Actions.'
}
if ($Matrix -and ($Install -or $Reconcile -or $Replace -or $RestoreDB)) {
    throw 'Для всей матрицы укажите только -Matrix.'
}
if ($Cached) {
    $image = $CachedLab
} else {
    docker build --quiet -t ib-ansible:139 (Join-Path $root 'infrastructure/ansible')
    if ($LASTEXITCODE) { throw 'Не удалось собрать Ansible.' }
    $image = docker build --quiet (Join-Path $PSScriptRoot 'lab')
    if ($LASTEXITCODE) { throw 'Не удалось собрать загрузочный диск Ubuntu.' }
}

if ($Schema -or $Matrix -or $RestoreDB -or $ReleaseOnly -or $RotateOnly -or $PreviewOnly -or $ContinuityOnly) {
    docker run --rm --pull never --network none $image sh -ec 'age --version && age-keygen --version' | Out-Null
    if ($LASTEXITCODE) { throw 'В лабораторном образе нужны age и age-keygen. Пересоберите его или укажите -CachedLab.' }
}
$mounts = @()
foreach ($directory in 'infrastructure','scripts/release','.github/actions','.github/workflows') {
    $source = Join-Path $root $directory
    $mounts += @('--mount', "type=bind,source=$source,target=/work/$directory,readonly")
}
if ($CandidateZip) {
    $zip = Get-Item -LiteralPath $CandidateZip
    if ($zip.PSIsContainer -or $zip.LinkType -or $zip.Name -cnotmatch '^[a-f0-9]{40}\.zip$' -or
        $zip.Directory.LinkType -or $zip.Directory.FullName.Contains(',')) { throw 'Ожидается отдельный каталог с <sha>.zip.' }
    foreach ($suffix in '.run.json','.artifacts.json') {
        $meta = Get-Item -LiteralPath (Join-Path $zip.Directory.FullName ($zip.BaseName + $suffix))
        if ($meta.PSIsContainer -or $meta.LinkType) { throw 'Нужны обычные файлы ответов GitHub.' }
    }
    $mounts += @('--mount', "type=bind,source=$($zip.Directory.FullName),target=/candidate,readonly",
                  '--env', "LAB_CANDIDATE=/candidate/$($zip.Name)")
}
$module = 'lab.trial'
if ($Actions -or $Matrix) {
    foreach ($directory in 'database/bootstrap','src/Modules') {
        $source = Join-Path $root $directory
        $mounts += @('--mount', "type=bind,source=$source,target=/work/$directory,readonly")
    }
}
$images = $null
$storage = Join-Path $root 'artifacts/vm'
if ($Matrix) {
    $commonDir = git -C $root rev-parse --path-format=absolute --git-common-dir
    if ($LASTEXITCODE) { throw 'Не удалось определить путь репозитория.' }
    $storage = Join-Path (Get-Item -LiteralPath $commonDir -Force).Parent.Parent.FullName 'ImageBoardLab'
    if (Test-Path -LiteralPath (Join-Path $storage '.git')) { throw 'Хранилище ВМ должно быть вне Git.' }
    . (Join-Path $PSScriptRoot 'lab/Matrix.ps1')
    $commit = Get-MatrixCommit $root
}
$run = New-Item -ItemType Directory -Path (Join-Path $storage ([guid]::NewGuid().ToString('N')))
$disks = $null
$nodes = @('APP-01','DB-01','MON-01')
if ($Matrix) { $nodes += 'APP-01-new','DB-01-new','MON-01-new' }
elseif ($ReleaseOnly) { $nodes += 'APP-01-new','DB-01-new' }
elseif ($RestoreDB) { $nodes += 'DB-01-new' }
elseif ($Replace) { $nodes += 'APP-01-new','MON-01-new' }
try {
    $disks = New-Item -ItemType Directory -Path (Join-Path $run 'disks')
    foreach ($node in $nodes) {
        $file = New-Item -ItemType File -Path (Join-Path $disks "$node.raw")
        # Docker Desktop не сохраняет разреженность при создании файла через bind mount.
        if ($IsWindows) {
            fsutil.exe sparse setflag $file.FullName | Out-Null
            if ($LASTEXITCODE) { throw "Не удалось включить разреженное хранение $node." }
        }
    }
    $mounts += @('--mount', "type=bind,source=$($disks.FullName),target=/vm-disks")
    if ($Actions -or $Matrix -or $Install -or $Reconcile -or $Replace -or $RestoreDB) {
        $module = if ($Actions) { 'lab.actions_trial' } elseif ($RestoreDB) { 'lab.restore' } elseif ($Replace) { 'lab.replacement' } elseif ($Reconcile) { 'lab.maintenance' } else { 'lab.acceptance' }
        if ($BackupOnly) { $module = 'lab.backup_trial' }
        if ($PreviewOnly) { $module = 'lab.preview_trial' }
        if ($ContinuityOnly) { $module = 'lab.continuity' }
        if ($RotateOnly) { $module = 'lab.rotation_trial' }
        if ($Schema) { $module = 'lab.schema_trial' }
        if ($ReleaseOnly) { $module = 'lab.release_trial' }
        $images = New-Item -ItemType Directory -Path (Join-Path $run 'images')
        $common = @('prom/node-exporter:v1.9.1','gcr.io/cadvisor/cadvisor:v0.52.1')
        $collector = 'otel/opentelemetry-collector-contrib:0.132.0'
        $groups = @{
            'APP-01' = $common + @($collector)
            'DB-01' = $common + @('postgres:18','quay.io/prometheuscommunity/postgres-exporter:v0.17.1')
            'MON-01' = $common + @($collector,'prom/prometheus:v3.5.0','grafana/loki:3.5.3',
                                   'prom/blackbox-exporter:v0.27.0','grafana/grafana:12.1.0')
        }
        foreach ($ref in ($groups.Values | ForEach-Object { $_ } | Sort-Object -Unique)) {
            docker image inspect $ref --format '{{.Id}}' 2>$null | Out-Null
            if ($LASTEXITCODE) {
                if ($Cached) { throw "В кэше нет $ref" }
                docker pull --quiet $ref
                if ($LASTEXITCODE) { throw "Недоступен образ $ref" }
            }
        }
        if (-not $CandidateZip) {
            $groups['release'] = foreach ($name in 'api','web','migrator') {
                $ref = "ib-${name}:dvp166"
                if ($name -eq 'api') { $ref = 'ib-api:dvp183' }
                # Для испытания DDL независимо от кэша пересобираем Migrator из рабочей копии.
                if ($name -eq 'migrator') { $ref = 'ib-migrator:dvp161' }
                if ($Cached -and -not (($Schema -or $BackupOnly) -and $name -eq 'migrator')) {
                    docker image inspect $ref --format '{{.Id}}' | Out-Null
                } else {
                    docker build --quiet --provenance=false --label org.opencontainers.image.revision=1111111111111111111111111111111111111111 -t $ref -f "$root/infrastructure/release/$name.Dockerfile" $root | Out-Host
                }
                if ($LASTEXITCODE) { throw "Ошибка сборки $name" }
                $ref
            }
        }
        foreach ($role in $groups.Keys) {
            $refs = $groups[$role]
            docker image save -o (Join-Path $images "$role.tar") @refs
            if ($LASTEXITCODE) { throw "Не удалось создать кэш для $role" }
        }
        $mounts += @('--mount', "type=bind,source=$($images.FullName),target=/images,readonly")
    }
    if ($Matrix) {
        Invoke-Matrix
        $code = 0
    } else {
        docker run --rm --network none --cap-add NET_ADMIN --device /dev/net/tun @mounts $image python -u -m $module
        $code = $LASTEXITCODE
    }
} finally {
    if ($run.Parent.FullName -ne $storage -or $run.Name -notmatch '^[0-9a-f]{32}$') {
        throw 'Некорректный каталог временных дисков ВМ.'
    }
    if ($Matrix) { Remove-MatrixLab }
    if ($disks) {
        foreach ($node in $nodes) {
            $path = Join-Path $disks "$node.raw"
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
        }
        [IO.Directory]::Delete($disks.FullName, $false)
    }
    if ($images) {
        foreach ($name in 'APP-01.tar','DB-01.tar','MON-01.tar','release.tar') {
            $path = Join-Path $images $name
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
        }
        [IO.Directory]::Delete($images.FullName, $false)
    }
    [IO.Directory]::Delete($run.FullName, $false)
}
if ($code) { throw 'Ошибка приёмки на изолированных ВМ.' }
