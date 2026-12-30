#requires -Version 7.0
param(
    [ValidateSet('Fast', 'Load')]
    [string] $Suite = 'Fast',

    [ValidatePattern('^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)+$')]
    [string] $Simulation = 'imageboard.tests.load.HealthSimulation'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$logDirectory = Join-Path $root "artifacts/java-tests/$Suite/$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$apiLog = Join-Path $logDirectory 'api.log'
$apiErrors = Join-Path $logDirectory 'api-errors.log'
$previousBaseUrl = $env:IMAGEBOARD_BASE_URL
$api = $null

Push-Location $root
try {
    dotnet build src/Api/ImageBoard.Api.csproj --configuration Release
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось собрать ImageBoard API.' }

    # Системный журнал Kestrel отфильтрован. Готовность проверяем через сам HTTP API.
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        $baseUrl = "http://127.0.0.1:$($listener.LocalEndpoint.Port)"
    } finally {
        $listener.Stop()
    }

    $startInfo = @{
        FilePath = 'dotnet'
        ArgumentList = @('ImageBoard.Api.dll', '--urls', $baseUrl, '--ConnectionStrings:imageboard=')
        WorkingDirectory = Join-Path $root 'src/Api/bin/Release/net10.0'
        RedirectStandardOutput = $apiLog
        RedirectStandardError = $apiErrors
        PassThru = $true
    }
    if ($IsWindows) { $startInfo.WindowStyle = 'Hidden' }
    $api = Start-Process @startInfo

    $live = $false
    $startup = [Diagnostics.Stopwatch]::StartNew()
    while (!$api.HasExited -and $startup.Elapsed.TotalSeconds -lt 30) {
        try {
            $response = Invoke-WebRequest -Uri "$baseUrl/health/live" -NoProxy -TimeoutSec 2 -MaximumRedirection 0
            if ($response.StatusCode -eq 200 -and $response.Content -ceq 'Healthy') {
                $live = $true
                break
            }
        } catch [System.Net.Http.HttpRequestException], [System.Threading.Tasks.TaskCanceledException] {
            # Процесс ещё не начал обслуживать HTTP.
        }
        Start-Sleep -Milliseconds 250
    }
    if (!$live -or $api.HasExited) { throw "API не подтвердил /health/live. Процесс завершён — $($api.HasExited)." }

    $env:IMAGEBOARD_BASE_URL = $baseUrl
    if ($Suite -eq 'Fast') {
        mvn -B -ntp -f tests/EndToEnd/pom.xml test
    } else {
        mvn -B -ntp -f tests/Load/pom.xml gatling:test "-Dgatling.simulationClass=$Simulation"
    }
    if ($LASTEXITCODE -ne 0) { throw "Java-прогон $Suite завершился ошибкой." }
} catch {
    Get-ChildItem -LiteralPath $logDirectory -File | ForEach-Object {
        Write-Output $_.Name
        Get-Content -LiteralPath $_.FullName
    }
    throw
} finally {
    if ($null -ne $api -and !$api.HasExited) {
        Stop-Process -InputObject $api -ErrorAction SilentlyContinue
        $api.WaitForExit(5000) | Out-Null
    }
    $env:IMAGEBOARD_BASE_URL = $previousBaseUrl
    Pop-Location
}
