# Pursuit control room

Pursuit recovers interconnected human commitments after observed events change. The small browser control room calls the existing command processor, which calls the same recovery and approval engine used by the durable command path. The wedding is disclosed synthetic demonstration data; imported events use the same engine.

## Requirements

Python 3.10 or newer is required. Local application mode uses only the Python standard library. AWS mode additionally needs AWS CLI v2, an authenticated CLI session, and an already deployed private Pursuit Lambda. Simulated participant labels are not production authentication.

## Local startup

From the repository root: 

```powershell
python pursuit_web.py --mode local --port 8765
```

Open http://127.0.0.1:8765. Use **Initialize wedding** for the disclosed synthetic scenario, or paste a validated event JSON definition into **Import event**. Local state is held in memory and resets when the process exits. Stop with Ctrl+C.

An imported definition has `name`, `activities`, `resource_windows`, and `participants`. Each activity uses the existing domain fields: `name`, `duration`, `start`, `window`, `state`, `deps`, `resources`, optional `alternatives`, `consent_to_move`, and `change_prohibited`. Resource windows are `[resource, available_from, available_until]` intervals. The participant map assigns one simulated participant to each activity. Unknown fields, dependencies, invalid windows, and invalid initial schedules are rejected with a validation message.

The disruption controls support observed activity starts, activity time windows, and resource availability windows. The wedding-only shuttle and photographer shortcuts remain limited to the synthetic fixture.

## AWS mode

Set the Lambda name and start with an explicit mode; errors never fall back to local state.

```powershell
$env:PURSUIT_LAMBDA_NAME = 'pursuit-dev-command'
python pursuit_web.py --mode aws --region ap-southeast-2 --function $env:PURSUIT_LAMBDA_NAME --port 8765
```

The server listens only on localhost, uses AWS CLI for the configured Lambda, and never sends AWS credentials to the browser. Check the prominent mode label before entering commands. The Lambda and table must already exist. An empty event read is shown as **NOT_FOUND**; initialize or import an event to create it. AWS execution failures appear as errors, without local fallback.

After the corrected Lambda code has been deployed, verify the existing development resources without creating or deleting infrastructure: 

```powershell
.\aws\verify.ps1 -Region ap-southeast-2 -TableName pursuit-dev-state -FunctionName pursuit-dev-command
```

After explicitly approving Step Functions transition charges and deploying the expiry extension, verify workflow starts too:

```powershell
.\aws\verify.ps1 -Region ap-southeast-2 -TableName pursuit-dev-state -FunctionName pursuit-dev-command -RequireExpiryWorkflow
```

The script invokes only that Lambda and performs a read-only DynamoDB state read. It writes `summary.json` and `summary.txt` under a unique temporary directory. It does not deploy code.

## Local verification

Run from the repository root: 

```powershell
python pursuit_audit.py
python pursuit_recovery_tests.py
python pursuit_randomized_tests.py
python pursuit_generalization_tests.py
python pursuit_durable_tests.py
python pursuit_approval_sweep.py
python pursuit_workflow_tests.py
python pursuit_scale.py
python pursuit_web_tests.py --url http://127.0.0.1:8765
node --check app.js
```

The HTTP regression requires a fresh local server on port 8765. The approval sweep uses synthetic events and calculates all counts from actual proposal transitions; it is not evidence of real-world execution time.

## Authenticated participant API (prepared, not deployed)

The Cognito/API Gateway path is separate from the existing command Lambda and workflow. `pursuit_api.py` accepts only the listed HTTP routes, reads the authenticated subject from API Gateway's verified JWT context, checks event membership stored in the DynamoDB aggregate, and derives the participant label and approval hash on the server. `pursuit_api_lambda.py` is a separate Lambda entry point. The coordinator role is granted through the Cognito `pursuit-coordinators` group; event-specific participant roles are assigned by the coordinator and stored by subject ID. Browser supplied participant names do not grant authority.

Local authorizer tests use simulated API Gateway claims. They do not prove Cognito token signatures, a deployed authorizer, or live multi-user behavior. The new Cognito user pool, authenticated API Lambda, and HTTP API have **not** been deployed. Existing recovery Lambda, DynamoDB table, and expiry workflow are not changed by the authenticated API template.

After approving the new Cognito, API Gateway, Lambda, and CloudWatch resources, use an existing private S3 artifact bucket and the exact static-site callback and origin URLs:

```powershell
.\aws\deploy_authenticated_api.ps1 -Region ap-southeast-2 -PrivateArtifactBucket '<existing-private-bucket>' -CognitoDomainPrefix '<globally-unique-prefix>' -CallbackUrl 'https://<site-host>/participant.html' -AllowedOrigin 'https://<site-host>' -ConfirmResources
```

The script refuses to update an already existing authenticated API stack. It packages the six required Python modules, uploads the archive to the supplied bucket, creates a separate Cognito/API/Lambda stack, then reports its public endpoint and Cognito identifiers. It does not create or modify the existing wedding command Lambda, state table, or Step Functions machine. The stack creation can incur Cognito MAU, Lambda, API Gateway, and CloudWatch charges. A private artifact bucket must already exist; the script does not create one.

Copy `web/auth-config.example.js` to the ignored local `web/auth-config.js` and replace its four public values with the stack outputs. These values are identifiers and endpoints, not secrets. Do not put a client secret or AWS credentials in this file. The participant screen uses Cognito authorization code flow with PKCE, holds the access token in page memory, and calls only the authenticated API. It has no local or unauthenticated write fallback.

Verify the local API boundary with:

```powershell
python pursuit_auth_tests.py
node --check web/participant.js
```
