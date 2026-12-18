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
if ('api_lambda_handler.py' -notin $required -or 'api.py' -notin $required) { throw 'API handler package modules are incomplete.' }
Get-ChildItem -LiteralPath $packageSource -Filter '*.py' | Copy-Item -Destination (Join-Path $work 'pursuit')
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
} finally { $archive.Dispose() }
$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $work
try {
    & python -c 'from pursuit_api_lambda import handler; assert callable(handler)'
    if ($LASTEXITCODE -ne 0) { throw 'Extracted authenticated API Lambda handler could not be imported.' }
} finally {
    if ($null -eq $previousPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
    else { $env:PYTHONPATH = $previousPythonPath }
}
Write-Output "Package ready: $destination"
Write-Output ("Included package modules: " + ($required -join ', '))
Write-Output 'AWS SDK for Python is provided by the managed Lambda Python 3.12 runtime.'
