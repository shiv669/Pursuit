# Pursuit AWS CLI prototype

All service operations in these scripts call AWS CLI. The Lambda uses the runtime-provided boto3 client for DynamoDB transactions. No API Gateway or public write endpoint is configured. Participant labels remain simulated; invoke permission is the operator boundary for this prototype.

Create resources only after cost approval:

```powershell
.\aws\deploy.ps1 -Region ap-southeast-2 -ConfirmResources
```

Read the event after deployment:

```powershell
.\aws\invoke.ps1 -Region ap-southeast-2 -PayloadFile .\aws\sample-read.json
```

Remove development resources only after approval:

```powershell
.\aws\cleanup.ps1 -Region ap-southeast-2 -ConfirmResources
```

The table stores one canonical event aggregate in a `STATE` row and separate `COMMAND#id` rows. State transitions and receipts share a DynamoDB transaction. The state item is capped below 400 KiB by the application. The aggregate uses a conditional revision write; a conflict causes bounded command reprocessing against a consistent read.

The local test suite does not contact AWS. A local repository run is not evidence of DynamoDB or Lambda deployment.

Proposal expiry uses a Standard Step Functions workflow. It waits until the deadline stored in the proposal, then calls the same Lambda command boundary with the exact event, proposal and generation. The command rechecks the persisted state and deadline; a superseded generation is a no-op. A failed workflow start is returned as `START_FAILED` and is retried by replaying the same `generate_proposal` command ID. The deterministic execution name prevents a lost response from creating a second expiry operation.

After reviewing transition charges, deploy only the expiry extension:

```powershell
.\aws\deploy_workflow.ps1 -Region ap-southeast-2 -ConfirmResources
```

The script uses AWS CLI, adds a narrowly scoped `states:StartExecution` permission to the existing Lambda role, and preserves its environment variables. It does not alter the DynamoDB policy or provision a new table or Lambda. Proposal persistence and `StartExecution` are separate service calls, with no cross-service atomicity claim; `START_FAILED` is persisted where possible and replaying the same proposal command reconciles via the deterministic execution name. Remove only the expiry extension with:

```powershell
.\aws\cleanup_workflow.ps1 -Region ap-southeast-2 -ConfirmResources
```

No Step Functions resource has been provisioned by local development or tests.
