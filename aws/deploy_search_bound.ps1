param(
    [Parameter(Mandatory=$true)][switch]$ConfirmCodeUpdate
)
$ErrorActionPreference = 'Stop'
$region = 'ap-southeast-2'
$functions = @(
    @{ Name='pursuit-dev-command'; Handler='pursuit_lambda.handler'; Entry='pursuit_lambda.py'; Package=(Join-Path $env:TEMP 'pursuit-command-lambda.zip'); Builder=(Join-Path $PSScriptRoot 'package_command_lambda.ps1') },
    @{ Name='pursuit-dev-api'; Handler='pursuit_api_lambda.handler'; Entry='pursuit_api_lambda.py'; Package=(Join-Path $env:TEMP 'pursuit-authenticated-api.zip'); Builder=(Join-Path $PSScriptRoot 'package_authenticated_api.ps1') }
)
$aws = (Get-Command aws -ErrorAction Stop).Source
$python = (Get-Command python -ErrorAction Stop).Source
$root = Split-Path -Parent $PSScriptRoot

function Invoke-AwsJson {
    param([string[]]$CliArguments)
    $output = & $script:aws @CliArguments 2>&1
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        throw "AWS CLI failed (exit $exitCode): aws $($CliArguments -join ' ')`n$($output -join "`n")"
    }
    $text = $output -join "`n"
    if (-not $text.Trim()) { throw "AWS CLI returned empty output: aws $($CliArguments -join ' ')" }
    return ($text | ConvertFrom-Json)
}

function Get-ZipDigest {
    param([string]$Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try { return [Convert]::ToBase64String($sha.ComputeHash($stream)) }
    finally { $stream.Dispose(); $sha.Dispose() }
}

if (-not $ConfirmCodeUpdate) { throw 'This updates code on two existing Lambda functions. Review the diff, then rerun with -ConfirmCodeUpdate.' }
foreach ($item in $functions) {
    & $item.Builder -OutputPath $item.Package
    if (-not $?) { throw "Package build failed: $($item.Builder)" }
    if (-not (Test-Path -LiteralPath $item.Package -PathType Leaf)) { throw "Package is missing: $($item.Package)" }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($item.Package)
    try {
        if (-not ($archive.Entries | Where-Object { $_.FullName -eq $item.Entry })) {
            throw "Package lacks the configured handler entry point: $($item.Entry)"
        }
    } finally { $archive.Dispose() }
}

$deployments = @()
foreach ($item in $functions) {
    $configuration = Invoke-AwsJson @('lambda','get-function-configuration','--function-name',$item.Name,
        '--region',$region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
    if ($configuration.Handler -ne $item.Handler) { throw "Unexpected deployed Lambda handler for $($item.Name): $($configuration.Handler)" }
    if ($configuration.LastUpdateStatus -eq 'InProgress') { throw "Lambda update already in progress: $($item.Name)" }
    if ($configuration.LastUpdateStatus -and $configuration.LastUpdateStatus -ne 'Successful') {
        throw "Lambda is not in a healthy update state: $($item.Name) ($($configuration.LastUpdateStatus))"
    }
    $deployments += [pscustomobject]@{ Name=$item.Name; Package=$item.Package; Before=$configuration.CodeSha256; Local=(Get-ZipDigest $item.Package) }
}
$record = [pscustomobject]@{ Region=$region; StartedAt=[DateTime]::UtcNow.ToString('o'); Functions=$deployments }
$recordPath = Join-Path $env:TEMP 'pursuit-search-bound-deployment.json'
$record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $recordPath -Encoding UTF8

foreach ($item in $deployments) {
    Write-Output "Updating code only: $($item.Name); deployed hash before update: $($item.Before)"
    $fileArgument = 'fileb://' + $item.Package
    $update = Invoke-AwsJson @('lambda','update-function-code','--function-name',$item.Name,
        '--zip-file',$fileArgument,'--region',$region,'--no-cli-pager','--output','json',
        '--cli-connect-timeout','5','--cli-read-timeout','60')
    if ($update.CodeSha256 -ne $item.Local) { throw "Update response hash does not match local package: $($item.Name)" }
    $waitOutput = & $script:aws lambda wait function-updated --function-name $item.Name --region $region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 20 2>&1
    $waitExit = $LASTEXITCODE
    if ($waitExit -ne 0) { throw "Lambda update waiter failed (exit $waitExit): $($item.Name); $($waitOutput -join "`n")" }
    $after = Invoke-AwsJson @('lambda','get-function-configuration','--function-name',$item.Name,
        '--region',$region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
    if ($after.LastUpdateStatus -ne 'Successful' -or $after.CodeSha256 -ne $item.Local) {
        throw "Deployed package verification failed: $($item.Name)"
    }
    $item | Add-Member -NotePropertyName After -NotePropertyValue $after.CodeSha256 -Force
    Write-Output "Verified code hash: $($item.Name) $($after.CodeSha256)"
}
$record | Add-Member -NotePropertyName FinishedAt -NotePropertyValue ([DateTime]::UtcNow.ToString('o')) -Force
$record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $recordPath -Encoding UTF8
Write-Output "Code-only deployment hashes recorded at $recordPath"

Push-Location $root
try {
    $report = Join-Path $env:TEMP ('pursuit-search-bound-live-' + [Guid]::NewGuid().ToString('N').Substring(0,12) + '.json')
    & $python 'scripts/live_acceptance.py' '--headed' '--interactive-auth' '--report' $report
    $acceptanceExit = $LASTEXITCODE
    if ($acceptanceExit -ne 0) { throw "Authenticated acceptance failed (exit $acceptanceExit). Report: $report" }
    Write-Output "Authenticated acceptance and search budget checks passed. Report: $report"
} finally { Pop-Location }
