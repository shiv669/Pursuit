param(
    [Parameter(Mandatory=$true)][string]$Region,
    [string]$TableName = 'pursuit-dev-state',
    [string]$FunctionName = 'pursuit-dev-command',
    [string]$RoleName = 'pursuit-dev-lambda-role',
    [switch]$ConfirmResources
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmResources) { throw 'Deletion is irreversible. Re-run with -ConfirmResources after approval.' }
aws lambda delete-function --function-name $FunctionName --region $Region 2>$null
aws iam delete-role-policy --role-name $RoleName --policy-name pursuit-dev-state-access 2>$null
aws iam delete-role --role-name $RoleName 2>$null
aws dynamodb delete-table --table-name $TableName --region $Region 2>$null
aws logs delete-log-group --log-group-name "/aws/lambda/$FunctionName" --region $Region 2>$null
Write-Output 'Pursuit development resources deletion requested.'
