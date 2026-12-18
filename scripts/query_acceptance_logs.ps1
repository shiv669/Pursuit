param(
    [Parameter(Mandatory=$true)][string]$EventId,
    [string]$Region = 'ap-southeast-2',
    [int]$WindowHours = 2,
    [int]$MaxPolls = 20
)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PursuitCloudWatch.psm1') -Force
if ($Region -ne 'ap-southeast-2') { throw 'Pursuit logs are queried only in ap-southeast-2.' }
if ($EventId -notmatch '^pursuit-live-[a-f0-9]{12}$') { throw 'Use the synthetic event ID from the sanitized acceptance report.' }
if ($WindowHours -lt 1 -or $WindowHours -gt 24) { throw 'WindowHours must be between 1 and 24.' }
if ($MaxPolls -lt 1 -or $MaxPolls -gt 120) { throw 'MaxPolls must be between 1 and 120.' }
$aws = (Get-Command aws -ErrorAction Stop).Source
function Invoke-AwsJson {
    param([string[]]$CliArgs)
    $prior = $ErrorActionPreference
    try { $ErrorActionPreference = 'Continue'; $raw = & $aws @CliArgs 2>&1; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $prior }
    if ($code -ne 0) {
        $safeClass = Get-PursuitCliFailureCategory -OutputText ($raw | Out-String)
        throw "AWS CLI operation '$($CliArgs[0..1] -join ' ')' failed (exit $code): $safeClass"
    }
    try { return (($raw | Out-String) | ConvertFrom-Json) }
    catch { throw 'AWS CLI returned invalid JSON.' }
}
$start = [DateTimeOffset]::UtcNow.AddHours(-$WindowHours).ToUnixTimeSeconds()
$end = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$request = New-PursuitLogsQueryRequest -EventId $EventId -StartTime $start -EndTime $end
$inputPath = Join-Path $env:TEMP ("pursuit-logs-query-" + [Guid]::NewGuid().ToString('N') + '.json')
try {
    Write-PursuitCliInputFile -InputObject $request -Path $inputPath
    $inputArgument = 'file://' + $inputPath
    $started = Invoke-AwsJson @('logs','start-query','--cli-input-json',$inputArgument,
        '--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
} finally {
    Remove-Item -LiteralPath $inputPath -Force -ErrorAction SilentlyContinue
}
if (-not $started.queryId) { throw 'CloudWatch Logs Insights did not return a query ID.' }
$result = Wait-PursuitLogsQuery -MaxPolls $MaxPolls -Delay { Start-Sleep -Seconds 3 } -Poll {
    Invoke-AwsJson @('logs','get-query-results','--query-id',$started.queryId,
        '--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
}
$output = Join-Path $env:TEMP ("pursuit-cloudwatch-" + $EventId + ".json")
$result | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $output -Encoding UTF8
Write-Output "Query status: $($result.status)"
Write-Output "Records returned: $(@($result.results).Count)"
Write-Output "Sanitized output: $output"
