#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('demo')][string]$Environment,
    [Parameter(Mandatory)][ValidateSet('Install','Reconcile','Replace')][string]$Mode,
    [ValidateSet('APP-01','DB-01','MON-01')][string]$Node,
    [switch]$PlanOnly,
    [switch]$RetryBackup,
    [switch]$BackupMaintenance,
    [switch]$Rotate,
    [switch]$RegisterActions,
    [switch]$RetireController,
    [switch]$Example,
    [ValidatePattern('^sha256:[a-f0-9]{64}$')][string]$ExampleImage,
    [string]$RecoveryKey,
    [string]$ProfileDirectory = (Join-Path $HOME '.config/imageboard/demo')
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
if (($RetryBackup -or $BackupMaintenance) -and
    ($Example -or $Mode -ne 'Reconcile' -or $Rotate -or $RegisterActions -or $RetireController -or
     ($RetryBackup -and $BackupMaintenance))) {
    throw 'Для обслуживания или повтора передачи выберите одно действие Reconcile.'
}
if ($Rotate -and ($Mode -ne 'Reconcile' -or $Example -or $RegisterActions -or $RetireController)) {
    throw 'Ротация доступна только как отдельная операция Reconcile.'
}
if (($RegisterActions -or $RetireController) -and
    ($Mode -ne 'Reconcile' -or $Example -or ($RegisterActions -and $RetireController))) {
    throw 'Для регистрации или отключения контроллера выберите одно действие Reconcile.'
}
if (($Mode -eq 'Replace') -ne $PSBoundParameters.ContainsKey('Node')) {
    throw 'Укажите один узел через -Node только для Replace.'
}
if ($Example -and (-not $PlanOnly -or $PSBoundParameters.ContainsKey('ProfileDirectory'))) {
    throw 'Пример работает только с -PlanOnly и без внешнего профиля.'
}

$root = (Get-Item -LiteralPath $PSScriptRoot).Parent.Parent.FullName
$mounts = @()
if ($PSBoundParameters.ContainsKey('RecoveryKey')) {
    if ($Example -or $Mode -ne 'Replace' -or $Node -notin 'APP-01','DB-01') {
        throw 'Ключ восстановления разрешён только при замене APP-01 или DB-01.'
    }
    $key = Get-Item -LiteralPath $RecoveryKey
    if ($key.PSIsContainer -or $key.LinkType -or $key.FullName.Contains(',')) {
        throw 'Нужен отдельный файл ключа владельца.'
    }
    for ($dir = $key.Directory; $dir; $dir = $dir.Parent) {
        if ($dir.LinkType -or (Test-Path -LiteralPath (Join-Path $dir.FullName '.git')) -or
            $dir.FullName -eq (Get-Item -LiteralPath $ProfileDirectory).FullName) {
            throw 'Ключ должен храниться отдельно от Git и профиля, без ссылок в пути.'
        }
    }
    $mounts += @('--mount', "type=bind,source=$($key.FullName),target=/owner/age,readonly")
}
foreach ($directory in 'infrastructure','scripts/release','.github/actions','.github/workflows') {
    $src = Join-Path $root $directory
    $mounts += @('--mount', "type=bind,source=$src,target=/work/$directory,readonly")
}
if (-not $Example) {
    $profileDir = Get-Item -LiteralPath $ProfileDirectory -ErrorAction SilentlyContinue
    if (-not $profileDir.PSIsContainer -or $profileDir.FullName.Contains(',')) {
        throw 'Нет каталога защищённого профиля или недопустимый путь.'
    }
    for ($dir = $profileDir; $dir; $dir = $dir.Parent) {
        if ($dir.LinkType -or (Test-Path -LiteralPath (Join-Path $dir.FullName '.git'))) {
            throw 'Профиль должен находиться вне Git, без ссылок в пути.'
        }
    }
    $files = @('profile.yml','inventory.yml','keys','state')
    $accessEnabled = Test-Path -LiteralPath (Join-Path $profileDir.FullName 'access.yml')
    if ($accessEnabled) { $files += 'access.yml' }
    if (Test-Path -LiteralPath (Join-Path $profileDir.FullName 'adoption.yml')) {
        if ($accessEnabled -or $Mode -ne 'Reconcile') { throw 'Для принятия нужен отдельный профиль Reconcile без access.yml.' }
        $files += 'adoption.yml'
    }
    $replaceHost = $Mode -eq 'Replace'
    if ($replaceHost) {
        $files += 'replace.yml'
        if ($Node -eq 'MON-01' -and (Test-Path -LiteralPath (Join-Path $profileDir.FullName 'archives'))) {
            $files += 'archives'
        }
    } elseif ($Mode -in 'Install','Reconcile' -and -not $PlanOnly -and
              (Test-Path -LiteralPath (Join-Path $profileDir.FullName 'continuity.yml'))) {
        $files += 'continuity.yml'
    }
    if (($BackupMaintenance -or $Mode -eq 'Install' -or ($replaceHost -and $Node -in 'MON-01','DB-01')) -and
        (Test-Path -LiteralPath (Join-Path $profileDir.FullName 'heartbeat.url'))) {
        $files += 'heartbeat.url'
    }
    if (($BackupMaintenance -or ($replaceHost -and $Node -eq 'MON-01')) -and
        (Test-Path -LiteralPath (Join-Path $profileDir.FullName 'keep.archive'))) {
        $files += 'keep.archive'
    }
    if ($Rotate) { $files += 'rotation.yml' }
    if ($Rotate -or $replaceHost -or (($Mode -eq 'Install' -or $RegisterActions) -and
                          (Test-Path -LiteralPath (Join-Path $profileDir.FullName 'install.yml')))) {
        if (-not $accessEnabled) { throw 'Для Install нужен access.yml.' }
        $files += 'install.yml'
    }
    foreach ($name in $files) {
        $item = Get-Item -LiteralPath (Join-Path $profileDir.FullName $name) -ErrorAction SilentlyContinue
        if (-not $item -or $item.LinkType -or $item.PSIsContainer -ne ($name -in 'keys','state','archives')) {
            throw "Проверьте элемент защищённого профиля $name."
        }
        $access = if ($name -eq 'state' -and -not $PlanOnly) { '' } else { ',readonly' }
        $mounts += @('--mount', "type=bind,source=$($item.FullName),target=/input/$name$access")
    }
}

