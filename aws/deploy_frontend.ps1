param(
    [Parameter(Mandatory=$true)][string]$AppId,
    [Parameter(Mandatory=$true)][string]$BranchName,
    [string]$Region = 'ap-southeast-2',
    [string]$WebRoot = (Join-Path (Split-Path -Parent $PSScriptRoot) 'web'),
    [string]$FrontendRoot = (Join-Path (Split-Path -Parent $PSScriptRoot) 'frontend'),
    [switch]$UseLegacyStatic,
    [string]$ArchivePath = (Join-Path $env:TEMP 'pursuit-static-web.zip'),
    [int]$MaxPolls = 40
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
if ($AppId -notmatch '^d[a-z0-9]{13}$' -or $BranchName -notmatch '^[A-Za-z0-9._-]+$') { throw 'Invalid explicit Amplify app or branch identifier.' }
if ($Region -ne 'ap-southeast-2') { throw 'Pursuit deployment is pinned to ap-southeast-2.' }
$aws = (Get-Command aws -ErrorAction Stop).Source
$python = (Get-Command python -ErrorAction Stop).Source
$root = Split-Path -Parent $PSScriptRoot
$builder = Join-Path $PSScriptRoot 'package_frontend.py'
$siteRoot = $WebRoot
if (-not $UseLegacyStatic) {
    $npm = (Get-Command npm -ErrorAction Stop).Source
    if (-not (Test-Path -LiteralPath (Join-Path $FrontendRoot 'package.json') -PathType Leaf)) { throw 'Next.js frontend package.json is missing.' }
    & $npm run build --prefix $FrontendRoot
    if ($LASTEXITCODE -ne 0) { throw "Next.js static export failed (exit $LASTEXITCODE)." }
    $siteRoot = Join-Path $FrontendRoot 'out'
}
& $python $builder --web-root $siteRoot --output $ArchivePath
if ($LASTEXITCODE -ne 0) { throw "Static archive validation failed (exit $LASTEXITCODE)." }

function Invoke-AwsJson {
    param([string[]]$CliArgs)
    $prior = $ErrorActionPreference
    try { $ErrorActionPreference = 'Continue'; $raw = & $aws @CliArgs 2>&1; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $prior }
    if ($code -ne 0) { throw "aws $($CliArgs -join ' ') failed with exit ${code}: $($raw | Out-String)" }
    try { return (($raw | Out-String) | ConvertFrom-Json) }
    catch { throw "AWS CLI returned invalid JSON for $($CliArgs[0..1] -join ' ')." }
}

$app = Invoke-AwsJson @('amplify','get-app','--app-id',$AppId,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
$branch = Invoke-AwsJson @('amplify','get-branch','--app-id',$AppId,'--branch-name',$BranchName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
if (-not $app.app.appId -or $branch.branch.branchName -ne $BranchName) { throw 'Amplify app and branch validation failed.' }
$deployment = Invoke-AwsJson @('amplify','create-deployment','--app-id',$AppId,'--branch-name',$BranchName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
$uploadUrl = $deployment.zipUploadUrl
$jobId = $deployment.jobId
if (-not $uploadUrl -or -not $jobId) { throw 'Amplify did not return a deployment job and upload URL.' }
try {
    $null = Invoke-WebRequest -Uri $uploadUrl -Method Put -InFile $ArchivePath -ContentType 'application/zip' -UseBasicParsing -TimeoutSec 90
} catch { throw "Amplify archive upload failed: $($_.Exception.Message)" }
$null = Invoke-AwsJson @('amplify','start-deployment','--app-id',$AppId,'--branch-name',$BranchName,'--job-id',$jobId,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
$status = 'RUNNING'
for ($poll = 0; $poll -lt $MaxPolls; $poll++) {
    Start-Sleep -Seconds 10
    $job = Invoke-AwsJson @('amplify','get-job','--app-id',$AppId,'--branch-name',$BranchName,'--job-id',$jobId,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
    $status = $job.job.summary.status
    if ($status -eq 'SUCCEED') { break }
    if ($status -in @('FAILED','CANCELLED')) { throw "Amplify deployment ended with $status." }
}
if ($status -ne 'SUCCEED') { throw "Amplify deployment did not finish within $($MaxPolls * 10) seconds." }
$origin = "https://$BranchName.$($app.app.defaultDomain)"
$archive = [System.IO.Compression.ZipFile]::OpenRead($ArchivePath)
try {
    $paths = @('/') + @($archive.Entries | ForEach-Object { '/' + $_.FullName })
    foreach ($path in $paths) {
        $entryName = if ($path -eq '/') { 'index.html' } else { $path.TrimStart('/') }
        $entry = $archive.GetEntry($entryName)
        if (-not $entry) { throw "Validated deployment archive lost $path." }
        $expectedStream = $entry.Open(); $expectedMemory = New-Object System.IO.MemoryStream
        try { $expectedStream.CopyTo($expectedMemory); $expected = $expectedMemory.ToArray() }
        finally { $expectedStream.Dispose(); $expectedMemory.Dispose() }
        $request = [Net.HttpWebRequest]::Create("$origin$path")
        $request.Timeout = 15000; $request.ReadWriteTimeout = 15000
        try { $response = $request.GetResponse() }
        catch { throw "Post-deployment HTTP check failed for ${path}: $($_.Exception.Message)" }
        try {
            $contentType = $response.ContentType.ToLowerInvariant()
            $extension = [IO.Path]::GetExtension($entryName).ToLowerInvariant()
            if ($extension -eq '.js') {
                if ($contentType -notmatch 'javascript') { throw "Unexpected content type for ${path}: $contentType" }
            } elseif ($extension -eq '.json') {
                if ($contentType -notmatch 'application/json') { throw "Unexpected content type for ${path}: $contentType" }
            } elseif ($extension -eq '.html' -and $contentType -notmatch 'text/html') { throw "Unexpected content type for ${path}: $contentType" }
            elseif ($extension -eq '.css' -and $contentType -notmatch 'text/css') { throw "Unexpected content type for ${path}: $contentType" }
            elseif ($extension -eq '.svg' -and $contentType -notmatch 'image/svg\+xml') { throw "Unexpected content type for ${path}: $contentType" }
            $stream = $response.GetResponseStream(); $memory = New-Object System.IO.MemoryStream
            try { $stream.CopyTo($memory); $actual = $memory.ToArray() }
            finally { $stream.Dispose(); $memory.Dispose() }
            if ($actual.Length -eq 0) { throw "Empty response for $path." }
            $actualText = [Text.Encoding]::UTF8.GetString($actual)
            if ($extension -match '^\.(css|js)$' -and $actualText -match '(?is)^\s*<!doctype html|^\s*<html') { throw "HTML fallback returned for asset $path." }
            $expectedHash = [Convert]::ToBase64String([Security.Cryptography.SHA256]::Create().ComputeHash($expected))
            $actualHash = [Convert]::ToBase64String([Security.Cryptography.SHA256]::Create().ComputeHash($actual))
            if ($expectedHash -ne $actualHash) { throw "Served bytes differ from packaged asset: $path." }
            Write-Output "HTTP_ASSET_OK=$path $contentType $($actual.Length) bytes"
        } finally { $response.Dispose() }
    }
} finally { $archive.Dispose() }
Write-Output "AMPLIFY_JOB_STATUS=$status"
Write-Output "AMPLIFY_URL=$origin"
Write-Output "AMPLIFY_JOB_ID=$jobId"
