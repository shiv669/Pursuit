# Pursuit

Pursuit recovers commitments after a winter event disruption. It keeps the accepted plan as the reference, marks unsafe work blocked, finds a constrained replacement, binds approvals to relevant changes, and activates only after server-side checks succeed.

## Repository map

```text
src/pursuit/   recovery domain, command processor, repositories, API and Lambda adapters
web/           local control room and Cognito coordinator / participant pages
tests/         independent audits and regression checks
benchmarks/    approval comparisons and synthetic demonstrations
aws/           CLI deployment, package, verification scripts and CloudFormation
```

The root `pursuit_*.py` files are thin import/command compatibility wrappers. Production code lives in `src/pursuit`. `pyproject.toml` provides a setuptools package for editable installation.

## Run locally

Python 3.11 or newer is required. The recovery core has no third-party runtime dependency in local mode.

```powershell
python pursuit_web.py --mode local --port 8765
```

Open `http://127.0.0.1:8765`. The local prototype labels simulated participant approvals. It is not a multiuser authentication environment. Stop it with Ctrl+C.

The guided judge route uses an isolated in-memory event and the production command processor:

```text
http://127.0.0.1:8765/judge.html
```

For Amplify, build a recorded replay from a real local engine and benchmark run, then deploy the static site. The replay is labeled synthetic and recorded, not live AWS activity:

```powershell
$env:PYTHONPATH = 'src;.'
python scripts/build_judge_evidence.py
.\aws\deploy_frontend.ps1 -AppId d3gakev12sg9xo -BranchName main -Region ap-southeast-2
```

The hosted replay URL is `https://main.d3gakev12sg9xo.amplifyapp.com/recorded-demo.html` after the deployment script reports success.

AWS CLI mode uses only the configured command Lambda and makes no local fallback:

```powershell
$env:PURSUIT_LAMBDA_NAME = 'pursuit-dev-command'
python pursuit_web.py --mode aws --region ap-southeast-2 --function $env:PURSUIT_LAMBDA_NAME --port 8765
```

That mode uses the server operator's AWS CLI identity. It is for local operation, not hosted participant access.

## Regression checks

Run from the repository root:

```powershell
python pursuit_audit.py
python pursuit_recovery_tests.py
python pursuit_randomized_tests.py
python pursuit_generalization_tests.py
python pursuit_durable_tests.py
python pursuit_workflow_tests.py
python pursuit_auth_tests.py
python pursuit_web_tests.py --url http://127.0.0.1:8765
node --check web/js/app.js
node --check web/js/participant.js
node --check web/js/coordinator.js
```

The root test scripts call the preserved sources under `tests/`. HTTP authorization tests supply simulated API Gateway authorizer claims; they are not live Cognito evidence.

## Authenticated cloud path

`aws/authenticated-api.yaml` defines the Cognito pool, separate coordinator and participant groups, a public OAuth client with PKCE, a JWT-authorized HTTP API, an API Lambda, and exact-origin CORS. The API Lambda uses the same DynamoDB table and `CommandProcessor` as the internal command Lambda. It starts the existing Step Functions Standard proposal-expiry workflow with a deterministic execution name and records workflow-start status. The workflow stays behind its private Lambda integration.

Coordinator and participant pages are `/coordinator.html` and `/participant.html`. Both use distinct Cognito sessions. The API derives identity from API Gateway's verified claims, then checks the event membership stored by Cognito `sub`. A coordinator must be a member of the `pursuit-coordinators` group. A participant can only decide on changes assigned to their event membership.

The browser configuration has public IDs only. The deployment script writes `web/auth-config.js` from actual CloudFormation outputs; `.gitignore` excludes that file. No access token is persisted after page navigation or sent to logs.

## AWS deployment

The authenticated stack and Amplify hosting are **implemented locally and not deployed or live-verified here**. Creating Amplify, Cognito, API Gateway, Lambda, IAM and CloudWatch resources may incur charges. Do not run the deployment until those costs and the target names are approved.

