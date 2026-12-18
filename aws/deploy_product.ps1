param(
    [Parameter(Mandatory=$true)][string]$PrivateArtifactBucket,
    [Parameter(Mandatory=$true)][string]$CognitoDomainPrefix,
    [string]$Region = 'ap-southeast-2',
    [string]$AmplifyAppName = 'pursuit-dev-product',
    [string]$BranchName = 'main',
    [string]$StateTableName = 'pursuit-dev-state',
    [string]$ExpiryStateMachineName = 'pursuit-dev-proposal-expiry',
    [switch]$ConfirmResources,
    [switch]$ConfirmStackUpdate
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmResources) { throw 'Creates Amplify, Cognito, API Gateway, Lambda, IAM and CloudWatch resources. Obtain explicit cost approval, then pass -ConfirmResources.' }
if ($Region -ne 'ap-southeast-2') { throw 'Pursuit deployment is pinned to ap-southeast-2.' }
$aws = (Get-Command aws -ErrorAction Stop).Source
$root = Split-Path -Parent $PSScriptRoot
$account = ((& $aws sts get-caller-identity --region $Region --no-cli-pager --output json --cli-connect-timeout 5 --cli-read-timeout 15 2>&1) | ConvertFrom-Json).Account
if ($LASTEXITCODE -ne 0 -or -not $account) { throw 'AWS identity check failed.' }
$stackName = 'pursuit-dev-authenticated-api'
$describeArgs = @('cloudformation','describe-stacks','--stack-name',$stackName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
$prior = $ErrorActionPreference
try { $ErrorActionPreference='Continue'; $stackRaw=& $aws @describeArgs 2>&1; $stackExit=$LASTEXITCODE }
finally { $ErrorActionPreference=$prior }
$stackExists = $stackExit -eq 0
if ($stackExists) {
    $existing = ($stackRaw | Out-String | ConvertFrom-Json).Stacks[0]
    if (-not ($existing.Tags | Where-Object { $_.Key -eq 'Project' -and $_.Value -eq 'Pursuit' })) { throw 'Existing authenticated stack ownership is unverified; refusing update.' }
    if (-not $ConfirmStackUpdate) { throw 'Authenticated stack exists. Review ownership and changes before rerunning with -ConfirmStackUpdate.' }
} elseif (($stackRaw | Out-String) -notmatch 'does not exist') {
    throw "Could not establish authenticated stack ownership/absence (exit $stackExit): $($stackRaw | Out-String)"
}

function Invoke-AwsJson {
    param([string[]]$CliArgs)
    $prior = $ErrorActionPreference
    try { $ErrorActionPreference = 'Continue'; $output = & $aws @CliArgs 2>&1; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $prior }
    if ($code -ne 0) { throw "aws $($CliArgs -join ' ') failed with exit ${code}: $($output | Out-String)" }
    try { return (($output | Out-String) | ConvertFrom-Json) }
    catch { throw "AWS CLI returned invalid JSON for $($CliArgs[0..1] -join ' ')." }
}
function Invoke-AwsText {
    param([string[]]$CliArgs)
    $prior = $ErrorActionPreference
    try { $ErrorActionPreference = 'Continue'; $output = & $aws @CliArgs 2>&1; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $prior }
    if ($code -ne 0) { throw "aws $($CliArgs -join ' ') failed with exit ${code}: $($output | Out-String)" }
    return ($output | Out-String).Trim()
}

# Discover or create this Pursuit-owned static app. No repository credentials are configured.
$apps = Invoke-AwsJson @('amplify','list-apps','--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
$app = @($apps.apps | Where-Object { $_.name -eq $AmplifyAppName }) | Select-Object -First 1
if (-not $app) {
    $created = Invoke-AwsJson @('amplify','create-app','--name',$AmplifyAppName,'--platform','WEB','--tags','Project=Pursuit,Environment=development','--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
    $app = $created.app
}
if (-not $app.appId) { throw 'Amplify application ID was not returned by AWS.' }
$appDetails = Invoke-AwsJson @('amplify','get-app','--app-id',$app.appId,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
if ($appDetails.app.tags.Project -ne 'Pursuit') { throw 'Existing Amplify app is not tagged as Pursuit-owned; refusing to reuse it.' }
$branches = Invoke-AwsJson @('amplify','list-branches','--app-id',$app.appId,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
$branch = @($branches.branches | Where-Object { $_.branchName -eq $BranchName }) | Select-Object -First 1
if (-not $branch) {
    $createdBranch = Invoke-AwsJson @('amplify','create-branch','--app-id',$app.appId,'--branch-name',$BranchName,'--stage','DEVELOPMENT','--tags','Project=Pursuit,Environment=development','--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
    $branch = $createdBranch.branch
}
$verifiedBranch = Invoke-AwsJson @('amplify','get-branch','--app-id',$app.appId,'--branch-name',$BranchName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
if ($verifiedBranch.branch.branchName -ne $BranchName -or $verifiedBranch.branch.branchArn -notmatch "/apps/$([regex]::Escape($app.appId))/branches/$([regex]::Escape($BranchName))$") { throw 'Amplify branch identity did not match the requested app and branch.' }
$hostName = "$BranchName.$($appDetails.app.defaultDomain)"
$origin = "https://$hostName"
$callbacks = "$origin/coordinator.html|$origin/participant.html"

# Refuse a bucket that is already owned by another account or has ambiguous permissions.
$headArgs = @('s3api','head-bucket','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','15')
$prior = $ErrorActionPreference
try { $ErrorActionPreference='Continue'; $head = & $aws @headArgs 2>&1; $headCode=$LASTEXITCODE }
finally { $ErrorActionPreference=$prior }
if ($headCode -ne 0) {
    $message = $head | Out-String
    if ($message -match '404|Not Found|NoSuchBucket') {
        $null = Invoke-AwsJson @('s3api','create-bucket','--bucket',$PrivateArtifactBucket,'--region',$Region,'--create-bucket-configuration',"LocationConstraint=$Region",'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
        Invoke-AwsText @('s3api','put-bucket-tagging','--bucket',$PrivateArtifactBucket,'--tagging','TagSet=[{Key=Project,Value=Pursuit},{Key=Environment,Value=development}]','--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','20') | Out-Null
    } else { throw "Artifact bucket check failed; refusing to assume ownership: $message" }
}
$bucketLocation = Invoke-AwsJson @('s3api','get-bucket-location','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','15')
if ($bucketLocation.LocationConstraint -ne $Region) { throw 'Artifact bucket is not in ap-southeast-2.' }
$bucketTags = Invoke-AwsJson @('s3api','get-bucket-tagging','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','15')
if (-not ($bucketTags.TagSet | Where-Object { $_.Key -eq 'Project' -and $_.Value -eq 'Pursuit' })) { throw 'Artifact bucket is not tagged as Pursuit-owned.' }
Invoke-AwsText @('s3api','put-public-access-block','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--public-access-block-configuration','BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true','--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','20') | Out-Null
Invoke-AwsText @('s3api','put-bucket-ownership-controls','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--ownership-controls','Rules=[{ObjectOwnership=BucketOwnerEnforced}]','--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','20') | Out-Null
Invoke-AwsText @('s3api','put-bucket-encryption','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--server-side-encryption-configuration','Rules=[{ApplyServerSideEncryptionByDefault={SSEAlgorithm=AES256}}]','--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','20') | Out-Null
$publicBlock = Invoke-AwsJson @('s3api','get-public-access-block','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','15')
if (-not $publicBlock.PublicAccessBlockConfiguration.BlockPublicAcls -or -not $publicBlock.PublicAccessBlockConfiguration.IgnorePublicAcls -or -not $publicBlock.PublicAccessBlockConfiguration.BlockPublicPolicy -or -not $publicBlock.PublicAccessBlockConfiguration.RestrictPublicBuckets) { throw 'Artifact bucket public access restrictions did not verify.' }
$ownership = Invoke-AwsJson @('s3api','get-bucket-ownership-controls','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','15')
if (-not ($ownership.Rules | Where-Object { $_.ObjectOwnership -eq 'BucketOwnerEnforced' })) { throw 'Artifact bucket ownership enforcement did not verify.' }
$encryption = Invoke-AwsJson @('s3api','get-bucket-encryption','--bucket',$PrivateArtifactBucket,'--expected-bucket-owner',$account,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','15')
if (-not ($encryption.ServerSideEncryptionConfiguration.Rules | Where-Object { $_.ApplyServerSideEncryptionByDefault.SSEAlgorithm -eq 'AES256' })) { throw 'Artifact bucket encryption did not verify.' }

# Use the already deployed Standard expiry machine; only its exact returned ARN is granted.
$machines = Invoke-AwsJson @('stepfunctions','list-state-machines','--state-machine-type','STANDARD','--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
$table = Invoke-AwsJson @('dynamodb','describe-table','--table-name',$StateTableName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
if ($table.Table.TableStatus -ne 'ACTIVE') { throw "Existing DynamoDB table is not ACTIVE: $($table.Table.TableStatus)" }
$machine = @($machines.stateMachines | Where-Object { $_.name -eq $ExpiryStateMachineName }) | Select-Object -First 1
if (-not $machine) { throw "Required existing expiry workflow was not found: $ExpiryStateMachineName" }
$machineInfo = Invoke-AwsJson @('stepfunctions','describe-state-machine','--state-machine-arn',$machine.stateMachineArn,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
if ($machineInfo.type -ne 'STANDARD' -or $machineInfo.status -ne 'ACTIVE') { throw 'The existing expiry workflow is not active Standard.' }

# Package and upload a private artifact, then create or review the authenticated stack.
$apiZip = Join-Path $env:TEMP 'pursuit-authenticated-api.zip'
& (Join-Path $PSScriptRoot 'package_authenticated_api.ps1') -OutputPath $apiZip
if (-not (Test-Path -LiteralPath $apiZip -PathType Leaf)) { throw 'Authenticated API ZIP was not produced.' }
$apiKey = 'pursuit/authenticated-api/' + [Guid]::NewGuid().ToString('N') + '.zip'
Invoke-AwsText @('s3','cp',$apiZip,"s3://$PrivateArtifactBucket/$apiKey",'--expected-bucket-owner',$account,'--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','60') | Out-Null
$parameters = @(
    "ParameterKey=ApiLambdaS3Bucket,ParameterValue=$PrivateArtifactBucket",
    "ParameterKey=ApiLambdaS3Key,ParameterValue=$apiKey",
    "ParameterKey=CognitoDomainPrefix,ParameterValue=$CognitoDomainPrefix",
    "ParameterKey=CallbackUrl,ParameterValue=$callbacks",
    "ParameterKey=LogoutUrl,ParameterValue=$callbacks",
    "ParameterKey=AllowedOrigin,ParameterValue=$origin",
    "ParameterKey=StateTableName,ParameterValue=$StateTableName",
    "ParameterKey=ExpiryStateMachineArn,ParameterValue=$($machine.stateMachineArn)"
)
$template = 'file://' + ((Join-Path $PSScriptRoot 'authenticated-api.yaml') -replace '\','/')
if ($stackExists) {
    $changeName = 'pursuit-update-' + [Guid]::NewGuid().ToString('N').Substring(0,12)
    $changeArgs = @('cloudformation','create-change-set','--stack-name',$stackName,'--change-set-name',$changeName,'--change-set-type','UPDATE','--template-body',$template,'--capabilities','CAPABILITY_NAMED_IAM','--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','120','--parameters') + $parameters
    $change = Invoke-AwsJson $changeArgs
    $null = Invoke-AwsText @('cloudformation','wait','change-set-create-complete','--stack-name',$stackName,'--change-set-name',$changeName,'--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','120')
    $changes = Invoke-AwsJson @('cloudformation','describe-change-set','--stack-name',$stackName,'--change-set-name',$changeName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
    if ($changes.Status -ne 'CREATE_COMPLETE') { throw "Review change set before proceeding: $($changes.StatusReason)" }
    $changes.Changes | ConvertTo-Json -Depth 12 | Write-Output
    $null = Invoke-AwsJson @('cloudformation','execute-change-set','--stack-name',$stackName,'--change-set-name',$changeName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
    $wait = 'stack-update-complete'
} else {
    $null = Invoke-AwsJson (@('cloudformation','create-stack','--stack-name',$stackName,'--template-body',$template,'--capabilities','CAPABILITY_NAMED_IAM','--tags','Key=Project,Value=Pursuit','Key=Environment,Value=development','--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','120','--parameters') + $parameters)
    $wait = 'stack-create-complete'
} else { throw "Could not inspect authenticated stack (exit $stackExit): $($stackRaw | Out-String)" }
$null = Invoke-AwsText @('cloudformation','wait',$wait,'--stack-name',$stackName,'--region',$Region,'--no-cli-pager','--cli-connect-timeout','5','--cli-read-timeout','120')
$stack = Invoke-AwsJson @('cloudformation','describe-stacks','--stack-name',$stackName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
$outputs = @{}; foreach ($output in $stack.Stacks[0].Outputs) { $outputs[$output.OutputKey] = $output.OutputValue }
if (-not $outputs.ApiEndpoint -or -not $outputs.UserPoolId -or -not $outputs.PublicClientId -or -not $outputs.HostedLogin) { throw 'Authenticated stack outputs are incomplete.' }
$participantUrl = "$origin/participant.html"
$coordinatorUrl = "$origin/coordinator.html"
$config = @{apiBaseUrl=$outputs.ApiEndpoint; cognitoDomain=$outputs.HostedLogin; userPoolId=$outputs.UserPoolId; clientId=$outputs.PublicClientId; issuer="https://cognito-idp.$Region.amazonaws.com/$($outputs.UserPoolId)"; redirectUris=@{coordinator=$coordinatorUrl;participant=$participantUrl}; logoutUris=@{coordinator=$coordinatorUrl;participant=$participantUrl}} | ConvertTo-Json -Compress -Depth 5
$web = Join-Path $root 'web'
$configPath = Join-Path $web 'auth-config.js'
[IO.File]::WriteAllText($configPath,"window.PURSUIT_AUTH_CONFIG = Object.freeze($config);`n",[Text.UTF8Encoding]::new($false))
$staticZip = Join-Path $env:TEMP 'pursuit-static-web.zip'
Remove-Item -LiteralPath $staticZip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $web '*') -DestinationPath $staticZip -Force
$deployment = Invoke-AwsJson @('amplify','create-deployment','--app-id',$app.appId,'--branch-name',$BranchName,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
$uploadUrl = $deployment.zipUploadUrl; $jobId = $deployment.jobId
if (-not $uploadUrl -or -not $jobId) { throw 'Amplify did not return a deployment job and upload URL.' }
# The presigned URL is held in memory and never printed or persisted.
$null = Invoke-WebRequest -Uri $uploadUrl -Method Put -InFile $staticZip -ContentType 'application/zip' -UseBasicParsing -TimeoutSec 90
$null = Invoke-AwsJson @('amplify','start-deployment','--app-id',$app.appId,'--branch-name',$BranchName,'--job-id',$jobId,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','30')
$done = $false
for ($attempt=0; $attempt -lt 40; $attempt++) {
    Start-Sleep -Seconds 10
    $job = Invoke-AwsJson @('amplify','get-job','--app-id',$app.appId,'--branch-name',$BranchName,'--job-id',$jobId,'--region',$Region,'--no-cli-pager','--output','json','--cli-connect-timeout','5','--cli-read-timeout','20')
    $status = $job.job.summary.status
    if ($status -eq 'SUCCEED') { $done=$true; break }
    if ($status -in @('FAILED','CANCELLED')) { throw "Amplify deployment ended with $status." }
}
if (-not $done) { throw 'Amplify deployment did not finish within the bounded 400 second wait.' }
Write-Output "AMPLIFY_URL=$origin"
Write-Output "AMPLIFY_JOB_STATUS=$status"
Write-Output "API_ENDPOINT=$($outputs.ApiEndpoint)"
Write-Output "COGNITO_USER_POOL_ID=$($outputs.UserPoolId)"
Write-Output "COGNITO_PUBLIC_CLIENT_ID=$($outputs.PublicClientId)"
Write-Output "COGNITO_HOSTED_LOGIN=$($outputs.HostedLogin)"
Write-Output "AUTH_STACK_STATUS=$($stack.Stacks[0].StackStatus)"
