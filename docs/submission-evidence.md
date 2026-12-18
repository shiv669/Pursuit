# Submission evidence index

Evidence is scoped to the listed runs. Local, live, synthetic, and recorded results are different evidence classes. The portable sanitized summary of the live acceptance run is [live-acceptance-summary.json](evidence/live-acceptance-summary.json); it is derived from the private report, not the original report. Its source report SHA-256 is included for traceability, not as a signature.

| Claim | Source / command | Evidence class and result | Boundary |
|---|---|---|---|
| Approval binds to changes and dependencies | `src/pursuit/recovery.py`; `tests/test_judge_demo.py`; `tests/test_phase23_search_bound.py` | This phase: 32 Python tests passed; alternate local run kept the proposed photography appointment at minute 965 while `window:photos` advanced v1 to v2, retained shuttle approval, required photographer reconsideration, rejected stale and insufficiently approved activation, then activated after renewal. Live acceptance separately showed selective retention and invalidation. | Tested paths do not prove every possible dependency graph |
| Recovery respects scheduling constraints and protected commitments | `src/pursuit/core.py`, `src/pursuit/recovery.py`; `python pursuit_audit.py`, `python pursuit_recovery_tests.py` | Local independent reference checks passed; live impossible case refused and preserved accepted plan | Synthetic event scale; bounded search can return unknown optimality |
| Independent solver comparison | `python pursuit_randomized_tests.py` | Local seeded differential: 28/28 cases matched the exhaustive reference | Small generated cases only |
| Activation is revision guarded and idempotent | `src/pursuit/repository.py`, `src/pursuit/commands.py`; `python pursuit_durable_tests.py` | Local transaction tests; separate prior live AWS checks covered duplicate delivery, lost response, revision guard, and competing activation | Not a general distributed-load proof |
| Participant access is isolated | `src/pursuit/api.py`, `src/pursuit/api_lambda_handler.py`; `python pursuit_auth_tests.py`; live acceptance report | Live AWS: unauthenticated 401, unassigned participant 403, three distinct Cognito identities; 58/58 assertions across 24 stages | Synthetic event and test users |
| Live recovery retains only unaffected valid consent | Sanitized derived summary `docs/evidence/live-acceptance-summary.json` | Live AWS: one approval retained, one reconsidered; stale and premature activation refused; replacement activated at plan v2 / revision 13; zero unaffected changes and zero observed hard violations | One tested event and disruption sequence; raw report and event key remain private |
| CloudWatch gives operational event-scoped evidence | `scripts/query_acceptance_logs.ps1`; `docs/cloudwatch-acceptance-query.md` | Live query completed: 35 records, 33 API records with distinct request IDs, 2 workflow records (`RUNNING`) | Partial correlation; no event/proposal/command IDs in projection; no final expiry evidence |
| Policy comparison counts are computed | `benchmarks/pursuit_recovery_demo.py`; `tests/pursuit_approval_sweep.py` | Synthetic 20-participant comparison: whole-plan +20 requests / 0 stale approvals; content-only +0 / 1 stale; dependency-scoped +1 / 0 stale | No real-event performance claim; no advantage when zero participants are affected; all affected participants must reconsider |
| Public judge entry is independent of local mutation routes | `web/index.html`, `web/js/home.js`, `aws/package_frontend.py`; `python aws/package_frontend.py --web-root web --output "$env:TEMP\pursuit-static-web.zip"` | Amplify job 7 succeeded, as reported for the deployed site. Browser acceptance exercised 1440, 1024, 768, and 390 pixel viewports and found a missing unit label in two benchmark rows; renderer fix is included at `89b8afe`. Package validation passes locally. | A post-fix browser rerun was blocked here because Windows denied Playwright's Node executable (`WinError 5`); final visual state is not independently reverified here. |
| Public guided replay uses engine-generated evidence | `scripts/build_judge_evidence.py`, `src/pursuit/judge_demo.py`, `web/judge-evidence.json` | Recorded synthetic execution; deployed at [recorded demo](https://main.d3gakev12sg9xo.amplifyapp.com/recorded-demo.html) | Static recording, not live computation or authenticated session |
| Proposal search effort is bounded at the API and command boundaries | `src/pursuit/api.py`, `src/pursuit/commands.py`; `tests/test_phase23_search_bound.py` | This phase: 20,000-state request passed to solver; strings, floats, booleans, negative and over-40,000 values refused before search | Lambda deployment is required before this new cap applies in AWS |
| Consent metadata cannot bypass participant authorization | `src/pursuit/core.py`, `commands.py`, `recovery.py`; `tests/test_phase23_search_bound.py` | Local counterexample: movable activity with `consent_to_move=False` can be proposed, but activation is refused pending explicit approval; accepted plan stays v1 | Field semantics are ambiguous: field is not a permission grant and is not used by the solver; `change_prohibited` is the hard lock |
| Infeasible search does not trigger missing-proposal workflow lookup | `src/pursuit/lambda_handler.py`; `tests/test_phase23_search_bound.py` | Local Lambda adapter test returned `INFEASIBLE`; no proposal lookup exception and no workflow start | Mocked AWS SDK boundary; not a live workflow invocation |

## Reproduce locally

From the repository root in PowerShell:

```powershell
$env:PYTHONPATH = 'src;.'
python -m unittest discover -s tests -p 'test_*.py' -v
python pursuit_audit.py
python pursuit_randomized_tests.py
python scripts/build_judge_evidence.py --output "$env:TEMP\pursuit-fresh-evidence.json"
python pursuit_web.py --mode local --port 18765
```

The clean committed archive at `e754a607f8c61a26af7a25888242bc6c3450e506` regenerated the 13-step evidence file. The local server from that tree returned HTTP 200 for `/` and `/judge.html`. The prior 26-test result is superseded by the current 32-test run. A package-index restriction previously prevented fetching isolated build requirements in the evaluation environment; the environment's available setuptools allowed editable installation with `--no-build-isolation`. The live AWS result is separate. Its private raw report remains outside the repository; the committed summary is derived and sanitized.

## Limits

- The test event and policy benchmark are synthetic.
- `FEASIBLE` does not imply optimal; bounded search can exhaust its budget.
- DynamoDB aggregate storage is bounded by the 400 KB item limit.
- Deadline admission uses a trusted Lambda clock; DynamoDB cannot atomically compare wall-clock time at transaction commit.
- Proposal persistence and Step Functions start are separate operations; workflow completion/reconciliation is not established by the two `RUNNING` log records.
- The authenticated pages require Cognito accounts. Bedrock inference was unavailable to this account and is not required by recovery.
- This evidence does not establish universal scalability, production readiness, or real-wedding impact.

## Ownership

Pursuit is an individual Bharat Builds Winter Hacks submission. AI coding assistance was used during implementation and review. The contributor operated the AWS environment and performed the recorded integration work; evidence is labeled by execution type rather than presented as independent authorship proof. No user testimonial or external endorsement is claimed.
