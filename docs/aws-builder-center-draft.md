# The Plan Changed. Did the Permission? Building Pursuit on AWS

When someone says yes, what exactly did they agree to?

I built Pursuit around that question. At a winter wedding, a shuttle delay can affect photography and ceremony timing while catering has already started and teardown has a fixed boundary. A coordinator needs a workable replacement, but moving activities on a calendar does not tell us whose consent is still valid.

Pursuit is a commitment recovery engine, not a general wedding planning platform. Its test scenario is a synthetic winter wedding; the AWS application and authenticated acceptance are real.

## A schedule change is an authorization change

In an alternate local test, the first recovery proposal puts photography at 4:05 PM because its window starts at 3:20 PM. The vendor's window then shifts to start at 4:00 PM, while the proposed appointment remains 4:05 PM. The appointment text is equal. The basis for consent is not. A content-only approval policy cannot detect that distinction.

At the other extreme, invalidating every approval after any disruption makes unaffected participants renegotiate. Pursuit records assumptions with versions and dependency relationships. It retains an approval only when both the participant’s assigned change and the assumptions relevant to it remain consistent. Uncertain dependency relationships should be treated conservatively.

The local synthetic comparison makes the tradeoff visible. In one 20-participant case, whole-plan approval requested 20 additional decisions and retained zero stale approvals; commitment-content-only requested none but retained one stale approval; dependency-scoped approval requested one additional decision and retained zero stale approvals. This is a calculated benchmark, not a measured real-world time reduction. In the zero-impact case, no extra approval is needed by the scoped approach; when all participants are affected, it asks all of them again.

## Recovery remains deterministic

The search builds schedules under activity windows, dependencies, shared resources, observed disruptions and protected states. It reports `OPTIMAL`, `FEASIBLE`, `INFEASIBLE`, or `SEARCH_EXHAUSTED` according to what the bounded search established. A feasible plan is not necessarily proven optimal. An exhausted search is not proof of infeasibility.

A proposal records its difference from the accepted commitments and binds participant decisions to that proposal content and relevant assumption versions. Activation rechecks expiry, proposal state, required approvals and hard constraints. Accepted state changes only through the revision-conditional persistence transition. A refusal leaves the accepted version in place.

## What AWS does

Amazon Cognito authenticates coordinator and participant identities. API Gateway validates JWTs and routes protected operations. Lambda runs the shared command processor and recovery logic. DynamoDB persists the event aggregate, revisions, proposals and receipts with conditional writes/transactions. Step Functions Standard waits for proposal deadlines and calls the private expiry command; it does not share an atomic transaction with DynamoDB. Amplify hosts the static public and authenticated pages. CloudWatch Logs supplies operational records, but the current query projection is not a complete audit ledger. S3 holds private deployment artifacts; IAM scopes service permissions.

## Verification observed

The live authenticated test used a synthetic event and three distinct Cognito test identities. It passed 58 assertions across 24 stages in `ap-southeast-2`: unassigned access was refused; shuttle approval survived the photography-window change; photographer approval was invalidated and renewed; stale and premature activation were rejected; final activation reached plan version 2 / event revision 13; unaffected commitments changed zero; the independent hard-constraint check found zero violations; an impossible protected recovery was refused without replacing the accepted plan. A sanitized derived summary is in `docs/evidence/live-acceptance-summary.json`.

Separately, a seeded local differential suite matched the independent exhaustive oracle on 28 small cases. These runs support tested paths, not every possible event or concurrency schedule.

## Decisions and limits

I kept the consequential decision engine deterministic. Bedrock inference was unavailable to this account, and natural-language extraction is not required for the core mechanism. The current source applies a 40,000-state search ceiling; this corrective change has not been deployed to Lambda. DynamoDB’s aggregate is subject to the 400 KB item ceiling. Deadline admission uses the trusted Lambda clock, but DynamoDB cannot make a wall-clock comparison at transaction commit. Proposal persistence and workflow start are separate; workflow start has been observed, while final expiry completion is not established. The public replay is stored output from an actual local engine run, not fresh AWS computation. Synthetic scenarios do not establish adoption, commercial viability or real-event impact.

I made the tradeoff to keep authorization explicit and inspectable, even though that means some proposals require a person to return and approve again. The important result is not that every disruption can be solved. It is that the system can explain when a plan is feasible, when consent still applies, and when it must refuse to proceed.
