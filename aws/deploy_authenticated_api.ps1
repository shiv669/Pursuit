param(
    [Parameter(Mandatory=$true)][string]$Region,
    [Parameter(Mandatory=$true)][string]$PrivateArtifactBucket,
    [Parameter(Mandatory=$true)][string]$CognitoDomainPrefix,
    [Parameter(Mandatory=$true)][string]$ExpiryStateMachineArn,
    [Parameter(Mandatory=$true)][string]$CallbackUrl,
    [Parameter(Mandatory=$true)][string]$AllowedOrigin,
    [string]$LogoutUrl = $CallbackUrl,
    [string]$StateTableName = 'pursuit-dev-state',
    [switch]$ConfirmResources
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmResources) {
    throw 'Cognito, API Gateway, Lambda and CloudWatch resources can incur charges. Re-run only after approving those costs.'
}
if ($Region -ne 'ap-southeast-2') { throw 'Pursuit authenticated resources must use ap-southeast-2.' }
if ([Uri]::IsWellFormedUriString($CallbackUrl, [UriKind]::Absolute) -eq $false -or
    [Uri]::IsWellFormedUriString($AllowedOrigin, [UriKind]::Absolute) -eq $false) {
    throw 'CallbackUrl and AllowedOrigin must be valid absolute URLs.'
}
if ([Uri]$AllowedOrigin -and ([Uri]$AllowedOrigin).AbsolutePath -ne '/') {
    throw 'AllowedOrigin must contain only scheme and host, with no path.'
}
$aws = (Get-Command aws -ErrorAction Stop).Source
$existingStack = & $aws cloudformation describe-stacks --stack-name pursuit-dev-authenticated-api --region $Region --no-cli-pager --output json --cli-connect-timeout 5 --cli-read-timeout 15 2>&1
$stackCheck = $LASTEXITCODE
if ($stackCheck -eq 0) { throw 'Authenticated API stack already exists; refusing to update or replace it.' }
if (($existingStack | Out-String) -notmatch 'does not exist') {
    throw "Could not establish authenticated API stack absence (exit $stackCheck): $($existingStack | Out-String)"
}
$root = Split-Path -Parent $PSScriptRoot
$template = Join-Path $PSScriptRoot 'authenticated-api.yaml'
$package = Join-Path $env:TEMP 'pursuit-authenticated-api.zip'
& (Join-Path $PSScriptRoot 'package_authenticated_api.ps1') -OutputPath $package
if (-not (Test-Path -LiteralPath $package -PathType Leaf)) { throw 'Authenticated API package was not produced.' }
$key = 'pursuit/authenticated-api/pursuit-api-' + [Guid]::NewGuid().ToString('N') + '.zip'
$uploadArgs = @('s3','cp',$package,"s3://$PrivateArtifactBucket/$key",'--region',$Region,
    '--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','60')
& $aws @uploadArgs
if ($LASTEXITCODE -ne 0) { throw "AWS artifact upload failed with exit code $LASTEXITCODE." }
$templateUri = 'file://' + ($template -replace '\\','/')
$stackArgs = @('cloudformation','create-stack','--template-body',$templateUri,
    '--stack-name','pursuit-dev-authenticated-api','--capabilities','CAPABILITY_NAMED_IAM',
    '--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','120',
    '--parameters',"ParameterKey=ApiLambdaS3Bucket,ParameterValue=$PrivateArtifactBucket",
    "ParameterKey=ApiLambdaS3Key,ParameterValue=$key",
    "ParameterKey=CognitoDomainPrefix,ParameterValue=$CognitoDomainPrefix",
    "ParameterKey=CallbackUrl,ParameterValue=$CallbackUrl",
    "ParameterKey=LogoutUrl,ParameterValue=$LogoutUrl",
    "ParameterKey=AllowedOrigin,ParameterValue=$AllowedOrigin",
    "ParameterKey=StateTableName,ParameterValue=$StateTableName")
    $stackArgs += "ParameterKey=ExpiryStateMachineArn,ParameterValue=$ExpiryStateMachineArn"
& $aws @stackArgs
if ($LASTEXITCODE -ne 0) { throw "Authenticated API stack creation failed with exit code $LASTEXITCODE." }
$waitArgs = @('cloudformation','wait','stack-create-complete','--stack-name','pursuit-dev-authenticated-api',
    '--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','120')
& $aws @waitArgs
if ($LASTEXITCODE -ne 0) { throw "Authenticated API stack did not reach CREATE_COMPLETE (exit $LASTEXITCODE)." }
$describeArgs = @('cloudformation','describe-stacks','--stack-name','pursuit-dev-authenticated-api',
    '--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
$raw = & $aws @describeArgs
if ($LASTEXITCODE -ne 0) { throw 'CloudFormation stack state could not be verified.' }
$stack = ($raw | ConvertFrom-Json).Stacks[0]
if ($stack.StackStatus -ne 'CREATE_COMPLETE' -and $stack.StackStatus -ne 'UPDATE_COMPLETE') {
    throw "Authenticated API stack is not ready: $($stack.StackStatus)"
}
$stack.Outputs | ForEach-Object { Write-Output ("{0}={1}" -f $_.OutputKey,$_.OutputValue) }
