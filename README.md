# Pursuit

**A commitment recovery engine for disrupted winter events.** When transport or vendor availability changes, Pursuit finds a constraint-safe replacement and checks whether each person's earlier approval still applies.

**Shivam Gawali · Solo participant · Bharat Builds Winter Hacks**

At a winter wedding, a late shuttle can move dependent activities while catering is already underway and teardown cannot move. Pursuit treats the accepted plan, observed reality, proposed replacement and human approvals as distinct state. An approval is bound to the changed commitment and the assumptions that support it. The appointment can stay the same while the reason someone agreed to it no longer holds.

**Explore the product:** [Live AWS application](https://main.d3gakev12sg9xo.amplifyapp.com/coordinator.html) · [Recorded recovery demonstration](https://main.d3gakev12sg9xo.amplifyapp.com/recorded-demo.html) · [Participant view](https://main.d3gakev12sg9xo.amplifyapp.com/participant.html) · [Source repository](https://github.com/shiv669/Pursuit).

**Verified evidence:** the local suite passed **62 Python tests** during the Phase 29 implementation; the seeded differential suite matched an independent exhaustive oracle on **28/28 small cases**. A historical live authenticated AWS run passed **58/58 assertions across 24 stages with three Cognito identities**. In one computed synthetic 20-participant comparison, dependency-scoped approval requested 1 additional approval (whole-plan requested 20; content-only requested 0 but retained 1 stale approval). The 95% figure applies only to additional requests in that case. Zero-impact cases show no advantage; when all participants are affected, all must reconsider.

**The central question:** when someone says yes, what exactly did they agree to? The winter wedding is the tested application, not a claim that Pursuit is a finished universal coordination platform.

Evidence and recording materials: [sanitized live result](docs/evidence/live-acceptance-summary.json) · [evidence index](docs/submission-evidence.md) · [2:55 storyboard](docs/phase23-video-storyboard.md) · [AWS Builder Center article draft](docs/aws-builder-center-draft.md). No video has been published.

## See the recovery

- [Public product homepage](https://main.d3gakev12sg9xo.amplifyapp.com/) explains the commitment recovery problem and shows the accepted plan beside the recorded recovery. It works without sign-in.
- [Recorded judge demonstration](https://main.d3gakev12sg9xo.amplifyapp.com/recorded-demo.html) — synthetic inputs, recorded output from the domain engine and benchmark; not a live computation.
- [Authenticated coordinator](https://main.d3gakev12sg9xo.amplifyapp.com/coordinator.html)
- [Authenticated participant](https://main.d3gakev12sg9xo.amplifyapp.com/participant.html)

The deployed Cognito pool currently remains administrator-provisioned. This branch adds email-verified self-signup configuration, event-scoped participant invitations, and conversational event creation, but these changes are not live until the reviewed CloudFormation/API/frontend update is deployed. The recorded replay is static and isolated from production events and identities. Its controls browse stored output generated earlier by the production command processor; they do not invoke AWS.

The public `/` route and `/recorded-demo.html` are static Amplify pages. `/coordinator.html` and `/participant.html` are authenticated production pages. Locally, `/judge.html` is the guided simulated engine demo, while `/` opens the local control room backed by the local command server. Public static pages never call that server's `/api/state` or `/api/action` routes.

## Architecture

```mermaid
flowchart LR
  C[Coordinator browser] -->|Cognito JWT| A[API Gateway HTTP API]
  P[Participant browsers] -->|Cognito JWT| A
  A --> L[Authenticated Lambda]
  L --> D[(DynamoDB event revisions)]
  L -->|proposal deadline| S[Step Functions Standard]
  S -->|private expiry command| W[Internal command Lambda]
  W --> D
  H[Amplify static hosting] --> C
  H --> P
```

| Service | Product responsibility |
|---|---|
| Cognito | Authenticated coordinator and participant subjects |
| API Gateway HTTP API | JWT validation and protected browser routes |
| Lambda | Domain command processing and deterministic recovery |
| DynamoDB | Accepted versions, assumptions, proposals, approvals and revisions |
| Step Functions Standard | Durable proposal deadline lifecycle; expiry commands revalidate state |
| Amplify Hosting | Static coordinator, participant and recorded demo pages |
| CloudWatch Logs | Runtime output; event-scoped query collector is provided |

CloudWatch Logs Insights returned **35 records** for the event-scoped query. The result contained 33 `pursuit.api` records with 33 distinct Lambda request IDs and two workflow records, both marked `RUNNING`. API outcome records included event creation, two member assignments, two disruptions, two proposals, three approvals, three refusals, and one activation. Refusal reasons included `APPROVAL_REQUIRED`, `SUPERSEDED`, and `OTHER`. HTTP statuses were 200 (28), 201 (1), 403 (1), and 409 (3). These are log-record counts, not proof that every client request or state transition is represented. The query filtered by the unique test event key, but returned fields omit that key, proposal IDs, and command IDs. The two `RUNNING` workflow records do not establish expiry completion. This is event-scoped operational evidence with partial request correlation, not a complete audit trail. API Gateway's unauthenticated 401 is outside Lambda logs.

## Local quickstart

Python 3.11 or newer. Windows PowerShell, from a fresh checkout:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python pursuit_web.py --mode local --port 18765
```

On macOS or Linux, the equivalent is:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python pursuit_web.py --mode local --port 18765
```

Open `http://127.0.0.1:18765/` for the local control room or `http://127.0.0.1:18765/judge.html` for the guided local demo. Local participant actions are simulated and do not authenticate against Cognito. Stop the server with Ctrl+C.

## Verification evidence

### Live authenticated AWS acceptance

The sanitized result in [`docs/evidence/live-acceptance-summary.json`](docs/evidence/live-acceptance-summary.json) records **PASSED**, 24 stages, 58/58 assertions, three distinct Cognito sessions, region `ap-southeast-2`. It records HTTP 401 for unauthenticated access, 403 for an unassigned participant, 409 for superseded and insufficiently approved activation, successful activation at plan version 2 / event revision 13, zero changed unaffected commitments, zero independently checked hard violations, and refusal of an impossible protected recovery without changing the accepted plan. The fixture was synthetic; authentication and AWS API execution were live. The summary is derived from a private report; its raw file and event key are not published.

Approval state after the second disruption: shuttle approval retained; photographer approval invalidated because `window:photos` changed and then renewed before activation.

Earlier live transaction/race verification recorded duplicate protection, lost-response recovery, revision checks, and protection against competing activation. These checks are separate from the 58 assertions above. The live result is evidence for these runs, not proof of every possible event or concurrency schedule.

### Independent local verification

Run the production audits and Python tests from the root:

```powershell
$env:PYTHONPATH = 'src;.'
python -m unittest discover -s tests -p 'test_*.py' -v
python pursuit_audit.py
python pursuit_recovery_tests.py
python pursuit_randomized_tests.py
python pursuit_generalization_tests.py
python pursuit_durable_tests.py
python pursuit_workflow_tests.py
python pursuit_auth_tests.py
```

The audits include small exhaustive reference checks and synthetic differential cases. They complement the live run; neither substitutes for the other. The live report and test totals above are historical evidence, not results freshly produced by every local run.

### Synthetic approval comparison

For the reported 20-participant synthetic case:

| Policy | Additional requests | Stale approvals retained |
|---|---:|---:|
| Whole plan | 20 | 0 |
| Commitment content only | 0 | 1 |
| Dependency scoped | 1 | 0 |

This is one controlled case, not a claim about real wedding operating time. The local sweep includes cases where zero participants are affected and where all are affected. With zero affected, there is no approval-count advantage to claim; when all are affected, Pursuit must request all decisions again. See `tests/pursuit_approval_sweep.py` and `benchmarks/pursuit_recovery_demo.py` for computed synthetic results.

## AWS operations

Optional Twilio WhatsApp vendor reporting is documented in [`aws/whatsapp.md`](aws/whatsapp.md). A signed inbound report is only a draft until a Cognito-authenticated coordinator confirms it. Review and approval continue through the existing protected product pages.

The live Cognito, Amplify, API Gateway, Lambda, DynamoDB and Step Functions resources are in `ap-southeast-2`. Use AWS CLI from the authenticated operator's PowerShell session; do not expose its credentials to the browser.

Deploy only static frontend changes to the existing Amplify app and branch:

```powershell
python scripts/build_judge_evidence.py
.\aws\deploy_frontend.ps1 -AppId d3gakev12sg9xo -BranchName main -Region ap-southeast-2
```

The full infrastructure script is `aws/deploy_product.ps1`; inspect its change set and resource/cost impact before any run. Packaging checks without deployment:

```powershell
.\aws\package_command_lambda.ps1
.\aws\package_authenticated_api.ps1
```

Run the event-scoped CloudWatch collector after confirming the API log group and telemetry code are present in the deployed Lambda. Substitute a synthetic event key you control:

```powershell
.\scripts\query_acceptance_logs.ps1 -EventId '<your-synthetic-event-id>'
```

It validates the synthetic event ID, sends `start-query` input as a temporary UTF-8 JSON file to avoid Windows PowerShell native argument quoting, polls within a configured bound, and writes results to `%TEMP%`. It does not query other events. The completed query described above returned 35 records and did not establish final workflow expiry.

## Limits and status

- Search can return `FEASIBLE` without proving optimality; exhausted search is not labeled infeasible.
- DynamoDB stores an event aggregate subject to its 400 KB item limit.
- Deadline admission uses the Lambda clock. DynamoDB does not evaluate wall-clock time as a transaction condition; a request admitted before expiry can commit after the deadline unless a competing conditional transition wins first.
- Persisting a proposal and starting its Step Functions execution are separate operations. Start failures are visible and require reconciliation; there is no distributed transaction between them.
- The static replay is recorded evidence, not a live or authenticated session.
- Bedrock inference was unavailable in this account (`NOT_AUTHORIZED` / operation not allowed). Pursuit's recovery and authorization do not depend on Bedrock; no live model results are claimed.
- Pursuit is an individual hackathon submission. AI coding assistance was used during implementation and review. AWS deployment and acceptance execution are documented separately from local and recorded evidence. The AWS resources and acceptance evidence are specific to its synthetic test environment.

Detailed evidence: [submission evidence index](docs/submission-evidence.md), [release acceptance matrix](docs/release-acceptance.md), [CloudWatch collection](docs/cloudwatch-acceptance-query.md), and [video recording checklist](docs/video-recording-checklist.md). Optional model notes: [acceptance and Bedrock](docs/acceptance-and-bedrock.md).
