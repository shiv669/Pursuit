param(
    [Parameter(Mandatory=$true)][string]$PrivateArtifactBucket,
    [string]$Region = 'ap-southeast-2',
    [string]$StackName = 'pursuit-dev-authenticated-api',
    [string]$TwilioSecretParameterName = '/pursuit/dev/twilio',
    [switch]$ConfirmStackUpdate
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmStackUpdate) { throw 'This updates the existing API Lambda role, public Twilio callback route and protected coordinator draft routes. Re-run with -ConfirmStackUpdate only after reviewing the diff.' }
if ($Region -ne 'ap-southeast-2') { throw 'Pursuit resources are restricted to ap-southeast-2.' }
if ($StackName -ne 'pursuit-dev-authenticated-api') { throw 'This script only updates the existing Pursuit authenticated API stack.' }
if ($TwilioSecretParameterName -notmatch '^/pursuit/[A-Za-z0-9/_-]{1,100}$') { throw 'TwilioSecretParameterName must remain under /pursuit/.' }
$aws = (Get-Command aws -ErrorAction Stop).Source
$root = Split-Path -Parent $PSScriptRoot
$package = Join-Path $env:TEMP 'pursuit-authenticated-api-whatsapp.zip'
& (Join-Path $PSScriptRoot 'package_authenticated_api.ps1') -OutputPath $package
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $package -PathType Leaf)) { throw 'Authenticated API package build failed.' }
$stackRaw = & $aws cloudformation describe-stacks --stack-name $StackName --region $Region --no-cli-pager --output json --cli-connect-timeout 5 --cli-read-timeout 30 2>&1
if ($LASTEXITCODE -ne 0) { throw "Could not inspect existing stack (exit $LASTEXITCODE): $($stackRaw | Out-String)" }
$stack = ($stackRaw | ConvertFrom-Json).Stacks[0]
if ($stack.StackStatus -notin @('CREATE_COMPLETE','UPDATE_COMPLETE')) { throw "Refusing deployment while stack is $($stack.StackStatus)." }
$parameterType = & $aws ssm get-parameter --name $TwilioSecretParameterName --query 'Parameter.Type' --region $Region --no-cli-pager --output text --cli-connect-timeout 5 --cli-read-timeout 15 2>&1
if ($LASTEXITCODE -ne 0 -or $parameterType -ne 'SecureString') { throw 'Twilio SecureString must be configured before deployment.' }
$artifactKey = 'pursuit/whatsapp/api-' + [Guid]::NewGuid().ToString('N') + '.zip'
& $aws s3 cp $package "s3://$PrivateArtifactBucket/$artifactKey" --region $Region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 60
if ($LASTEXITCODE -ne 0) { throw "Private package upload failed (exit $LASTEXITCODE)." }
$parameters = @()
foreach ($item in $stack.Parameters) {
    if ($item.ParameterKey -eq 'ApiLambdaS3Key') { $parameters += @{ParameterKey='ApiLambdaS3Key';ParameterValue=$artifactKey} }
    elseif ($item.ParameterKey -eq 'TwilioSecretParameterName') { $parameters += @{ParameterKey='TwilioSecretParameterName';ParameterValue=$TwilioSecretParameterName} }
    else { $parameters += @{ParameterKey=$item.ParameterKey;UsePreviousValue=$true} }
}
if (-not ($parameters | Where-Object ParameterKey -eq 'TwilioSecretParameterName')) {
    $parameters += @{ParameterKey='TwilioSecretParameterName';ParameterValue=$TwilioSecretParameterName}
}
$parameterFile = Join-Path $env:TEMP ('pursuit-update-' + [Guid]::NewGuid().ToString('N') + '.json')
try {
    [IO.File]::WriteAllText($parameterFile, ($parameters | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
    $templateUri = 'file://' + ((Join-Path $PSScriptRoot 'authenticated-api.yaml') -replace '\\','/')
    $parameterUri = 'file://' + ($parameterFile -replace '\\','/')
    & $aws cloudformation update-stack --stack-name $StackName --template-body $templateUri --parameters $parameterUri --capabilities CAPABILITY_NAMED_IAM --region $Region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 60
    if ($LASTEXITCODE -ne 0) { throw "CloudFormation update did not start (exit $LASTEXITCODE)." }
    & $aws cloudformation wait stack-update-complete --stack-name $StackName --region $Region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 120
    if ($LASTEXITCODE -ne 0) { throw 'CloudFormation update did not reach UPDATE_COMPLETE.' }
} finally { Remove-Item -LiteralPath $parameterFile -Force -ErrorAction SilentlyContinue }
$outputs = & $aws cloudformation describe-stacks --stack-name $StackName --region $Region --no-cli-pager --query 'Stacks[0].Outputs' --output json --cli-connect-timeout 5 --cli-read-timeout 30
if ($LASTEXITCODE -ne 0) { throw 'Updated stack outputs could not be verified.' }
($outputs | ConvertFrom-Json) | ForEach-Object { if ($_.OutputKey -eq 'TwilioWebhookUrl') { Write-Output ("Twilio webhook: " + $_.OutputValue) } }
Write-Output 'Existing stack updated. No new database or AWS service was created.'
