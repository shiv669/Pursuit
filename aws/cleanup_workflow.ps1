param(
    [string]$Region = 'ap-southeast-2',
    [string]$FunctionName = 'pursuit-dev-command',
    [string]$StateMachineName = 'pursuit-dev-proposal-expiry',
    [string]$WorkflowRoleName = 'pursuit-dev-expiry-role',
    [switch]$ConfirmResources
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmResources) { throw 'This removes only Pursuit expiry resources. Re-run with -ConfirmResources after approval.' }
$aws = (Get-Command aws -ErrorAction Stop).Source
function RemoveRolePolicy([string]$Role,[string]$Policy) {
    $read = & $aws iam get-role-policy --role-name $Role --policy-name $Policy --region $Region --no-cli-pager 2>&1
    $code = $LASTEXITCODE
    if ($code -eq 0) {
        $null = & $aws iam delete-role-policy --role-name $Role --policy-name $Policy --region $Region --no-cli-pager 2>&1
        if ($LASTEXITCODE -ne 0) { throw "Could not remove inline policy $Policy from $Role." }
    } elseif (($read | Out-String) -notmatch 'NoSuchEntity|cannot be found') {
        throw "Could not inspect inline policy $Policy on ${Role}: $($read | Out-String)"
    }
}
$identity = & $aws sts get-caller-identity --region $Region --no-cli-pager --output json 2>&1
if ($LASTEXITCODE -ne 0) { throw "AWS identity check failed: $($identity | Out-String)" }
$account = (($identity | Out-String) | ConvertFrom-Json).Account
$machineArn = "arn:aws:states:${Region}:${account}:stateMachine:${StateMachineName}"
$machine = & $aws stepfunctions describe-state-machine --state-machine-arn $machineArn --region $Region --no-cli-pager --output json 2>&1
if ($LASTEXITCODE -eq 0) {
    $tags = & $aws stepfunctions list-tags-for-resource --resource-arn $machineArn --region $Region --no-cli-pager --output json 2>&1
    if ($LASTEXITCODE -ne 0) { throw "Cannot verify state machine ownership: $($tags | Out-String)" }
    if (-not ((($tags | Out-String) | ConvertFrom-Json).tags | Where-Object { $_.key -eq 'Project' -and $_.value -eq 'Pursuit' })) {
        throw 'Refusing to delete a same-named state machine without the Pursuit project tag.'
    }
    $active = & $aws stepfunctions list-executions --state-machine-arn $machineArn --status-filter RUNNING --region $Region --no-cli-pager --output json 2>&1
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect workflow executions: $($active | Out-String)" }
    if ((($active | Out-String) | ConvertFrom-Json).executions.Count -gt 0) { throw 'Running expiry executions exist; cleanup refused.' }
    $null = & $aws stepfunctions delete-state-machine --state-machine-arn $machineArn --region $Region --no-cli-pager 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'Could not delete the Pursuit expiry state machine.' }
}
$fn = & $aws lambda get-function-configuration --function-name $FunctionName --region $Region --no-cli-pager --output json 2>&1
if ($LASTEXITCODE -ne 0) { throw "Cannot inspect Lambda configuration: $($fn | Out-String)" }
$config = ($fn | Out-String) | ConvertFrom-Json
$variables = @{}
foreach ($p in $config.Environment.Variables.PSObject.Properties) {
    if ($p.Name -ne 'PURSUIT_EXPIRY_STATE_MACHINE_ARN') { $variables[$p.Name] = $p.Value }
}
$envPath = Join-Path $env:TEMP 'pursuit-workflow-cleanup-env.json'
[IO.File]::WriteAllText($envPath, (@{Variables=$variables} | ConvertTo-Json -Depth 8), [Text.UTF8Encoding]::new($false))
$null = & $aws lambda update-function-configuration --function-name $FunctionName --environment "file://$envPath" --region $Region --no-cli-pager 2>&1
if ($LASTEXITCODE -ne 0) { throw 'Could not remove only the workflow ARN from Lambda configuration.' }
$null = & $aws lambda wait function-updated --function-name $FunctionName --region $Region --no-cli-pager 2>&1
if ($LASTEXITCODE -ne 0) { throw 'Lambda configuration waiter failed.' }
$lambdaRole = ($config.Role -split '/')[-1]
RemoveRolePolicy $lambdaRole 'pursuit-expiry-start'
$workflowRole = & $aws iam get-role --role-name $WorkflowRoleName --region $Region --no-cli-pager --output json 2>&1
if ($LASTEXITCODE -eq 0) {
    $workflowRoleObject = ($workflowRole | Out-String) | ConvertFrom-Json
    $tag = $workflowRoleObject.Role.Tags | Where-Object { $_.Key -eq 'Project' -and $_.Value -eq 'Pursuit' }
    if (-not $tag) { throw 'Refusing to remove a same-named IAM role without the Pursuit project tag.' }
    RemoveRolePolicy $WorkflowRoleName 'pursuit-expiry-invoke'
    $null = & $aws iam delete-role --role-name $WorkflowRoleName --region $Region --no-cli-pager 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'Could not remove the tagged Pursuit expiry role.' }
} elseif (($workflowRole | Out-String) -notmatch 'NoSuchEntity|cannot be found') {
    throw "Could not inspect expiry role: $($workflowRole | Out-String)"
}
Write-Output 'Pursuit expiry workflow resources removed. DynamoDB and command Lambda were preserved.'
