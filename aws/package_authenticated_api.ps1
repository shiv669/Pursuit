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
$required = @('pursuit_api_lambda.py','pursuit_api.py','pursuit_commands.py',
              'pursuit_repository.py','pursuit_core.py','pursuit_recovery.py')
foreach ($name in $required) {
    $source = Join-Path $root $name
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Required module missing: $name" }
    Copy-Item -LiteralPath $source -Destination $work
}
Remove-Item -LiteralPath $destination -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $work '*') -DestinationPath $destination -Force
$archive = [IO.Compression.ZipFile]::OpenRead($destination)
try {
    $included = @($archive.Entries | ForEach-Object { $_.Name })
    foreach ($name in $required) {
        if ($name -notin $included) { throw "Package omitted required module: $name" }
    }
} finally { $archive.Dispose() }
Write-Output "Package ready: $destination"
Write-Output ("Included modules: " + ($required -join ', '))
Write-Output 'AWS SDK for Python is provided by the managed Lambda Python 3.12 runtime.'