# Не передавать профиль удалённому Docker daemon.
$endpoint = docker context inspect --format '{{.Endpoints.docker.Host}}'
$localSocket = '^(npipe:////\./pipe/|unix:///)'
if ($LASTEXITCODE -or $endpoint -notmatch $localSocket -or
    ($env:DOCKER_HOST -and $env:DOCKER_HOST -notmatch $localSocket)) {
    throw 'Нужен локальный Docker с Linux-контейнерами.'
}
$os = docker version --format '{{.Server.Os}}'
if ($LASTEXITCODE -or $os -ne 'linux') { throw 'Linux-контейнеры недоступны.' }
if ($Example -and $ExampleImage) {
    $image = $ExampleImage
} else {
    $image = docker build --quiet (Join-Path $root 'infrastructure/ansible')
    if ($LASTEXITCODE -or $image -notmatch '^sha256:[a-f0-9]{64}$') {
        throw 'Не удалось собрать образ Ansible.'
    }
}

$command = @('python','run.py',$Environment.ToLowerInvariant(),$Mode.ToLowerInvariant())
if ($Node) { $command += @('--node',$Node.ToUpperInvariant()) }
if ($PlanOnly) { $command += '--plan-only' }
if ($RetryBackup) { $command += '--retry-backup' }
if ($BackupMaintenance) { $command += '--backup-maintenance' }
if ($Rotate) { $command += '--rotate' }
if ($RegisterActions) { $command += '--register-actions' }
if ($RetireController) { $command += '--retire-controller' }
$options = @('--rm','--read-only','--tmpfs','/tmp:mode=1777','--env','HOME=/tmp')
if ($Example) {
    $command += '--example'
    $options += @('--network','none')
} elseif ($accessEnabled) {
    $options += @('--cap-add','NET_ADMIN')
    if (-not $PlanOnly) { $options += '--interactive' }
} elseif ($Mode -eq 'Reconcile' -and -not $PlanOnly) {
    $options += '--interactive'
}
docker run @options @mounts -w /work/infrastructure/bootstrap $image @command
exit $LASTEXITCODE
