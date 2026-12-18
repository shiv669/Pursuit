# Live acceptance and optional Bedrock evaluation

## Authenticated product acceptance

Run from the repository root in Windows PowerShell after the frontend and
authenticated API configuration are present in `web/auth-config.js`:

```powershell
python -m pip install -e ".[acceptance]"
python -m playwright install chromium
python scripts/live_acceptance.py
```

The runner opens three independent browser contexts and uses the current
Cognito authorization-code/PKCE product flow. Enter each username when asked;
passwords use a hidden terminal prompt. A temporary-password challenge prompts
for a replacement only at sign-in. It then creates unique synthetic events,
assigns the actual Cognito subjects, and uses the authenticated coordinator and
participant pages and API. The JSON and text reports go to the user's temporary
directory. No credential, access token, cookie, subject, or email is written.
The reports identify individual API routes and status codes without including
the authorization header.

The acceptance fixture's first search is **FEASIBLE**, not proven optimal, with
the configured 40,000-state bound. The latest sanitized live report was
inspected in the private acceptance report and summarized in
`docs/evidence/live-acceptance-summary.json`: 24 stages and 58/58
assertions passed across three distinct Cognito identities. The fixture was
synthetic; browser authentication and API operations were live in
`ap-southeast-2`. See `release-acceptance.md` for the scope and limits.

The runner maps the coordinator identity to the coordinator callback and each
participant identity to the participant callback. Photographer and shuttle
remain separate contexts and Cognito subjects. For Cognito challenges that
need manual interaction, run `python scripts/live_acceptance.py --headed
--interactive-auth`; the runner resumes after each callback token is verified.

## Opt-in Bedrock evaluation

The interpreter returns a provisional, revision-bound draft only. It does not
call Pursuit commands. A coordinator must confirm it through the ordinary
authenticated disruption flow. Integrating a stale-revision guard into that
flow is a prerequisite to exposing a natural-language field in the product.

Run the frozen 19-message synthetic set against Nova Micro and Nova Lite:

```powershell
python -m pip install -e ".[bedrock]"
python scripts/bedrock_disruption_benchmark.py
python scripts/bedrock_disruption_benchmark.py --confirm-cost
```

Bedrock returned `NOT_AUTHORIZED` / operation not allowed for this account, so
there are no live model results. The first invocation reports the budget
without sending requests. The second
authorizes 38 live Converse calls, each capped at 180 output tokens. Event
context is synthetic and contains no participant identities. APAC inference
profiles can route requests outside `ap-southeast-2`; do not use this with
private event messages until routing, account policy, data handling, and cost
are approved. Results are written under the user's temporary directory.
