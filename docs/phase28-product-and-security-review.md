# Phase 28 product and security review

## Current implementation boundary

The repository at checkpoint `55f5766` is a Python package and a static HTML, CSS and JavaScript frontend. It has no `package.json`, React build, TypeScript compiler, Tailwind setup, `components.json`, or Next.js app. Its deployed routes are already packaged for Amplify as static assets. A server-rendered Next.js conversion would change the build and hosting contract, so this change keeps the existing static deployment path.

The supplied `ThinkingPromptInput` example is a presentation component, not a Pursuit integration. Its companion demo generates a canned itinerary and progress steps locally, and the pasted source has literal newlines inside JavaScript string and regular-expression literals. Putting that demo into an authenticated page would present fake interpretation as product behavior. The current pages instead keep their real, deterministic preview-confirm-submit flow and their existing authenticated API.

## Conversation agreement

Coordinator: sign in through the existing Cognito hosted login, open an event using its shared event code, read the accepted plan and persisted changes in the conversation, enter one report in ordinary language, inspect the interpreted draft, then confirm it. Recovery generation and activation continue through the existing protected commands. A stale reviewed draft must be reviewed again.

Participant: sign in with the assigned Cognito account, open the event code, see only commitments returned for that participant, inspect the proposed change and its supporting conditions, then approve or decline through the existing decision route. A report is only submitted after its interpretation is shown for confirmation.

Acceptance conditions: no write occurs during preview; participant identity comes from Cognito claims; server membership and group checks remain authoritative; polling cannot replace the typed message; a stale revision is refused; approvals and activation remain server-validated.

## Verified onboarding limitation

Read-only AWS CLI inspection of the deployed Cognito user pool returned `AllowAdminCreateUserOnly: true`, with password-only first authentication. The current API has event creation and coordinator member assignment routes, but no invitation, event-join, or account self-registration route. The interface therefore cannot safely promise that an ordinary visitor can sign up, create coordinator privileges, or join an event without an administrator provisioning the Cognito account and the coordinator authorizing membership. The UI must not infer a role from a button or an email address.

The deployed authorizer uses Cognito JWT issuer and audience, route scopes, and Lambda checks for access-token type, configured issuer/client, expiration, Cognito groups, event membership, and participant-specific views (`aws/authenticated-api.yaml`, `src/pursuit/api.py`). These checks were not altered in Phase 28.

## React and shadcn setup note

For a separately approved React conversion, the current shadcn CLI documentation uses a configured `ui` alias. A conventional setup would place shared primitives in `src/components/ui/` and global styles in `src/app/globals.css`; `components.json` maps `ui` to `@/components/ui`. That directory is not required by React itself, but it gives the CLI and imports a predictable home for reusable primitives.

PowerShell setup commands for a separate static-export-capable Next.js project:

```powershell
npx create-next-app@latest pursuit-next --typescript --tailwind --eslint --app --src-dir --import-alias "@/*"
Set-Location pursuit-next
npx shadcn@latest init
npm install lucide-react
```

Then place a corrected component at `src/components/ui/thinking-prompt-input.tsx`, confirm that `components.json` maps `ui` to `@/components/ui`, and use `src/app/globals.css` for the Tailwind entry and theme. A real Pursuit conversion must replace the sample demo callbacks with the existing preview and authenticated API contracts. The static export option is compatible with static hosting only when no Next.js server features are used. No new React application or dependencies were added here.

## Security research inspected

- [OWASP Secure Coding with AI](https://cheatsheetseries.owasp.org/cheatsheets/Secure_Coding_with_AI_Cheat_Sheet.html): review generated code and tests; manually verify security-sensitive auth, authorization, validation, and cryptographic behavior. Applied by checking existing API enforcement and retaining real response handling rather than substituting a sample answer.
- [OWASP Top 10](https://owasp.org/www-project-top-ten/): current project page points to the 2025 release. Used as a risk taxonomy, not as a claim of certification.
- [OWASP API Security Top 10](https://owasp.org/www-project-api-security/): object-level authorization and function-level authorization are directly relevant because event keys and proposal IDs are request inputs.
- [OWASP GenAI Security Project](https://genai.owasp.org/): reviewed for the boundary between untrusted language and consequential tools. Pursuit's deterministic interpreter remains a draft generator; it cannot authorize or activate.
- [MITRE CWE](https://cwe.mitre.org/): used as a weakness catalog for authorization, input validation, and state handling; no complete CWE audit is claimed.
- [Next.js data security guide](https://nextjs.org/docs/app/guides/data-security): recommends clear data access boundaries, server-side authorization, and minimal DTOs. This repository does not run Next.js, so its recommendations were used only as a design lens.
- [Amazon Cognito documentation](https://docs.aws.amazon.com/cognito/): used with a live read-only `describe-user-pool` call to verify that this deployed pool is administrator-provisioned.
- [Sandoval et al., USENIX Security 2023](https://www.usenix.org/conference/usenixsecurity23/presentation/sandoval): the reported N=58 study tested student-written singly linked lists in C and found no conclusive evidence that AI assistance increased CWE incidence in that setting. Its narrow task and language do not establish the security of generated web applications.
- [Wikipedia: computer security](https://en.wikipedia.org/wiki/Computer_security): orientation for terminology only; authoritative sources above support the implementation decisions.

## Known gaps

Phase 29 implementation adds Cognito managed-login signup configuration, event-scoped single-use invitation routes, and a deterministic conversational event builder. These changes are still local and require a reviewed CloudFormation/API/frontend deployment. The deployed Cognito pool remains administrator-provisioned until that deployment succeeds.

Invitations are bearer links: anyone who obtains a live link can redeem it once for its assigned participant label. The token is 256-bit random material, only its SHA-256 digest is persisted, the token is carried in the URL fragment, and redemption is scoped to an event and expiry. Links are not bound to a named email address; the coordinator must share each link with its intended participant. A fresh invite revokes any previous unredeemed link for that participant.

Event IDs are generated by the API and remembered in the coordinator's local browser storage. There is no server-side event directory for coordinators across devices. The guided builder supports sequential commitments, one dependency on an earlier commitment, one shared resource per commitment, explicit availability windows, and fixed commitments. It does not expose every advanced engine field. The deterministic disruption interpreter remains bounded rather than unrestricted conversation or generative AI. External notifications are not guaranteed; web review remains the decision path.

Phase 29 local evidence: 62 Python tests passed; the event-setup parser, frontend presentation, 28-case independent oracle, packaging, and static Playwright acceptance were run. The browser run covered 1440, 1024, 768, 430, 390, and 360 pixel widths, but did not sign in to Cognito or exercise a deployed API. No AWS resources were updated during this phase. Screenshots are in `%TEMP%\pursuit-phase29-browser-final`.
