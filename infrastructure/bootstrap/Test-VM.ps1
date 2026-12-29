#requires -Version 7.0
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath $PSScriptRoot).Parent.Parent.FullName
$endpoint = docker context inspect --format '{{.Endpoints.docker.Host}}'
$localSocket = '^(npipe:////\./pipe/|unix:///)'
if ($LASTEXITCODE -or $endpoint -notmatch $localSocket -or
    ($env:DOCKER_HOST -and $env:DOCKER_HOST -notmatch $localSocket)) {
    throw 'Для испытаний нужен локальный Docker.'
}

docker build --quiet -t ib-ansible:139 (Join-Path $root 'infrastructure/ansible')
if ($LASTEXITCODE) { throw 'Не удалось собрать Ansible.' }
$image = docker build --quiet (Join-Path $PSScriptRoot 'lab')
if ($LASTEXITCODE) { throw 'Не удалось собрать загрузочный диск Ubuntu.' }

$mounts = @()
foreach ($directory in 'infrastructure','scripts/release','.github/actions','.github/workflows') {
    $source = Join-Path $root $directory
    $mounts += @('--mount', "type=bind,source=$source,target=/work/$directory,readonly")
}
docker run --rm --network none --cap-add NET_ADMIN --device /dev/net/tun @mounts $image
if ($LASTEXITCODE) { throw 'Ошибка приёмки на изолированных ВМ.' }
