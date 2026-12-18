# Pursuit AWS operations

Every deployment and service operation uses AWS CLI from Windows PowerShell 5.1. Runtime Lambdas use the managed Python SDK. No script runs as part of local tests.

## Existing recovery resources

Region `ap-southeast-2` already contains `pursuit-dev-state`, `pursuit-dev-command`, and the Standard state machine `pursuit-dev-proposal-expiry`. The command Lambda keeps its original handler name `pursuit_lambda.handler`; its root compatibility module now delegates into `src/pursuit`. The package script does not deploy code. `deploy.ps1` can update that function and preserves existing Lambda environment variables, IAM restrictions and the expiry ARN.

The table stores a bounded event aggregate and command receipts. State transitions use revision conditions. Step Functions waits for a proposal's persisted expiry, then invokes the private command Lambda with event, proposal and generation identifiers. Lambda rechecks expiry and proposal state. A delayed workflow cannot revive a superseded proposal. DynamoDB and Step Functions do not share a transaction; proposal persistence can succeed while workflow start fails, so visible failure status and retry/reconciliation are required.

The current source caps proposal search budgets at 40,000 states; the default is 20,000. Invalid, negative, non-integer, or larger values are refused before solver execution. This cap has not been deployed in this phase. Updating it requires packaging and deploying both the internal command Lambda and authenticated API Lambda because they share the command module.

## Build packages without AWS changes

```powershell
.\aws\package_command_lambda.ps1
.\aws\package_authenticated_api.ps1
```

Both scripts create ZIPs under `$env:TEMP`, check every package module and import the extracted configured handler. Neither provisions or updates cloud resources.

## Authenticated hosted product

`authenticated-api.yaml` creates the Cognito public app client, coordinator and participant groups, JWT-authorized API Gateway HTTP API, separate `pursuit-dev-api` Lambda, and a narrowly scoped role. API and internal command Lambdas use the same DynamoDB aggregate, revisions, approval rules, and expiry state machine. API proposal generation starts that existing workflow using a deterministic execution name; the Lambda role has `states:StartExecution` only on the exact discovered workflow ARN. HTTP routes require JWT authorizer scopes. CORS is set to the one Amplify branch origin.

`deploy_product.ps1` is a guarded sequence. The existing Amplify, authenticated API, Cognito, Lambda, DynamoDB, and Step Functions resources were provisioned in earlier work. This script discovers Pursuit-owned resources, checks the private artifact bucket, verifies the existing Standard expiry workflow, packages and uploads the API Lambda, prepares a tagged-stack change set, generates browser configuration from actual outputs, and uploads static frontend files through Amplify's manual deployment flow. The presigned ZIP upload URL remains in memory. It requires `-ConfirmResources`; an existing authenticated stack also requires `-ConfirmStackUpdate`. Do not rerun it as a routine frontend deployment.

Example after explicit approval and selecting a bucket name that the account owns:

```powershell
.\aws\deploy_product.ps1 `
  -PrivateArtifactBucket '<verified-private-pursuit-bucket>' `
  -CognitoDomainPrefix '<unique-lowercase-prefix>' `
  -Region ap-southeast-2 -ConfirmResources
```

For a new authorized deployment only, create separate Cognito users with AWS CLI and place them in `pursuit-coordinators` or `pursuit-participants`. In the existing deployment, the coordinator assigns a verified Cognito `sub` to an event participant label; browser input cannot select an identity or role. Do not create users or update the stack as part of local verification.

## Cost and limits

The existing table and Lambda already incur usage costs. New Amplify hosting, Cognito MAUs, API Gateway calls, API Lambda invocations/logs, and S3 artifacts can incur charges. Standard workflow state transitions are billable; expiry uses one wait state and one guarded command per proposal rather than polling. DynamoDB aggregate rows remain under 400 KiB, but growth should be measured. Deadline enforcement uses trusted Lambda admission time plus conditional proposal/revision state; DynamoDB does not compare wall-clock time at transaction commit.
