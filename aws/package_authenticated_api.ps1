param([string]$OutputPath = (Join-Path $env:TEMP 'pursuit-authenticated-api.zip'))
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
$work = [IO.Path]::GetFullPath((Join-Path $env:TEMP 'pursuit-api-package'))
if (-not $work.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Package work path escaped the temporary directory.'
}
$destination = [IO.Path]::GetFullPath($OutputPath)
if (-not $destination.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Package output must remain under the temporary directory.'
}
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $work | Out-Null
New-Item -ItemType Directory -Path (Join-Path $work 'pursuit') | Out-Null
$packageSource = Join-Path $root 'src/pursuit'
$required = @(Get-ChildItem -LiteralPath $packageSource -Filter '*.py' | ForEach-Object { $_.Name })
if ('api_lambda_handler.py' -notin $required -or 'api.py' -notin $required -or 'whatsapp.py' -notin $required) { throw 'API handler package modules are incomplete.' }
Get-ChildItem -LiteralPath $packageSource -Filter '*.py' | Copy-Item -Destination (Join-Path $work 'pursuit')
# Twilio's official SDK is packaged for the Lambda Python 3.12 x86_64 runtime.
& python -m pip install --disable-pip-version-check --platform manylinux2014_x86_64 `
    --python-version 3.12 --implementation cp --abi cp312 --only-binary=:all: `
    --target $work 'twilio==9.4.5'
if ($LASTEXITCODE -ne 0) { throw 'Could not package the official Twilio Python SDK for Lambda.' }
$entrypoint = Join-Path $root 'pursuit_api_lambda.py'
if (-not (Test-Path -LiteralPath $entrypoint -PathType Leaf)) { throw 'API Lambda compatibility entry point is missing.' }
Copy-Item -LiteralPath $entrypoint -Destination $work
Remove-Item -LiteralPath $destination -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $work '*') -DestinationPath $destination -Force
$archive = [IO.Compression.ZipFile]::OpenRead($destination)
try {
    $included = @($archive.Entries | ForEach-Object { $_.FullName.Replace('\','/') })
    foreach ($name in $required) {
        if ("pursuit/$name" -notin $included) { throw "Package omitted required module: pursuit/$name" }
    }
    if ('pursuit_api_lambda.py' -notin $included) { throw 'Package omitted its configured Lambda handler.' }
    if ('twilio/request_validator.py' -notin $included -or 'twilio/rest/__init__.py' -notin $included) { throw 'Package omitted the official Twilio SDK modules.' }
} finally { $archive.Dispose() }
$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $work
try {
    & python -c 'from pursuit_api_lambda import handler; assert callable(handler)'
    if ($LASTEXITCODE -ne 0) { throw 'Extracted authenticated API Lambda handler could not be imported.' }
    & python -c 'from twilio.request_validator import RequestValidator; from twilio.rest import Client; from twilio.http.http_client import TwilioHttpClient; assert RequestValidator and Client and TwilioHttpClient'
    if ($LASTEXITCODE -ne 0) { throw 'Official Twilio SDK could not be imported from the extracted Lambda package.' }
} finally {
    if ($null -eq $previousPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
    else { $env:PYTHONPATH = $previousPythonPath }
}
Write-Output "Package ready: $destination"
Write-Output ("Included package modules: " + ($required -join ', '))
Write-Output 'AWS SDK for Python is provided by the managed Lambda Python 3.12 runtime.'
