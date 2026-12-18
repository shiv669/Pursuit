param(
    [Parameter(Mandatory=$true)][string]$Region,
    [string]$TableName = 'pursuit-dev-state',
    [string]$FunctionName = 'pursuit-dev-command',
    [string]$RoleName = 'pursuit-dev-lambda-role',
    [switch]$ConfirmResources
)
$ErrorActionPreference = 'Stop'
function Invoke-AwsChecked {
    param(
        [string]$ExpectedError,
        [string[]]$CliArgs
    )

    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $result = & aws @CliArgs 2>&1
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }

    if ($code -eq 0) { return $true }

    $message = $result | Out-String

    if ($message -match [regex]::Escape($ExpectedError)) {
        return $false
    }

    throw "Unexpected AWS failure ($code): $message"
}
if (-not $ConfirmResources) { throw 'Resource creation can incur charges. Re-run with -ConfirmResources after approval.' }
$root = Split-Path -Parent $PSScriptRoot
$identity = aws sts get-caller-identity --region $Region --output json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $identity.Account) { throw 'AWS identity check failed.' }
$account = $identity.Account
$tableArn = "arn:aws:dynamodb:${Region}:${account}:table/${TableName}"
$logName = "/aws/lambda/${FunctionName}"
$logArn = "arn:aws:logs:${Region}:${account}:log-group:${logName}:log-stream:*"
$tempRoot = [System.IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
$tmp = [System.IO.Path]::GetFullPath((Join-Path $env:TEMP 'pursuit-lambda-package'))
if (-not $tmp.StartsWith($tempRoot, [System.StringComparison]::OrdinalIgnoreCase)) { throw 'Package path escaped the temporary directory.' }
$zip = Join-Path $env:TEMP 'pursuit-lambda.zip'
Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $tmp | Out-Null
$files = @('pursuit_core.py','pursuit_recovery.py','pursuit_repository.py','pursuit_commands.py','pursuit_lambda.py')
foreach ($file in $files) { Copy-Item -LiteralPath (Join-Path $root $file) -Destination $tmp }
Compress-Archive -Path (Join-Path $tmp '*') -DestinationPath $zip -Force

if (-not (Invoke-AwsChecked -ExpectedError "ResourceNotFoundException" -CliArgs @("dynamodb","describe-table","--table-name",$TableName,"--region",$Region,"--output","json"))) {
    aws dynamodb create-table --table-name $TableName --attribute-definitions AttributeName=PK,AttributeType=S AttributeName=SK,AttributeType=S --key-schema AttributeName=PK,KeyType=HASH AttributeName=SK,KeyType=RANGE --billing-mode PAY_PER_REQUEST --tags Key=Project,Value=Pursuit Key=Environment,Value=development --region $Region
    if ($LASTEXITCODE -ne 0) { throw 'DynamoDB table creation failed.' }
}
aws dynamodb wait table-exists --table-name $TableName --region $Region
Invoke-AwsChecked -ExpectedError "ResourceAlreadyExistsException" -CliArgs @("logs","create-log-group","--log-group-name",$logName,"--region",$Region) | Out-Null
if (-not (Invoke-AwsChecked -ExpectedError "NoSuchEntity" -CliArgs @("iam","get-role","--role-name",$RoleName,"--output","json"))) {
    $trust = @{ Version='2012-10-17'; Statement=@(@{ Effect='Allow'; Principal=@{ Service='lambda.amazonaws.com' }; Action='sts:AssumeRole' }) } | ConvertTo-Json -Depth 8
    $trustFile = Join-Path $env:TEMP 'pursuit-trust.json'
    Set-Content -LiteralPath $trustFile -Value $trust -Encoding ascii
    aws iam create-role --role-name $RoleName --assume-role-policy-document "file://$trustFile" --tags Key=Project,Value=Pursuit Key=Environment,Value=development
    if ($LASTEXITCODE -ne 0) { throw 'Lambda role creation failed.' }
}
$roleArn = (aws iam get-role --role-name $RoleName --output json | ConvertFrom-Json).Role.Arn
$policy = @{ Version='2012-10-17'; Statement=@(
    @{ Effect='Allow'; Action=@('dynamodb:GetItem','dynamodb:PutItem','dynamodb:UpdateItem','dynamodb:ConditionCheckItem'); Resource=$tableArn },
    @{ Effect='Allow'; Action=@('logs:CreateLogStream','logs:PutLogEvents'); Resource=$logArn }
) } | ConvertTo-Json -Depth 8
$policyFile = Join-Path $env:TEMP 'pursuit-execution-policy.json'
Set-Content -LiteralPath $policyFile -Value $policy -Encoding ascii
aws iam put-role-policy --role-name $RoleName --policy-name pursuit-dev-state-access --policy-document "file://$policyFile"
if ($LASTEXITCODE -ne 0) { throw 'Least privilege role policy setup failed.' }
Start-Sleep -Seconds 8
if (Invoke-AwsChecked -ExpectedError "ResourceNotFoundException" -CliArgs @("lambda","get-function","--function-name",$FunctionName,"--region",$Region,"--output","json")) {
    aws lambda update-function-code --function-name $FunctionName --zip-file "fileb://$zip" --region $Region
    if ($LASTEXITCODE -ne 0) { throw 'Lambda code update failed.' }
    aws lambda wait function-updated --function-name $FunctionName --region $Region
    $existing = aws lambda get-function-configuration --function-name $FunctionName --region $Region --no-cli-pager --output json | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Existing Lambda configuration could not be read.' }
    $variables = @{}
    if ($existing.Environment -and $existing.Environment.Variables) {
        foreach ($property in $existing.Environment.Variables.PSObject.Properties) { $variables[$property.Name] = $property.Value }
    }
    $variables['PURSUIT_TABLE'] = $TableName
    $environmentPath = Join-Path $env:TEMP 'pursuit-preserved-lambda-environment.json'
    [IO.File]::WriteAllText($environmentPath, (@{ Variables = $variables } | ConvertTo-Json -Depth 8), [Text.UTF8Encoding]::new($false))
    aws lambda update-function-configuration --function-name $FunctionName --role $roleArn --runtime python3.12 --handler pursuit_lambda.handler --timeout 30 --memory-size 256 --environment "file://$environmentPath" --region $Region
    if ($LASTEXITCODE -ne 0) { throw 'Lambda configuration update failed.' }
    aws lambda wait function-updated --function-name $FunctionName --region $Region --no-cli-pager
    if ($LASTEXITCODE -ne 0) { throw 'Lambda configuration update waiter failed.' }
} else {
    aws lambda create-function --function-name $FunctionName --runtime python3.12 --role $roleArn --handler pursuit_lambda.handler --zip-file "fileb://$zip" --timeout 30 --memory-size 256 --environment "Variables={PURSUIT_TABLE=$TableName}" --tags Project=Pursuit,Environment=development --region $Region
}
if ($LASTEXITCODE -ne 0) { throw 'Lambda deployment failed.' }
aws lambda wait function-active --function-name $FunctionName --region $Region
Write-Output "Deployed arn:aws:lambda:${Region}:${account}:function:${FunctionName} with table $TableName"



