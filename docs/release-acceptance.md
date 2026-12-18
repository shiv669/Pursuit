# Release acceptance matrix

Evidence labels refer to separate checks: **Live acceptance** is the inspected synthetic-event Cognito/API report summarized in `docs/evidence/live-acceptance-summary.json`; **prior live transaction checks** are the earlier AWS concurrency/idempotency verification; **local oracle** means local production-engine and independent reference tests. A pass applies to the exercised cases only.

| Requirement | Implementation location | Evidence | Status | Limitation |
|---|---|---|---|---|
| Scheduling constraints | `src/pursuit/core.py`, `recovery.py` | Live final independent check: zero hard violations; local exhaustive/differential checks | PASS | Synthetic event sizes and bounded searches |
| Protected commitments | `core.py`, `recovery.py`, `commands.py` | Live impossible recovery returned INFEASIBLE and kept accepted plan unchanged | PASS | Does not establish every irreversible-state combination |
| Resource windows | `core.py`, `recovery.py` | Live final independent constraint check and local oracle | PASS | Tested resources are synthetic |
| Dependency propagation | `recovery.py`, `commands.py` | Live arrival disruption changed arrival/photos through dependencies | PASS | One authenticated dependency graph exercised |
| Consent validation | `recovery.py`, `api.py` | Two separate participants approved assigned changes; activation refused missing approval | PASS | No production identity lifecycle assessment |
| Supporting assumption changes | `recovery.py` | Live `window:photos` change invalidated photographer approval | PASS | One changed assumption path exercised live |
| Unrelated approval retention | `recovery.py` | Shuttle approval retained after photography window changed | PASS | One selective-retention case live |
| Superseded activation rejection | `commands.py`, `api.py` | Live HTTP 409 with superseded/inactive reason | PASS | One proposal sequence |
| Premature activation rejection | `commands.py`, `api.py` | Live HTTP 409 when renewed approval was missing; plan stayed v1 | PASS | One proposal sequence |
| Search exhaustion versus infeasibility | `core.py`, `recovery.py` | Local search outcome and differential tests distinguish outcomes; live protected case was infeasible | PASS | SEARCH_EXHAUSTED was not separately exercised in this live run |
| Duplicate commands | `commands.py`, `repository.py` | Prior live transaction verification covered duplicate protection and lost-response recovery | PASS | Separate from current 58 assertions |
| Concurrent activation | `repository.py`, `commands.py` | Prior live transaction/race verification covered competing activation protection | PASS | Not a broad load/concurrency test |
| Proposal expiry | `commands.py`, `aws/proposal-expiry.asl.json` | Persisted expiry and command checks implemented; workflow executions were started previously | PARTIAL | Final live expiry outcome not established |
| Authenticated access boundaries | `api.py`, `aws/authenticated-api.yaml` | Live unauthenticated HTTP 401; unassigned participant HTTP 403; participant views scoped | PASS | Coordinator/participants were test identities |
| Persistent recovery | `repository.py`, `api_lambda_handler.py` | Live final read reported plan v2, revision 13 after activation | PASS | Single event run; aggregate size remains bounded by DynamoDB item limit |
| Public demo isolation | `judge_demo.py`, `web/recorded-demo.html`, `web/judge-evidence.json` | Amplify recorded replay is static synthetic evidence; no production event API writes | PASS | Replay is not live computation |
| CloudWatch correlation | `api_lambda_handler.py`, `scripts/query_acceptance_logs.ps1` | Actual event-scoped query completed: 35 records, 33 API records with distinct request IDs, and 2 workflow records; observed create, assignment, disruption, proposal, approval, refusal, and activation outcomes | PARTIAL | Returned fields omit event, proposal, and command IDs; workflow records remain RUNNING, so expiry completion and full end-to-end correlation are unverified |
| Bedrock inference | `disruption_language.py`, `scripts/bedrock_disruption_benchmark.py` | Account returned NOT_AUTHORIZED / operation not allowed | NOT_RUN | Optional interpreter is not needed for recovery; no live inference claims |

The inspected live report has 24 stages and 58/58 assertions. Its scenario input was synthetic; authentication and AWS requests were real. This is not proof of arbitrary-event correctness or all possible races. Independent local oracle and randomized tests provide separate computational evidence.

The three-policy comparison is synthetic: in the reported 20-participant case, whole-plan approval required 20 additional requests, content-only approval retained one stale approval with zero additional requests, and dependency-scoped approval required one additional request with zero stale approvals. The local sweep also covers no-affected-participant and all-affected-participant cases; those respectively provide no approval-count advantage and require all affected participants to reconsider.