The guarded PowerShell 5.1 sequence discovers or creates a Pursuit-tagged Amplify app and branch, verifies a private same-region artifact bucket, discovers the existing `pursuit-dev-proposal-expiry` Standard workflow, packages the API Lambda, supplies the exact hosted callback/origin values to CloudFormation, generates public frontend configuration, and deploys the static ZIP. It never updates the existing internal command Lambda or expiry workflow.

```powershell
.\aws\deploy_product.ps1 `
  -PrivateArtifactBucket '<Pursuit-owned-private-bucket-in-ap-southeast-2>' `
  -CognitoDomainPrefix '<globally-unique-lowercase-prefix>' `
  -Region ap-southeast-2 `
  -ConfirmResources
```

If `pursuit-dev-authenticated-api` already exists, inspect its ownership and change set. The script refuses an untagged stack and requires `-ConfirmStackUpdate` before preparing and executing an update:

```powershell
.\aws\deploy_product.ps1 `
  -PrivateArtifactBucket '<Pursuit-owned-private-bucket-in-ap-southeast-2>' `
  -CognitoDomainPrefix '<globally-unique-lowercase-prefix>' `
  -Region ap-southeast-2 `
  -ConfirmResources -ConfirmStackUpdate
```

To build and inspect Lambda ZIPs without AWS changes:

```powershell
.\aws\package_command_lambda.ps1
.\aws\package_authenticated_api.ps1
```

After deployment, inspect stack outputs and create real users from an administrative terminal. Assign the coordinator to the coordinator group; event membership for the coordinator is established when they create an event. Obtain each participant's real `sub` using `admin-get-user`, then assign that subject to the activity label through the authenticated coordinator page.

```powershell
aws cognito-idp admin-create-user --user-pool-id '<UserPoolId>' --username '<coordinator-email>' --region ap-southeast-2 --no-cli-pager
aws cognito-idp admin-add-user-to-group --user-pool-id '<UserPoolId>' --username '<coordinator-email>' --group-name pursuit-coordinators --region ap-southeast-2 --no-cli-pager
aws cognito-idp admin-create-user --user-pool-id '<UserPoolId>' --username '<participant-email>' --region ap-southeast-2 --no-cli-pager
aws cognito-idp admin-add-user-to-group --user-pool-id '<UserPoolId>' --username '<participant-email>' --group-name pursuit-participants --region ap-southeast-2 --no-cli-pager
aws cognito-idp admin-get-user --user-pool-id '<UserPoolId>' --username '<participant-email>' --region ap-southeast-2 --no-cli-pager --query "UserAttributes[?Name=='sub'].Value | [0]" --output text
```

## State and operational boundaries

| Component | Current status |
|---|---|
| Recovery engine, command processor, immutable proposals | Locally implemented and regression tested |
| DynamoDB repository and command Lambda | Deployed previously; recovery/concurrency live checks passed in the supplied verification summary |
| Proposal expiry Standard Workflow | Deployed previously; local definition and command guards tested; two live executions were started, final expiry outcomes were not established |
| Cognito, API Gateway, API Lambda and hosted pages | Implemented locally; not deployed or live-verified |
| Amplify static hosting | Guarded AWS CLI deployment script prepared; not executed |

DynamoDB stores an event aggregate with a 400 KB item limit. Event size is bounded by the import model but must be measured before larger events. The expiry transaction races against activation using persisted revision/state conditions. Admission checks use the Lambda's trusted clock; DynamoDB does not enforce a wall-clock deadline at commit, so a request admitted before expiry can finish committing after the deadline unless a later conditional state transition wins first. Workflow start and proposal persistence are separate AWS operations; a failure is stored as visible workflow status and needs operator retry/reconciliation. No distributed transaction spans Step Functions and DynamoDB.

The API security tests use simulated JWT claims in local Lambda events. Live Cognito sessions, event assignment, CORS from the Amplify domain, and concurrent real participant decisions remain to be verified after deployment. No public API mutation route is unauthenticated. The hosted static site uses managed Cognito login and the API does not depend on a local AWS CLI process.

This phase does not add new AWS resources, deploy Cognito/API Gateway/Amplify, introduce AI, or change the recovery objective. AWS changes use AWS CLI; no Console operations are required.
