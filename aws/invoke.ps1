param(
    [Parameter(Mandatory=$true)][string]$Region,
    [Parameter(Mandatory=$true)][string]$PayloadFile,
    [string]$FunctionName = 'pursuit-dev-command'
)
$ErrorActionPreference = 'Stop'
$output = Join-Path $env:TEMP 'pursuit-invoke-result.json'
aws lambda invoke --function-name $FunctionName --region $Region --cli-binary-format raw-in-base64-out --payload "fileb://$PayloadFile" $output
if ($LASTEXITCODE -ne 0) { throw 'Lambda invocation failed.' }
Get-Content -LiteralPath $output -Raw
