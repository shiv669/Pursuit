# WhatsApp disruption reports

The optional Twilio WhatsApp Sandbox integration accepts narrowly defined reports and stores them as drafts in the existing Pursuit event aggregate. It does not create a new database. Twilio signature verification uses the official `twilio` Python SDK. The webhook route is public because Twilio cannot present Cognito credentials; the request signature is checked before sender lookup. Event membership, the registered number, and participant label are checked again against current event state.

## Supported messages

Simple reports can use ordinary wording when the sender maps to exactly one commitment. For example, “I will arrive 35 minutes late” is calculated from that commitment's currently accepted time, and “the photographer cannot arrive before 4 PM” updates its earliest availability. If more than one commitment could match, the webhook asks the sender to clarify and does not record a draft. Structured commands remain available for exact cases; times use a 24-hour clock.

```text
DELAY photos TO 16:00
WINDOW photos FROM 15:30 TO 16:30
RESOURCE photographer FROM 14:00 TO 16:30
```

Unknown labels, ambiguous wording, invalid times, and reports outside the sender's assigned commitments are refused or returned for clarification. The coordinator sees the original message and its interpreted change in the coordinator page. **Confirm disruption** records it through the existing command processor; then the coordinator generates a recovery as usual. Dismissing a draft does not change the event. Membership and the unique phone-to-member lookup are written in one DynamoDB transaction; an assignment cannot persist if the number is already registered elsewhere.

Participant assignment accepts an optional E.164 `whatsapp_number` field. The event membership stores the number for coordinator display; its lookup record uses an HMAC digest as the DynamoDB partition key. The HMAC key is stored with the Twilio secret in SSM and remains stable if the Twilio auth token rotates. This prototype permits one active event registration per WhatsApp number. The authenticated participant still signs in through Cognito to review and approve changes.

## Configure and deploy

Use the existing AWS CLI identity and private artifact bucket. The first script prompts for the account SID, auth token (hidden input), and WhatsApp sender, then writes them as one SSM `SecureString`; it removes its temporary file afterward. Do not paste credentials into chat or commit them.

```powershell
.\aws\configure_twilio.ps1 -Region ap-southeast-2
.\aws\deploy_whatsapp.ps1 -PrivateArtifactBucket YOUR_EXISTING_PRIVATE_ARTIFACT_BUCKET -Region ap-southeast-2 -ConfirmStackUpdate
```

The guarded deployment updates the existing `pursuit-dev-authenticated-api` stack, its API Lambda package, and API routes/role. It creates no new database or AWS service. Review `aws/authenticated-api.yaml` and the script before approving the stack update. DynamoDB item access remains scoped to `pursuit-dev-state`; the template adds `ssm:GetParameter` scoped to the configured Twilio parameter. The SecureString uses the SSM AWS-managed key unless account policy specifies otherwise.

Retrieve the webhook URL after the stack reaches `UPDATE_COMPLETE`:

```powershell
aws cloudformation describe-stacks --stack-name pursuit-dev-authenticated-api --region ap-southeast-2 --no-cli-pager --query "Stacks[0].Outputs[?OutputKey=='TwilioWebhookUrl'].OutputValue | [0]" --output text
```

Set the Twilio Sandbox inbound message webhook to that exact HTTPS URL with method `POST`. Do not add a trailing slash or change the host; the signature binds to the full URL. Keep the same Sandbox sender configured in SSM. Do not send a test message unless willing to consume a trial message.

## Delivery and consent behavior

When a proposal is created, the API Lambda selects affected participants who still lack a valid approval. It records a notification claim in the existing DynamoDB table before calling Twilio to suppress duplicate sends. The WhatsApp message includes the proposed time changes and a link to `/participant.html?event=...`; Cognito and event membership checks still apply. A retained approval is not notified for another decision. The claim prevents duplicate sends after ambiguous provider outcomes; that safety choice can leave a notice requiring operator review rather than automatic retry.

Notification delivery is an external side effect, not part of the DynamoDB activation transaction. A crash after recording the claim but before Twilio accepts the message can suppress an automatic retry. Message send failures are logged by type without phone numbers, credentials, or message text. Pursuit's API approval state remains authoritative.

Local tests use a stubbed signature validator and do not establish live Twilio delivery. No live message is sent by the test suite.
