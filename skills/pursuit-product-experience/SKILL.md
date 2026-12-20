# Pursuit product experience

Use this guide when changing the coordinator or participant web interface.

## Visual contract

- Keep the existing static HTML, CSS and JavaScript architecture.
- Use a shared chat shell: stable header, scrollable conversation and composer.
- Colors: page `#F7F6F2`, brand `#123D35`, outgoing `#DCEFE4`, incoming `#FFFFFF`, text `#182B26`, secondary `#68766E`, border `#E2E8E3`.
- Use Inter with system fallbacks, 16px conversation text and 48px minimum primary controls.
- Align user authored messages right and Pursuit messages left. Keep touch controls large on 360px screens.
- Administrative fields, event setup controls and technical history stay outside the ordinary conversation.

## State presentation rules

- Render accepted commitments from `accepted_plan`; a scheduled commitment is not proof its participant agreed.
- Render current authorization from `valid_approvals` only for a `PROPOSED` proposal.
- For `ACTIVE` or `ACTIVATED` proposals, use persisted `approvals` to describe recorded historical decisions. Do not display zero valid approvals as zero people approved.
- A superseded or expired proposal is historical and never actionable.
- A persisted proposal may not contain search status. Explain that the proposal is saved for review or active without inventing search optimality.
- Only expose activation for a current proposal after all required approvals are valid. The backend remains authoritative.
- An unchanged time may still require renewed consent when its assumptions changed.
- External notification delivery is not implied by an in-app event update.
- Use text nodes for event/user content. Never render untrusted strings with `innerHTML`.

## Verification

1. Inspect existing branch and working changes; preserve deployment-script edits.
2. Start the static site with `python -m http.server 18766 --directory web`.
3. Use regular Playwright when the Browser plugin or interactive JS runtime is unavailable. Identify any intercepted auth/API responses as local presentation fixtures; they do not verify live Cognito or AWS.
4. Review screenshots at 360, 390, 768 and 1440 CSS pixels. Check computed fonts/colors, message alignment, clipping, scroll and primary actions, not just horizontal overflow.
5. For state screenshots use `web/judge-evidence.json`, which is recorded synthetic engine evidence. Do not expose invitations or real participant data.
6. Run focused Node tests and Python regressions after behavior changes. Do not deploy without operator approval.
