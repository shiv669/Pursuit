# Pursuit acceptance evidence

The API Lambda implementation emits one structured JSON record per invocation
to `/aws/lambda/pursuit-dev-api`. Deployment of the current telemetry version
has not been independently established. The local implementation records the Lambda invocation ID (`context.aws_request_id`),
synthetic event key, proposal key when present, revision, status, refusal
category, approval summary counts, and Lambda duration. They exclude JWTs,
Cognito subjects, email addresses, command bodies, and natural-language notes.
Step Functions start outcomes are recorded separately with the same request ID.

Run the PowerShell collector after the API Lambda logging code is deployed.
Pass the synthetic event key from the sanitized acceptance report:

```powershell
.\scripts\query_acceptance_logs.ps1 -EventId "pursuit-live-<12-hex-run-id>"
```

The script validates the exact synthetic event-ID form and passes `start-query`
parameters using a temporary UTF-8 JSON file with `--cli-input-json`. This
avoids Windows PowerShell 5.1 native argument handling of embedded quotes in
the Logs Insights query. It polls `get-query-results` with bounded retries and
writes results under the Windows temporary directory. Regression coverage
exercises JSON serialization, hyphenated IDs, invalid IDs, terminal query
failure, and poll exhaustion.

The previous invocation passed the full expression as a native
`--query-string` argument. A local Windows PowerShell 5.1 argv probe reproduced
the failure mechanism: embedded quotes around `pursuit-live-55c5d78924fd` were
removed before the child process received the argument, leaving the suffix as
an unexpected query token. The Logs Insights expression itself is valid. JSON
file input avoids that native argument quoting layer.

The latest live acceptance report returned null client-visible API request IDs
for all operations. Its authenticated HTTP outcomes still passed. The local
Lambda log field is a Lambda invocation ID, not the API Gateway request ID. A
live `logs start-query` attempt after the argument fix exited 255 without a
query ID; the sanitized script did not identify the underlying AWS CLI cause.
No CloudWatch correlation result is established. If current telemetry code is
absent from the deployed Lambda, historical records will not contain those
fields. A missing correlation record is not evidence that the application
operation failed.

Equivalent CloudWatch Logs Insights query:

```text
fields @timestamp, request_id, component, http_status, outcome, reason_code,
       revision, required_approval_count, valid_approval_count,
       reconsideration_count, changed_commitment_count, command_key_hash,
       workflow_status, duration_ms
| filter event_id = "<unique-synthetic-event-key>"
| sort @timestamp asc
```

This is operational evidence, not an immutable audit ledger. API Gateway
authorizer rejections occur before Lambda and are not represented by these
records.
