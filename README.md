# Pursuit

**A commitment recovery engine for disrupted winter events.**

Built by Shivam Gawali | Solo submission | Bharat Builds Winter Hacks 2026

## Try Pursuit

| Resource | Link |
|---|---|
| Live AWS application | [Open Pursuit](https://main.d3gakev12sg9xo.amplifyapp.com/) |
| Video demonstration | [Watch the demonstration](https://drive.google.com/file/d/1ObPDdGSKSw7Ci2RgK5Of22VpqbQMf_Oi/view?usp=drivesdk) |
| Interactive recorded demonstration | [Explore without signing in](https://main.d3gakev12sg9xo.amplifyapp.com/recorded-demo.html) |
| Coordinator interface | [Coordinate an event](https://main.d3gakev12sg9xo.amplifyapp.com/coordinator.html) |
| Participant interface | [Join an event](https://main.d3gakev12sg9xo.amplifyapp.com/participant.html) |

## Problem

At a winter wedding, fog can delay transportation and disrupt dependent activities. Rescheduling becomes difficult when participants have different availability windows, shared resources, dependencies and commitments that cannot be moved.

Finding a feasible replacement schedule does not necessarily mean that everyone affected has agreed to it.

Pursuit handles both schedule recovery and the validity of participant approvals.

Although the demonstrated application is a winter wedding, the underlying recovery model can represent other coordination problems involving disrupted schedules, constrained resources and human commitments.

## How Pursuit works

Pursuit maintains separate representations of:

* The currently accepted schedule.
* Observed disruptions.
* Proposed replacement schedules.
* Participant approvals.
* Versioned assumptions supporting each approval.

A deterministic constraint solver searches for replacement schedules while respecting hard constraints and minimizing unnecessary changes.

Each approval is associated with a SHA256 fingerprint containing the relevant commitment details and supporting assumption versions.

When a new proposal is generated, Pursuit retains unaffected approvals and requests renewed consent where necessary.

The backend refuses activation when required approvals are missing, outdated or otherwise invalid.

An unchanged appointment can still require renewed approval if the conditions supporting the original agreement have changed.

## Demonstrated winter wedding scenario

| Commitment | Original time | Recovered time |
|---|---:|---:|
| Rahul: Shuttle arrival | 3:00 PM | 3:35 PM |
| Maya: Photography | 3:20 PM | 3:55 PM |
| Priya: Ceremony | 4:30 PM | 4:30 PM |

Rahul reports that the shuttle arrived late.

The coordinator confirms the disruption, and Pursuit generates a replacement schedule.

Rahul and Maya independently approve their proposed commitments.

Maya's availability window subsequently changes from 3:20 PM through 4:30 PM to 3:55 PM through 4:30 PM.

Her photography appointment remains at 3:55 PM, but the assumptions supporting her original approval have changed.

Pursuit:

* Retains Rahul's unaffected approval.
* Invalidates Maya's outdated approval.
* Preserves the protected ceremony time.
* Prevents activation until the required approval is renewed.
* Persists the authorized replacement after successful activation.

The wedding is a synthetic demonstration scenario. Authenticated AWS execution, recorded local engine output and synthetic benchmarks are treated as separate evidence classes.

## Verification results

| Verification | Result |
|---|---:|
| Latest reported Python regression suite | 64 passed |
| Independent exhaustive reference comparisons | 28/28 |
| Historical live AWS acceptance assertions | 58/58 |
| Historical live acceptance stages | 24 |
| Distinct Cognito identities in historical acceptance | 3 |
| Recently inspected successful expiry workflow executions | 10 |
| Inspected executions matched to persisted EXPIRED proposals | 2 |

These results represent different verification activities. They are not combined into a universal accuracy or reliability percentage.

### Approval policy comparison

In a controlled synthetic scenario involving twenty participants:

| Approval policy | Additional requests | Stale approvals retained |
|---|---:|---:|
| Request every approval again | 20 | 0 |
| Reuse approvals based only on commitment content | 0 | 1 |
| Pursuit dependency scoped approval | 1 | 0 |

Pursuit required 95% fewer additional approval requests than the whole plan policy in this particular experiment, without retaining stale approvals.

This is not a general claim about every event.

When no participants are affected, there is no approval count advantage. When all participants are affected, all required approvals must be renewed.

See `tests/pursuit_approval_sweep.py` and `benchmarks/pursuit_recovery_demo.py` for the synthetic evaluation.

## Judge walkthrough

### Option 1: Explore without signing in

Open the [recorded interactive demonstration](https://main.d3gakev12sg9xo.amplifyapp.com/recorded-demo.html).

No account is required.

The replay demonstrates:

* Initial event commitments.
* Disruption reporting.
* Schedule recovery.
* Participant approvals.
* Selective approval invalidation and retention.
* Unauthorized activation restrictions.
* Comparative benchmark evidence.

The replay presents previously recorded output generated by the production domain engine using synthetic inputs and an in-memory repository.

It does not invoke the live AWS backend or perform new recovery computations.

### Option 2: Try the live application

1. Open the [coordinator interface](https://main.d3gakev12sg9xo.amplifyapp.com/coordinator.html).
2. Create an account and verify your email.
3. Create an event through the conversational setup.
4. Define commitments, participants, availability windows and dependencies.
5. Generate invitation links for participants.
6. Open the invitations using independent browser profiles.
7. Report a disruption from a participant account.
8. Confirm the report from the coordinator account.
9. Generate a replacement schedule.
10. Approve the proposed commitments from participant accounts.
11. Change a supporting assumption and observe which approvals remain valid.
12. Activate the replacement once all required approvals are valid.

### Important when testing multiple accounts

Use independent browser profiles or isolated browser environments for different identities.

Multiple windows or tabs in the same browser profile can share authentication state.

Each coordinator and participant should have their own authenticated session.

Participants may require an invitation or event reference when accessing an event from another device.

For a quick evaluation without account creation, use the public recorded demonstration.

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
  H[Amplify Next.js hosting] --> C
  H --> P
```

| Service | Product responsibility |
|---|---|
| Amazon Cognito | Authenticated coordinator and participant identities, registration and email verification |
| Amazon API Gateway HTTP API | JWT validation and protected browser routes |
| AWS Lambda | Domain command processing, deterministic recovery and authorization |
| Amazon DynamoDB | Accepted versions, assumptions, proposals, approvals, command receipts and revisions |
| AWS Step Functions Standard | Durable proposal deadline lifecycle and expiry workflow |
| AWS Amplify Hosting | Next.js static export, authenticated interfaces and recorded demonstration |
| Amazon CloudWatch Logs | Runtime operational evidence |
| AWS CloudFormation | Infrastructure configuration and deployment |
| AWS IAM | Scoped service permissions |
| Amazon S3 | Deployment artifact storage |
| AWS Systems Manager Parameter Store | Runtime configuration for optional WhatsApp integration |

Deployment region: `ap-southeast-2`

The core recovery and authorization mechanisms are deterministic and do not depend on an external language model.

## Technology stack

| Layer | Technology |
|---|---|
| Frontend | Next.js, React, TypeScript |
| Backend | Python, AWS Lambda |
| API | Amazon API Gateway |
| Authentication | Amazon Cognito, OAuth authorization code flow with PKCE |
| Persistence | Amazon DynamoDB |
| Workflow orchestration | AWS Step Functions |
| Infrastructure | AWS CloudFormation, AWS CLI |
| Observability | Amazon CloudWatch |
| Hosting | AWS Amplify |
| Optional messaging | Twilio WhatsApp API |
| Verification | Python unittest, independent exhaustive oracle, seeded differential tests |

## Engineering design

### Constraint recovery

The recovery engine checks:

* Availability windows.
* Activity duration.
* Dependency ordering.
* Shared resource conflicts.
* Observed activity changes.
* Fixed and protected commitments.
* Existing accepted work.

The solver uses bounded search with constraint validation and pruning.

The optimization objective prioritizes consistency with observed facts, preservation of existing accepted work, minimizing changed commitments and reducing positive delay.

Search outcomes distinguish:

| Outcome | Meaning |
|---|---|
| OPTIMAL | The explored search completed and established the best result under its objective |
| FEASIBLE | A valid result was found without establishing optimality |
| INFEASIBLE | The completed search established that no valid solution exists |
| SEARCH_EXHAUSTED | The search budget ended without establishing feasibility or infeasibility |

A bounded or localized search does not claim global optimality for the entire scheduling problem.

### Approval fingerprints

Each approval is associated with a fingerprint derived from:

* Relevant commitment details.
* Commitment versions.
* Supporting assumption versions.
* Relevant dependency relationships.

SHA256 is used to generate the fingerprint from canonicalized requirement content.

When the assumptions supporting an approval change, the previous approval may no longer match the new requirement.

Pursuit checks approval validity against the current proposal rather than treating an earlier approval as permanently reusable.

Fingerprint validation is separate from authentication and membership authorization.

### Selective approval retention

Requiring every participant to approve again creates unnecessary coordination work.

Reusing approvals based only on unchanged appointment details can preserve outdated consent.

Pursuit compares the approval requirements of the previous and revised proposals, retaining approval evidence only when the corresponding requirement remains valid.

### Transactional consistency

DynamoDB conditional transactions and expected event revisions protect state updates against conflicting commands.

The backend checks the expected revision before committing a state transition.

Command receipts support idempotent retries when the same command identifier and request content are reused.

Reusing the same command identifier with different request content is rejected.

This protects supported retry operations. It does not automatically deduplicate semantically identical requests submitted with different identifiers.

### Activation boundary

A feasible recovery is a proposal, not an automatically accepted schedule.

Activation independently validates:

* Proposal freshness.
* Proposal expiry.
* Required participant approvals.
* Relevant assumption versions.
* Accepted plan version.
* Hard scheduling constraints.
* Protected commitments.
* Expected event revision.

The accepted schedule is not replaced until activation checks succeed.

### Event authorization

Coordinator and participant permissions are scoped to event membership.

The creator of an event receives coordinator permissions for that event.

Participant views are restricted to their relevant commitments and decision information.

Invitations are scoped, time limited and consumed through the membership command path. Invitation tokens are hashed before persistence.

Selecting the coordinator interface does not grant coordinator privileges.

### Proposal expiry

After a proposal is persisted, AWS Step Functions starts a deadline workflow.

When the workflow reaches the deadline, the private command Lambda checks the proposal state and generation before applying expiry.

Successful workflow execution and persisted proposal expiration are treated as separate verification outcomes.

### Conversational disruption reporting

Supported natural language descriptions are interpreted into structured disruption drafts.

For example:

> Shuttle arrival actually started at 3:35 PM.

Pursuit interprets the report using the event context and presents it for confirmation.

Unsupported or ambiguous descriptions require clarification.

A proposed interpretation does not automatically mutate the accepted plan.

The current interpreter is deterministic and supports a limited range of disruption descriptions.

## Engineering challenges and how they were addressed

### 1. Amazon Bedrock access restrictions

Amazon Bedrock inference was originally investigated for natural language disruption interpretation.

However, inference requests in the AWS account used for this hackathon returned authorization errors, including `NOT_AUTHORIZED`.

Rather than making the core application dependent on an unavailable model or fabricating successful inference results, I implemented a deterministic language interpreter for supported disruption descriptions.

The recovery solver and authorization mechanism remain independent of language model availability.

This allowed the core product to remain functional under the available AWS account constraints.

No operational Bedrock inference is claimed.

### 2. Twilio WhatsApp integration

I investigated WhatsApp as an additional reporting channel because vendors may prefer sending a message rather than opening a separate application.

The implementation uses Twilio webhook signature validation, registered sender association, event membership checks and message identifier based duplicate protection.

An inbound report becomes a draft that requires coordinator confirmation before it affects event state.

During development, the inbound WhatsApp workflow was exercised, but custom outbound delivery encountered problems in the trial environment.

Successful delivery of outbound notifications to participant handsets was not established.

The exact provider-side cause of the outbound failure was not conclusively verified.

Rather than depend on an unreliable notification path, the complete recovery and approval workflow remains available through the authenticated web application.

See [WhatsApp integration documentation](aws/whatsapp.md).

### 3. Scheduling feasibility versus participant authorization

An early challenge was distinguishing between a schedule that satisfies mathematical constraints and a schedule that participants have authorized.

A recovery solver can find a technically feasible replacement without establishing that affected participants still agree.

I separated recovery generation from activation and introduced explicit approval requirements.

This allows Pursuit to reject an otherwise feasible schedule when required consent is missing or outdated.

### 4. Approval invalidation without changing appointment times

Comparing appointment times alone was insufficient to establish whether previous approvals remained valid.

A participant's availability or another supporting assumption could change while the resulting appointment remained identical.

I introduced versioned assumptions and requirement fingerprints so the approval mechanism can detect these changes.

The synthetic approval comparison evaluates this behavior against whole plan approval renewal and commitment content only reuse.

### 5. Bounded search and correctness

The scheduling problem involves combinations of time windows, dependencies, resources and protected commitments.

An exhaustive approach does not scale indefinitely.

I implemented bounded search and explicit search outcomes rather than treating an incomplete search as proof of infeasibility.

The recovery algorithm was compared against an independently implemented exhaustive reference solver on small seeded cases.

### 6. Concurrent updates and duplicate requests

Multiple participants may approve or report changes at overlapping times.

Network failures can also cause clients to retry commands.

I used conditional DynamoDB transactions, expected event revisions and command receipts to protect against conflicting state transitions and supported duplicate retries.

Earlier live verification exercised revision conflicts, lost response recovery and competing activation.

### 7. Authentication and event onboarding

The earlier product required more technical account and event configuration.

I implemented event scoped invitation flows, email verified Cognito registration and conversational event creation to reduce onboarding friction.

Testing multiple identities also exposed session sharing problems when coordinator and participant accounts were opened within the same browser profile.

The frontend was improved to display authenticated identity information, support account switching and stop repeated unauthorized polling.

Independent browser profiles remain recommended for multi-account demonstrations.

### 8. Frontend migration

The initial implementation used a static HTML and JavaScript interface.

As the product workflow expanded, maintaining consistent coordinator and participant interactions became more difficult.

I migrated the product frontend to Next.js and TypeScript while retaining the existing Python domain engine and AWS infrastructure.

The migration introduced shared conversational components, typed API contracts and improved authentication handling.

The legacy interface remains available for local development and recorded evidence generation.

### 9. AWS deployment and operational verification

Deploying changes to an existing AWS environment required coordinating Lambda packages, API routes, Cognito configuration, Amplify assets and IAM permissions.

Development encountered credential expiry, permission configuration and CloudFormation update issues.

I used guarded deployment scripts and reviewed infrastructure change sets to reduce unintended resource changes.

Operational verification distinguishes local execution, deployed API acceptance, workflow execution and persisted state.

A successful deployment or workflow execution alone is not treated as proof of complete product correctness.

## Verification evidence

### Historical live authenticated AWS acceptance

The sanitized result in [`docs/evidence/live-acceptance-summary.json`](docs/evidence/live-acceptance-summary.json) records:

* PASSED.
* 58/58 assertions.
* 24 acceptance stages.
* Three distinct Cognito identities.
* AWS region `ap-southeast-2`.

Verified behaviors included:

* HTTP 401 for unauthenticated access.
* HTTP 403 for an unassigned participant.
* HTTP 409 for superseded and insufficiently approved activation.
* Selective approval retention and renewal.
* Successful activation at plan version 2 and event revision 13.
* Zero independently checked hard constraint violations.
* Refusal of an impossible protected recovery.
* Preservation of the accepted plan when recovery could not be authorized.

The fixture was synthetic. Authentication and AWS API execution were live.

Earlier transaction and race verification also exercised duplicate protection, lost response recovery, revision checks and competing activation.

These checks are separate from the 58 acceptance assertions.

### Independent local verification

The recovery algorithm was compared against an independently implemented exhaustive reference solver across 28 seeded small cases.

The latest reported Python regression suite passed 64 tests.

Local verification and historical AWS acceptance provide complementary evidence. Neither substitutes for the other.

### CloudWatch operational evidence

An earlier event scoped CloudWatch Logs Insights query returned 35 records.

The result contained:

* 33 `pursuit.api` records with distinct Lambda request IDs.
* Two workflow records marked `RUNNING`.
* Event creation and participant assignments.
* Disruptions and recovery proposals.
* Participant approvals.
* Activation refusals.
* Successful activation.

Reported refusal reasons included `APPROVAL_REQUIRED`, `SUPERSEDED` and `OTHER`.

These are log record counts, not proof that every client request or state transition is represented.

The original query did not establish workflow expiry completion.

A subsequent read-only Phase 30 inspection found ten successfully completed Step Functions executions. Two were also matched against persisted `EXPIRED` proposal states.

CloudWatch logs are operational evidence, not an immutable or complete audit ledger.

### Evidence and documentation

* [Submission evidence index](docs/submission-evidence.md)
* [Release acceptance matrix](docs/release-acceptance.md)
* [Sanitized live acceptance result](docs/evidence/live-acceptance-summary.json)
* [CloudWatch collection instructions](docs/cloudwatch-acceptance-query.md)
* [Acceptance and Bedrock investigation](docs/acceptance-and-bedrock.md)
* [AWS Builder Center article draft](docs/aws-builder-center-draft.md)

## Repository structure

```text
src/pursuit/    Python domain engine and AWS adapters
frontend/       Next.js application
web/            Local control room and recorded replay assets
aws/            Infrastructure and deployment scripts
tests/          Regression and verification tests
benchmarks/     Synthetic recovery experiments
scripts/        Evidence and acceptance utilities
docs/           Engineering documentation
```

### Important implementation files

| File | Responsibility |
|---|---|
| `src/pursuit/core.py` | Scheduling model, hard constraints and bounded search |
| `src/pursuit/recovery.py` | Recovery proposals, assumption versions, approval retention and activation |
| `src/pursuit/commands.py` | Command processing, idempotency and search budget |
| `src/pursuit/repository.py` | Persistence and conditional transactions |
| `src/pursuit/api.py` | Authentication, membership authorization and invitation handling |
| `src/pursuit/api_lambda_handler.py` | Authenticated AWS Lambda adapter |
| `src/pursuit/lambda_handler.py` | Private workflow command handler |
| `src/pursuit/disruption_language.py` | Deterministic disruption interpretation |
| `src/pursuit/whatsapp.py` | Optional inbound WhatsApp integration |
| `frontend/src/components/pursuit-app.tsx` | Shared conversational product interface |
| `aws/authenticated-api.yaml` | AWS infrastructure configuration |

## Local quickstart

Python 3.11 or newer is required.

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python pursuit_web.py --mode local --port 18765
```

### macOS or Linux

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python pursuit_web.py --mode local --port 18765
```

Open:

* `http://127.0.0.1:18765/` for the local control room.
* `http://127.0.0.1:18765/judge.html` for the guided local demonstration.

Local participant interactions are simulated and do not authenticate against the deployed Cognito pool.

Stop the server with Ctrl+C.

### Run verification

From the repository root on Windows PowerShell:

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

The audits include small exhaustive reference checks and synthetic differential cases.

Historical AWS acceptance results are documented separately from local verification.

## AWS operations

The live Cognito, Amplify, API Gateway, Lambda, DynamoDB and Step Functions resources are deployed in `ap-southeast-2`.

Use AWS CLI from an authenticated operator environment.

Do not expose AWS credentials, authentication tokens, invitation secrets or private event identifiers.

Infrastructure scripts are located in `aws/`.

The full infrastructure deployment script is:

```text
aws/deploy_product.ps1
```

Review CloudFormation change sets, permissions, resource changes and potential costs before deploying.

Package verification without deployment:

```powershell
.\aws\package_command_lambda.ps1
.\aws\package_authenticated_api.ps1
```

Event scoped operational log collection:

```powershell
.\scripts\query_acceptance_logs.ps1 -EventId '<your-synthetic-event-id>'
```

Use only synthetic events you are authorized to inspect.

The live frontend requires operator supplied authentication configuration. A fresh checkout does not automatically acquire access to the deployed Cognito environment.

## Known limitations

* Recovery search is bounded and does not always establish global optimality.
* An exhausted search is not classified as infeasible.
* DynamoDB event aggregates are subject to the 400 KB item limit.
* Proposal persistence and Step Functions workflow startup are separate operations. They do not participate in a single distributed transaction.
* Workflow startup failures require reconciliation.
* Deadline admission uses the Lambda clock. DynamoDB does not evaluate wall clock time as a transaction condition.
* Natural language interpretation supports a limited range of disruption descriptions.
* Cross device event discovery requires an event reference or invitation.
* The conversational interface reconstructs summaries from persisted event state rather than maintaining a complete durable chat transcript.
* The public interactive replay is recorded evidence, not live computation.
* Bedrock inference was unavailable in the AWS account used for development.
* Outbound WhatsApp delivery is not claimed as verified.
* Synthetic benchmark improvements do not establish equivalent improvements in real wedding operations.
* Historical test results do not establish correctness for every possible event or concurrency schedule.
* Exact equivalence between the deployed artifact and the latest repository commit was not independently established during the final read-only inspection.
* Pursuit is a hackathon implementation, not a production-certified universal coordination platform.

## Author

**Shivam Gawali**

Solo participant, Bharat Builds Winter Hacks 2026.

Pursuit was designed, implemented, deployed and evaluated as an individual submission with AI coding assistance.

[GitHub Profile](https://github.com/shiv669) |
[Source Repository](https://github.com/shiv669/Pursuit) |
[Live Application](https://main.d3gakev12sg9xo.amplifyapp.com/) |
[Video Demonstration](https://drive.google.com/file/d/1ObPDdGSKSw7Ci2RgK5Of22VpqbQMf_Oi/view?usp=drivesdk)
