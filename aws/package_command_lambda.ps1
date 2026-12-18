param([string]$OutputPath = (Join-Path $env:TEMP 'pursuit-command-lambda.zip'))
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
$work = [IO.Path]::GetFullPath((Join-Path $env:TEMP 'pursuit-command-lambda-package'))
$destination = [IO.Path]::GetFullPath($OutputPath)
if (-not $work.StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase) -or
    -not $destination.StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Package work and output paths must remain under the temporary directory.'
}
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $work | Out-Null
New-Item -ItemType Directory -Path (Join-Path $work 'pursuit') | Out-Null
$source = Join-Path $root 'src/pursuit'
$required = @(Get-ChildItem -LiteralPath $source -Filter '*.py' | ForEach-Object { $_.Name })
foreach ($name in @('core.py','recovery.py','repository.py','commands.py','lambda_handler.py')) {
    if ($name -notin $required) { throw "Command Lambda dependency missing: pursuit/$name" }
}
Get-ChildItem -LiteralPath $source -Filter '*.py' | Copy-Item -Destination (Join-Path $work 'pursuit')
Copy-Item -LiteralPath (Join-Path $root 'pursuit_lambda.py') -Destination $work
Remove-Item -LiteralPath $destination -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $work '*') -DestinationPath $destination -Force
$archive = [IO.Compression.ZipFile]::OpenRead($destination)
try {
    $entries = @($archive.Entries | ForEach-Object { $_.FullName.Replace('\','/') })
    foreach ($name in $required) { if ("pursuit/$name" -notin $entries) { throw "ZIP omitted pursuit/$name" } }
    if ('pursuit_lambda.py' -notin $entries) { throw 'ZIP omitted configured pursuit_lambda.handler entry point.' }
} finally { $archive.Dispose() }
$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $work
try {
    & python -c 'from pursuit_lambda import handler; assert callable(handler)'
    if ($LASTEXITCODE -ne 0) { throw 'Extracted Lambda handler could not be imported.' }
} finally {
    if ($null -eq $previousPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
    else { $env:PYTHONPATH = $previousPythonPath }
}
Write-Output "Command Lambda package ready: $destination"
Write-Output ("Included pursuit modules: " + ($required -join ', '))
