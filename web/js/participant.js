(() => {
  const config = window.PURSUIT_AUTH_CONFIG;
  const view = window.PursuitPresentation;
  const status = document.querySelector("#status");
  const loginButton = document.querySelector("#login");
  const logoutButton = document.querySelector("#logout");
  const loadButton = document.querySelector("#loadEvent");
  const eventInput = document.querySelector("#eventId");
  const accepted = document.querySelector("#accepted");
  const proposals = document.querySelector("#proposals");
  let accessToken = null;
  let accessExpiresAt = 0;

  const say = (message) => { status.textContent = message; };
  const humanTime = (minutes) => `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
  function clearSession(message) {
    accessToken = null; accessExpiresAt = 0;
    sessionStorage.setItem("pursuit.event", eventInput.value.trim());
    loginButton.hidden = false; logoutButton.hidden = true; loadButton.disabled = true;
    say(`${message} Sign in again to continue. Your event key is retained in this tab.`);
  }
  const base64url = (bytes) => btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const random = (length = 32) => {
    const bytes = crypto.getRandomValues(new Uint8Array(length));
    return base64url(bytes);
  };
  const validConfig = config && /^https:\/\//.test(config.apiBaseUrl)
    && /^https:\/\//.test(config.cognitoDomain)
    && config.userPoolId && !config.userPoolId.includes("REPLACE")
    && config.clientId && !config.clientId.startsWith("REPLACE")
    && config.issuer && !config.issuer.includes("REPLACE")
    && /^https:\/\//.test(config.redirectUris?.participant || "");

  function redirectUri() { return config?.redirectUris?.participant; }

  async function signIn() {
    const verifier = random(48);
    const state = random(24);
    const challenge = base64url(new Uint8Array(await crypto.subtle.digest(
      "SHA-256", new TextEncoder().encode(verifier))));
    sessionStorage.setItem("pursuit.pkce.verifier", verifier);
    sessionStorage.setItem("pursuit.pkce.state", state);
    sessionStorage.setItem("pursuit.event", eventInput.value.trim());
    const url = new URL("/oauth2/authorize", config.cognitoDomain);
    url.search = new URLSearchParams({client_id: config.clientId, response_type: "code",
      redirect_uri: redirectUri(), scope: "openid email pursuit/read pursuit/write",
      state, code_challenge_method: "S256", code_challenge: challenge});
    location.assign(url);
  }

  async function completeSignIn() {
    const params = new URLSearchParams(location.search);
    const code = params.get("code");
    if (!code) return;
    const suppliedState = params.get("state");
    const expectedState = sessionStorage.getItem("pursuit.pkce.state");
    const verifier = sessionStorage.getItem("pursuit.pkce.verifier");
    history.replaceState(null, "", "/participant.html");
    if (!expectedState || suppliedState !== expectedState || !verifier) {
      throw new Error("Sign-in state check failed. Start login again.");
    }
    sessionStorage.removeItem("pursuit.pkce.state");
    sessionStorage.removeItem("pursuit.pkce.verifier");
    const response = await fetch(new URL("/oauth2/token", config.cognitoDomain), {
      method: "POST", headers: {"content-type": "application/x-www-form-urlencoded"},
      body: new URLSearchParams({grant_type: "authorization_code", client_id: config.clientId,
        code, redirect_uri: redirectUri(), code_verifier: verifier})
    });
    if (!response.ok) throw new Error(`Cognito token exchange failed (${response.status}).`);
    const token = await response.json();
    if (!token.access_token) throw new Error("Cognito returned no access token.");
    accessToken = token.access_token;
    accessExpiresAt = Date.now() + Math.max(0, Number(token.expires_in || 0) - 30) * 1000;
    eventInput.value = sessionStorage.getItem("pursuit.event") || eventInput.value;
    sessionStorage.removeItem("pursuit.event");
    loginButton.hidden = true;
    logoutButton.hidden = false;
    loadButton.disabled = false;
    say("Signed in. Event membership is checked by Pursuit for every request.");
  }

  async function api(path, options = {}) {
    if (!accessToken) throw new Error("Sign in before requesting event data.");
    if (view.expired(accessExpiresAt)) { clearSession("Your sign-in session expired."); throw new Error("Your sign-in session expired. Sign in again."); }
    const response = await fetch(new URL(path, config.apiBaseUrl), {
      ...options, headers: {Authorization: `Bearer ${accessToken}`,
        ...(options.body ? {"content-type": "application/json"} : {}),
        ...(options.headers || {})}
    });
    let payload;
    try { payload = await response.json(); } catch { payload = {error: "Invalid API response."}; }
    if (!response.ok) {
      const message = view.failureMessage(response.status, payload, response.headers.get("x-amzn-requestid"));
      if (response.status === 401) clearSession(message);
      throw new Error(message);
    }
    return payload;
  }

  function render(state) {
    accepted.replaceChildren();
    const commitments = state.accepted_plan?.commitments || [];
    if (!commitments.length) accepted.textContent = "No current commitment is assigned to this account.";
    for (const item of commitments) {
      const row = document.createElement("p");
      row.textContent = `${item.commitment_id} · starts at ${humanTime(item.start)} · ${item.state}`;
      accepted.append(row);
    }
    for (const disruption of state.incoming_disruptions || []) {
      const row = document.createElement("p");
      row.className = "cause";
      row.textContent = `Observed change: ${disruption.assumption} (${disruption.disruption_id})`;
      accepted.append(row);
    }
    proposals.replaceChildren();
    const assigned = (state.proposals || []).filter((proposal) =>
      (proposal.requirements || []).length > 0);
    if (!assigned.length) proposals.textContent = "No proposal currently requires a decision from you.";
    for (const proposal of assigned) {
      const box = document.createElement("article");
      box.className = "decision";
      const heading = document.createElement("h3");
      heading.textContent = `${proposal.proposal_id} · ${proposal.state}`;
      const expiry = document.createElement("p");
      expiry.textContent = proposal.expires_at_epoch
        ? `Decision deadline: ${new Date(proposal.expires_at_epoch * 1000).toLocaleString()}`
        : "No deadline recorded";
      box.append(heading, expiry);
      for (const change of proposal.changes || []) {
        const description = document.createElement("p");
        description.className = "cause";
        description.textContent = `${change.commitment_id}: ${humanTime(change.before_start)} → ${humanTime(change.after_start)}`;
        box.append(description);
      }
      const ownRequirement = (proposal.requirements || [])[0];
      if (ownRequirement?.assumptions?.length) {
        const evidence = document.createElement("details");
        const summary = document.createElement("summary"); summary.textContent = "Why this change needs your review";
        const friendly = document.createElement("p"); friendly.className = "cause";
        friendly.textContent = "This decision depends on: " + ownRequirement.assumptions.map(([name]) => view.assumptionLabel(name)).join("; ");
        const technical = document.createElement("p"); technical.textContent = "Technical versions: " + ownRequirement.assumptions.map(([name, version]) => `${name} v${version}`).join(", ");
        evidence.append(summary, friendly, technical); box.append(evidence);
      }
      const valid = (state.valid_approvals?.[proposal.proposal_id] || []).length > 0;
      const previouslyApproved = (state.approvals?.[proposal.proposal_id] || []).length > 0;
      const earlier = [...(state.proposals || [])].reverse().find((item) =>
        item.proposal_id !== proposal.proposal_id && item.state === "SUPERSEDED"
        && (state.approvals?.[item.proposal_id] || []).length > 0);
      if (!valid && earlier) {
        const oldRequirement = (earlier.requirements || []).find((item) => item.participant === ownRequirement?.participant);
        const oldVersions = new Map(oldRequirement?.assumptions || []);
        const changed = (ownRequirement?.assumptions || []).filter(([name, version]) => oldVersions.has(name) && oldVersions.get(name) !== version);
        const cause = document.createElement("p"); cause.className = "cause";
        cause.textContent = changed.length
          ? `Earlier approval invalidated: ${changed.map(([name, version]) => `${view.assumptionLabel(name)} changed from version ${oldVersions.get(name)} to ${version}`).join(", ")}.`
          : `Earlier approval belonged to superseded proposal ${earlier.proposal_id}; this proposal requires a fresh decision because its approved content or dependencies differ.`;
        box.append(cause);
      }
      const decisionStatus = document.createElement("p");
      decisionStatus.className = valid ? "pending-tag" : "cause";
      if (valid) decisionStatus.textContent = "Your approval is currently valid.";
      else if (proposal.state === "SUPERSEDED") decisionStatus.textContent = "This proposal was superseded. Its approval cannot activate it.";
      else if (proposal.state === "EXPIRED") decisionStatus.textContent = "This proposal expired before activation.";
      else if (previouslyApproved) decisionStatus.textContent = "Your earlier approval is no longer valid for this proposal. Review the changed assumptions above.";
      else decisionStatus.textContent = "Your decision is still needed.";
      box.append(decisionStatus);
      if (proposal.state === "PROPOSED" && !valid) {
        const actions = document.createElement("div");
        actions.className = "decision-actions mobile-actions";
        for (const choice of ["APPROVE", "REJECT"]) {
          const button = document.createElement("button");
          button.className = choice === "APPROVE" ? "button primary" : "button secondary";
          button.textContent = choice === "APPROVE" ? "Approve these changes" : "Reject proposal";
          button.addEventListener("click", async () => {
            button.disabled = true;
            try {
              const result = await api(`/events/${encodeURIComponent(eventInput.value.trim())}`
                + `/proposals/${encodeURIComponent(proposal.proposal_id)}/decision`, {
                method: "POST", headers: {"Idempotency-Key": crypto.randomUUID()},
                body: JSON.stringify({decision: choice})
              });
              const refreshed = await loadEvent();
              say(refreshed
                ? `Decision recorded: ${result.status}. The event was refreshed.`
                : `Decision recorded: ${result.status}, but the event could not be refreshed. Load it again to confirm current status.`);
            } catch (error) { say(error.message); button.disabled = false; }
          });
          actions.append(button);
        }
        box.append(actions);
      }
      proposals.append(box);
    }
  }

  async function loadEvent() {
    const eventId = eventInput.value.trim();
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(eventId)) { say("Enter the event key from your coordinator."); return; }
    loadButton.disabled = true;
    try {
      const state = await api(`/events/${encodeURIComponent(eventId)}`);
      render(state);
      say(`Event loaded at revision ${state.revision}. Only your assigned commitments are shown.`);
      return true;
    } catch (error) { say(error.message); return false; }
    finally { loadButton.disabled = !accessToken; }
  }

  function signOut() {
    accessToken = null; accessExpiresAt = 0;
    loginButton.hidden = false;
    logoutButton.hidden = true;
    loadButton.disabled = true;
    accepted.textContent = "Sign in to view your accepted commitment.";
    proposals.textContent = "No event loaded.";
    const url = new URL("/logout", config.cognitoDomain);
    url.search = new URLSearchParams({client_id: config.clientId, logout_uri: config.logoutUris?.participant || redirectUri()});
    location.assign(url);
  }

  loginButton.addEventListener("click", () => signIn().catch((error) => say(error.message)));
  logoutButton.addEventListener("click", signOut);
  loadButton.addEventListener("click", loadEvent);
  eventInput.value = new URLSearchParams(location.search).get("event") || "";
  if (!validConfig) {
    loginButton.disabled = true;
    say("Authenticated mode is not configured. Add the private local auth-config.js from its example.");
    return;
  }
  completeSignIn().catch((error) => say(error.message));
})();
