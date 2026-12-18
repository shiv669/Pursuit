# Pursuit acceptance evidence

The API Lambda implementation emits structured JSON records to
`/aws/lambda/pursuit-dev-api`. The local implementation records Lambda request
ID, synthetic event key, proposal key when present, revision, status, refusal
category, approval summary counts, and duration. It excludes JWTs, Cognito
subjects, email addresses, command bodies, and natural-language notes.

The sanitized live result at
`%TEMP%\pursuit-cloudwatch-pursuit-live-55c5d78924fd.json` completed with 35
records: 33 `pursuit.api` records and 2 `pursuit.workflow` records. API outcomes
included `CREATED` (1), `MEMBER_ASSIGNED` (2), `RECORDED` (2), `PROPOSED` (2),
`APPROVED` (3), `REJECTED` (3), and `ACTIVATED` (1). The API records had 33
distinct request IDs. HTTP status counts were 200 (28), 201 (1), 403 (1), and
409 (3). Both workflow records were `RUNNING`, which does not establish expiry
completion. These are log-record counts; they do not prove a complete set of
requests or transitions.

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

The previous invocation passed the expression through a native
`--query-string` argument. A local PowerShell argv probe showed embedded quotes
were removed. Passing the start-query request as a UTF-8 JSON file fixed that
serialization issue, and the corrected live query completed.

The query filters on a unique synthetic event key, but the selected result
fields omit `event_id`, proposal IDs, and command IDs. It demonstrates
event-scoped retrieval and distinct request IDs for API records, not complete
command-to-workflow correlation. Lambda request IDs are not client-visible API
request IDs. API Gateway 401 rejections occur before Lambda and are not
represented. This is operational evidence, not an immutable audit ledger.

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
