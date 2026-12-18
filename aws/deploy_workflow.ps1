param(
    [string]$Region = 'ap-southeast-2',
    [string]$FunctionName = 'pursuit-dev-command',
    [string]$StateMachineName = 'pursuit-dev-proposal-expiry',
    [string]$WorkflowRoleName = 'pursuit-dev-expiry-role',
    [switch]$ConfirmResources
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmResources) { throw 'Standard Workflows incur transition charges. Re-run with -ConfirmResources after approval.' }
$aws = (Get-Command aws -ErrorAction Stop).Source
$work = Join-Path $env:TEMP 'pursuit-expiry-deploy'
New-Item -ItemType Directory -Path $work -Force | Out-Null
function AwsJson([string[]]$CliArgs) {
    $old = $ErrorActionPreference
    try { $ErrorActionPreference = 'Continue'; $raw = & $aws @CliArgs 2>&1; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $old }
    if ($code -ne 0) { throw "AWS CLI failed ($code): $($raw | Out-String)" }
    $text = $raw | Out-String
    if ([string]::IsNullOrWhiteSpace($text)) { return $null }
    return ($text | ConvertFrom-Json)
}
function Test-AwsResource {
    param(
        [string]$ExpectedError,
        [string[]]$CliArgs
    )

    $previous = $ErrorActionPreference

    try {
        $ErrorActionPreference = 'Continue'
        $result = & $aws @CliArgs 2>&1
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }

    if ($code -eq 0) {
        return $true
    }

    $message = $result | Out-String

    if ($message -match [regex]::Escape($ExpectedError)) {
        return $false
    }

    throw "Unexpected AWS failure ($code): $message"
}
function WriteJson([string]$Path, $Value) {
    [IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 30), [Text.UTF8Encoding]::new($false))
}
$identity = AwsJson @('sts','get-caller-identity','--region',$Region,'--no-cli-pager','--output','json')
$account = $identity.Account
$function = AwsJson @('lambda','get-function-configuration','--function-name',$FunctionName,'--region',$Region,'--no-cli-pager','--output','json')
$functionArn = $function.FunctionArn
$lambdaRoleArn = $function.Role
$machineArn = "arn:aws:states:${Region}:${account}:stateMachine:${StateMachineName}"
$roleArn = "arn:aws:iam::${account}:role/${WorkflowRoleName}"

$trustPath = Join-Path $work 'trust.json'
WriteJson $trustPath @{ Version='2012-10-17'; Statement=@(@{ Effect='Allow'; Principal=@{ Service='states.amazonaws.com' }; Action='sts:AssumeRole';
    Condition=@{ StringEquals=@{'aws:SourceAccount'=$account}; ArnLike=@{'aws:SourceArn'=$machineArn} } }) }
$roleExists = Test-AwsResource -ExpectedError "NoSuchEntity" -CliArgs @("iam","get-role","--role-name",$WorkflowRoleName,"--region",$Region,"--no-cli-pager")
if (-not $roleExists) {
    $null = AwsJson @('iam','create-role','--role-name',$WorkflowRoleName,'--assume-role-policy-document',"file://$trustPath",'--tags','Key=Project,Value=Pursuit','Key=Environment,Value=development','--region',$Region,'--no-cli-pager','--output','json')
    Start-Sleep -Seconds 5
} else {
    $roleTags = AwsJson @('iam','list-role-tags','--role-name',$WorkflowRoleName,'--region',$Region,'--no-cli-pager','--output','json')
    if (-not ($roleTags.Tags | Where-Object { $_.Key -eq 'Project' -and $_.Value -eq 'Pursuit' })) {
        throw 'Refusing to modify an existing same-named IAM role without the Pursuit project tag.'
    }
}
$invokePolicyPath = Join-Path $work 'workflow-invoke-policy.json'
WriteJson $invokePolicyPath @{ Version='2012-10-17'; Statement=@(@{ Effect='Allow'; Action=@('lambda:InvokeFunction'); Resource=$functionArn }) }
$null = AwsJson @('iam','put-role-policy','--role-name',$WorkflowRoleName,'--policy-name','pursuit-expiry-invoke','--policy-document',"file://$invokePolicyPath",'--region',$Region,'--no-cli-pager','--output','json')

$definition = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'proposal-expiry.asl.json') -Raw
$definition = $definition.Replace('LAMBDA_ARN',$functionArn)
$definitionPath = Join-Path $work 'definition.json'
[IO.File]::WriteAllText($definitionPath,$definition,[Text.UTF8Encoding]::new($false))
$machineExists = Test-AwsResource -ExpectedError "StateMachineDoesNotExist" -CliArgs @("stepfunctions","describe-state-machine","--state-machine-arn",$machineArn,"--region",$Region,"--no-cli-pager")
if ($machineExists) {
    $machineTags = AwsJson @('stepfunctions','list-tags-for-resource','--resource-arn',$machineArn,'--region',$Region,'--no-cli-pager','--output','json')
    if (-not ($machineTags.tags | Where-Object { $_.key -eq 'Project' -and $_.value -eq 'Pursuit' })) {
        throw 'Refusing to update an existing same-named state machine without the Pursuit project tag.'
    }
    $null = AwsJson @('stepfunctions','update-state-machine','--state-machine-arn',$machineArn,'--role-arn',$roleArn,'--definition',"file://$definitionPath",'--region',$Region,'--no-cli-pager','--output','json')
} else {
    $null = AwsJson @('stepfunctions','create-state-machine','--name',$StateMachineName,'--type','STANDARD','--role-arn',$roleArn,'--definition',"file://$definitionPath",'--tags','key=Project,value=Pursuit','key=Environment,value=development','--region',$Region,'--no-cli-pager','--output','json')
}
$startPolicyPath = Join-Path $work 'lambda-start-policy.json'
WriteJson $startPolicyPath @{ Version='2012-10-17'; Statement=@(@{ Effect='Allow'; Action=@('states:StartExecution'); Resource=$machineArn }) }
$roleName = ($lambdaRoleArn -split '/')[-1]
$null = AwsJson @('iam','put-role-policy','--role-name',$roleName,'--policy-name','pursuit-expiry-start','--policy-document',"file://$startPolicyPath",'--region',$Region,'--no-cli-pager','--output','json')

$vars = @{}
if ($function.Environment -and $function.Environment.Variables) {
    foreach ($property in $function.Environment.Variables.PSObject.Properties) { $vars[$property.Name] = $property.Value }
}
$vars['PURSUIT_EXPIRY_STATE_MACHINE_ARN'] = $machineArn
$envPath = Join-Path $work 'lambda-environment.json'
WriteJson $envPath @{ Variables=$vars }
$null = AwsJson @('lambda','update-function-configuration','--function-name',$FunctionName,'--environment',"file://$envPath",'--region',$Region,'--no-cli-pager','--output','json')
$null = AwsJson @('lambda','wait','function-updated','--function-name',$FunctionName,'--region',$Region,'--no-cli-pager')
$ready = $false
for ($attempt=0; $attempt -lt 10; $attempt++) {
    $state = AwsJson @('stepfunctions','describe-state-machine','--state-machine-arn',$machineArn,'--region',$Region,'--no-cli-pager','--output','json')
    if ($state.status -eq 'ACTIVE') { $ready = $true; break }
    Start-Sleep -Seconds 2
}
if (-not $ready) { throw 'State machine did not become ACTIVE within the bounded readiness window.' }
Write-Output "Ready: $machineArn"
Write-Output 'The existing DynamoDB policy was not changed.'


