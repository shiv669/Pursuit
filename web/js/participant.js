(() => {
  const config = window.PURSUIT_AUTH_CONFIG;
  const view = window.PursuitPresentation;
  const status = document.querySelector("#status");
  const loginButton = document.querySelector("#login");
  const logoutButton = document.querySelector("#logout");
  const loadButton = document.querySelector("#loadEvent");
  const eventInput = document.querySelector("#eventId");
  const inviteFromLink = new URLSearchParams(location.hash.slice(1)).get("invite");
  if (inviteFromLink) sessionStorage.setItem("pursuit.invite.token", inviteFromLink);
  const accepted = document.querySelector("#accepted");
  const proposals = document.querySelector("#proposals");
  let accessToken = null;
  let accessExpiresAt = 0;
  let refreshTimer = null;
  let refreshRunning = false;
  let loadedEvent = "";
  let loadedRevision = null;
  let pendingTextDraft = null;
  const textInput = document.querySelector("#participantText");
  const draftPanel = document.querySelector("#participantDraft");
  const reviewButton = document.querySelector("#participantReview");

  const say = (message) => { status.textContent = message; };
  const humanTime = (minutes) => { const hour=Math.floor(minutes/60); return `${hour%12||12}:${String(minutes%60).padStart(2,"0")} ${hour<12?"AM":"PM"}`; };
  function stopRefresh() { if (refreshTimer) clearInterval(refreshTimer); refreshTimer = null; }
  function startRefresh() {
    stopRefresh();
    if (!accessToken || !loadedEvent || document.hidden) return;
    refreshTimer = setInterval(() => { if (!refreshRunning) loadEvent(true); }, 15000);
  }
  function clearSession(message) {
    document.body.classList.remove("is-signed-in");
    accessToken = null; accessExpiresAt = 0;
    stopRefresh(); loadedEvent = "";
    document.querySelector(".participant-chat").hidden=true;
    textInput.disabled=true; reviewButton.disabled=true;
    document.querySelector("#participantMessage").hidden = true;
    accepted.textContent="Sign in again to view your assigned event commitments.";
    proposals.textContent="Your event information is hidden until you sign in again.";
    sessionStorage.setItem("pursuit.event", eventInput.value.trim());
    loginButton.hidden = false; document.querySelector("#signup").hidden=false; logoutButton.hidden = true; loadButton.disabled = true;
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

  async function signIn(createAccount = false) {
    const verifier = random(48);
    const state = random(24);
    const challenge = base64url(new Uint8Array(await crypto.subtle.digest(
      "SHA-256", new TextEncoder().encode(verifier))));
    sessionStorage.setItem("pursuit.pkce.verifier", verifier);
    sessionStorage.setItem("pursuit.pkce.state", state);
    sessionStorage.setItem("pursuit.event", eventInput.value.trim());
    const url = new URL(createAccount ? "/signup" : "/oauth2/authorize", config.cognitoDomain);
    url.search = new URLSearchParams({client_id: config.clientId, response_type: "code",
      redirect_uri: redirectUri(), scope: "openid email pursuit/read pursuit/write",
      state, code_challenge_method: "S256", code_challenge: challenge});
    location.assign(url);
  }

  async function completeSignIn() {
    const params = new URLSearchParams(location.search);
    const code = params.get("code");
    if (!code) { say(invitationToken() ? "Sign in or create an account to accept your event invitation." : "Open an invitation link from your coordinator, then sign in."); return; }
    const suppliedState = params.get("state");
    const expectedState = sessionStorage.getItem("pursuit.pkce.state");
    const verifier = sessionStorage.getItem("pursuit.pkce.verifier");
    history.replaceState(null, "", "/participant.html");
    if (!expectedState || suppliedState !== expectedState || !verifier) {
      throw new Error("Sign-in state check failed. Start login again.");
    }
    sessionStorage.removeItem("pursuit.pkce.state");
    sessionStorage.removeItem("pursuit.pkce.verifier");
    const {response,data:token} = await window.PursuitHttp.requestJson(new URL("/oauth2/token", config.cognitoDomain), {
      method: "POST", headers: {"content-type": "application/x-www-form-urlencoded"},
      body: new URLSearchParams({grant_type: "authorization_code", client_id: config.clientId,
        code, redirect_uri: redirectUri(), code_verifier: verifier})
    });
    if (!response.ok) throw new Error(`Cognito token exchange failed (${response.status}).`);
    if (!token.access_token) throw new Error("Cognito returned no access token.");
    accessToken = token.access_token;
    accessExpiresAt = Date.now() + Math.max(0, Number(token.expires_in || 0) - 30) * 1000;
    eventInput.value = sessionStorage.getItem("pursuit.event") || eventInput.value;
    sessionStorage.removeItem("pursuit.event");
    loginButton.hidden = true;
    logoutButton.hidden = false;
    document.body.classList.add("is-signed-in");
    document.querySelector("#signup").hidden = true;
    loadButton.disabled = false;
    const tokenValue=invitationToken();
    if(tokenValue && eventInput.value){
      try{
        await api("/events/"+encodeURIComponent(eventInput.value)+"/invitations/accept",{
          method:"POST",headers:{"Idempotency-Key":crypto.randomUUID()},body:JSON.stringify({token:tokenValue})});
        sessionStorage.removeItem("pursuit.invite.token");
        document.querySelector("#eventId").closest("label").hidden=true;
        loadButton.hidden=true;eventInput.closest("details").hidden=true;
        say("Invitation accepted. Loading your assigned commitment.");
        await loadEvent();
      }catch(error){
        sessionStorage.removeItem("pursuit.invite.token");
        document.querySelector("#eventId").closest("label").hidden=false;loadButton.hidden=false;
        say("That invitation could not be accepted. Ask your coordinator for a new link. "+error.message);
      }
    }else say("Signed in. Open the invitation link from your coordinator to join an event.");
  }

  function invitationToken(){return sessionStorage.getItem("pursuit.invite.token")||"";}

  async function api(path, options = {}) {
    if (!accessToken) throw new Error("Sign in before requesting event data.");
    if (view.expired(accessExpiresAt)) { clearSession("Your sign-in session expired."); throw new Error("Your sign-in session expired. Sign in again."); }
    const {response,data:payload} = await window.PursuitHttp.requestJson(new URL(path, config.apiBaseUrl), {
      ...options, headers: {Authorization: `Bearer ${accessToken}`,
        ...(options.body ? {"content-type": "application/json"} : {}),
        ...(options.headers || {})}
    });
    if (!response.ok) {
      const message = view.failureMessage(response.status, payload, response.headers.get("x-amzn-requestid"));
      if (response.status === 401) clearSession(message);
      throw new Error(message);
    }
    return payload;
  }

  function render(state) {
    document.querySelector(".participant-chat").hidden=false;
    if (pendingTextDraft && pendingTextDraft.revision !== state.revision) {
      pendingTextDraft=null;
      showParticipantDraft("The event changed after this report was reviewed. Review it again before sending.");
    }
    loadedRevision=state.revision;
    document.querySelector("#participantMessage").hidden = false;
    textInput.disabled=false; reviewButton.disabled=false;
    accepted.replaceChildren();
    const heading=document.createElement("h3"); heading.textContent="Your accepted commitment"; accepted.append(heading);
    const commitments=state.accepted_plan?.commitments || [];
    if (!commitments.length) { const empty=document.createElement("p"); empty.textContent="No current commitment is assigned to this account."; accepted.append(empty); }
    for (const item of commitments) {
      const row=document.createElement("p"); row.className="chat-line";
      const blocked=(state.blocked_commitments||[]).includes(item.commitment_id);
      row.textContent=`${view.humanize(item.commitment_id)} · ${humanTime(item.start)} · ${blocked ? "waiting for an approved change" : "on the current plan"}`;
      accepted.append(row);
    }
    const activated=[...(state.proposals||[])].reverse().find((proposal)=>["ACTIVE","ACTIVATED"].includes(proposal.state));
    if(activated){const activeNote=document.createElement("p");activeNote.className="chat-valid";activeNote.textContent="The revised plan is active. Your recorded decision stays with this event.";accepted.append(activeNote);}
    const owned = new Set(commitments.map((item)=>item.commitment_id));
    const ownChanges = new Set((state.incoming_disruptions || []).flatMap((item)=>(item.affected_commitments || []).filter((id)=>owned.has(id))));
    const hasOpenProposal=(state.proposals || []).some((proposal)=>proposal.state === "PROPOSED");
    if (ownChanges.size && hasOpenProposal) {
      const row=document.createElement("p"); row.className="cause chat-observed";
      row.textContent=`Changed event conditions affect your ${[...ownChanges].map(view.humanize).join(" and ")} commitment. Review the proposal below.`;
      accepted.append(row);
    }
    proposals.replaceChildren();
    const assigned=(state.proposals||[]).filter((proposal)=>(proposal.requirements||[]).length>0);
    const active=[...assigned].reverse().find((proposal)=>proposal.state==="PROPOSED");
    const ordered=active ? [active,...assigned.filter((proposal)=>proposal!==active)] : [...assigned].reverse();
    if (!ordered.length) {
      const activated=[...(state.proposals||[])].reverse().find((proposal)=>["ACTIVE","ACTIVATED"].includes(proposal.state));
      proposals.textContent=activated ? "The revised plan is active. Your recorded decision is saved with this event." : "No proposal currently requires a decision from you.";
    }
    const renderProposal=(proposal,container)=>{
      const box=document.createElement("article"); box.className=`decision chat-message ${proposal===active ? "current" : "history"}`;
      const h=document.createElement("h3"); h.textContent=proposal===active ? "A change needs your decision" : `Earlier decision · ${["ACTIVE","ACTIVATED"].includes(proposal.state) ? "now in effect" : proposal.state === "SUPERSEDED" ? "replaced by newer conditions" : proposal.state === "EXPIRED" ? "deadline passed" : "no longer current"}`; box.append(h);
      if (proposal.expires_at_epoch && proposal===active) { const deadline=document.createElement("p"); deadline.textContent=`Please reply by ${new Date(proposal.expires_at_epoch*1000).toLocaleString()}.`; box.append(deadline); }
      for (const change of proposal.changes||[]) { const row=document.createElement("p"); row.className="chat-change"; row.textContent=`${view.humanize(change.commitment_id)}: ${humanTime(change.before_start)} → ${humanTime(change.after_start)}`; box.append(row); }
      const requirement=(proposal.requirements||[])[0];
      if (requirement?.assumptions?.length) {
        const evidence=document.createElement("details"), summary=document.createElement("summary"); summary.textContent="Why this needs your decision";
        const reason=document.createElement("p"); reason.className="cause"; reason.textContent="The conditions behind your earlier yes include: "+requirement.assumptions.map(([name])=>view.assumptionLabel(name)).join("; ");
        evidence.append(summary,reason); box.append(evidence);
      }
      const valid=(state.valid_approvals?.[proposal.proposal_id]||[]).includes(requirement?.participant);
      const previouslyApproved=(state.approvals?.[proposal.proposal_id]||[]).includes(requirement?.participant);
      const earlier=[...(state.proposals||[])].reverse().find((item)=>item!==proposal && item.state==="SUPERSEDED" && (state.approvals?.[item.proposal_id]||[]).includes(requirement?.participant));
      if (!valid && earlier) {
        const old=(earlier.requirements||[]).find((item)=>item.participant===requirement?.participant);
        const oldVersions=new Map(old?.assumptions||[]);
        const changed=(requirement?.assumptions||[]).filter(([name,version])=>oldVersions.has(name)&&oldVersions.get(name)!==version);
        const cause=document.createElement("p"); cause.className="cause chat-invalid";
        cause.textContent=changed.length ? `Your appointment time may be unchanged, but please confirm again because ${changed.map(([name])=>view.assumptionLabel(name)).join(" and ")} changed.` : "Your earlier yes was for a previous version. Please review the current change.";
        box.append(cause);
      }
      const earlierRequirement=earlier?.requirements?.find((item)=>item.participant===requirement?.participant);
      const sameApprovedContent=earlierRequirement && earlierRequirement.content_hash===requirement?.content_hash;
      const result=document.createElement("p"); result.className=valid ? "pending-tag chat-valid" : "cause chat-pending";
      result.textContent=valid ? (earlier && sameApprovedContent ? "Your earlier yes still counts. Nothing changed that affects your commitment." : earlier ? "Your renewed yes applies to this change." : "Your approval is recorded for this change.") : proposal.state==="ACTIVE" || proposal.state==="ACTIVATED" ? (previouslyApproved ? "Your approval is recorded for the plan now in effect." : "This plan is active; no decision is open.") : proposal.state==="SUPERSEDED" ? "This change has been replaced. Its approval cannot be used." : proposal.state==="EXPIRED" ? "The reply deadline passed. This change is no longer open." : previouslyApproved ? "Please review again; the conditions behind your earlier yes changed." : proposal.state==="REJECTED" ? "This change was declined." : "Please choose whether you can make this change.";
      box.append(result);
      if (proposal.state==="PROPOSED" && !valid) {
        const actions=document.createElement("div"); actions.className="decision-actions mobile-actions";
        for (const choice of ["APPROVE","REJECT"]) {
          const button=document.createElement("button"); button.className=choice==="APPROVE" ? "button primary" : "button secondary"; button.textContent=choice==="APPROVE" ? "Approve this change" : "Decline";
          button.addEventListener("click",async()=>{button.disabled=true;try {
            const response=await api(`/events/${encodeURIComponent(eventInput.value.trim())}/proposals/${encodeURIComponent(proposal.proposal_id)}/decision`,{method:"POST",headers:{"Idempotency-Key":crypto.randomUUID()},body:JSON.stringify({decision:choice})});
            const refreshed=await loadEvent(); if(refreshed) say(choice==="APPROVE" ? "Your approval was recorded for this proposal." : "Your decision to decline was recorded.");
            else say(`Decision response: ${response.status}. Reload the event to confirm current state.`);
          } catch(error) { say(error.message); button.disabled=false; }});
          actions.append(button);
        }
        box.append(actions);
      }
      container.append(box);
    };
    if (active) renderProposal(active,proposals);
    const historical=ordered.filter((proposal)=>proposal!==active);
    if (historical.length) {
      const details=document.createElement("details"), summary=document.createElement("summary"); details.className="chat-history"; summary.textContent=`Earlier decisions (${historical.length})`; details.append(summary);
      for(const proposal of historical) renderProposal(proposal,details);
      proposals.append(details);
    }
  }
  async function loadEvent(silent = false) {
    const eventId = eventInput.value.trim();
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(eventId)) { say("Enter the event key from your coordinator."); return; }
    if (refreshRunning) return false;
    refreshRunning=true;
    loadButton.disabled = true;
    try {
      const state = await api(`/events/${encodeURIComponent(eventId)}`);
      render(state);
      loadedEvent=eventId;
    if (!silent) { const feed=document.querySelector(".participant-feed"),focus=feed.querySelector(".decision.current"); feed.scrollTop=focus ? focus.getBoundingClientRect().top-feed.getBoundingClientRect().top+feed.scrollTop : 0; say("Your event is open. Only your assigned commitments are shown."); }
      startRefresh();
      return true;
    } catch (error) { say(error.message); return false; }
    finally { refreshRunning=false; loadButton.disabled = !accessToken; }
  }

  function showParticipantDraft(message) {
    draftPanel.replaceChildren();
    const card=document.createElement("article");card.className="message-draft";
    const text=document.createElement("p");text.textContent=message;card.append(text);draftPanel.append(card);
  }
  function renderParticipantDraft(message,result) {
    draftPanel.replaceChildren();
    const card=document.createElement("article");card.className="message-draft";
    const quote=document.createElement("p");quote.textContent=`You wrote: “${message}”`;card.append(quote);
    const summary=document.createElement("p");
    const disruption=result.disruption;
    if(disruption?.actual_start!=null) summary.textContent=`Reported actual start: ${result.target} at ${humanTime(disruption.actual_start)}.`;
    else if(disruption?.window_updates?.length) summary.textContent=disruption.window_updates.map(([name,start,end])=>`${name} availability: ${humanTime(start)} to ${humanTime(end)}.`).join(" ");
    else if(disruption?.resource_windows?.length) { const resource=(disruption.assumption||"").replace(/^resource:/,""); const window=disruption.resource_windows.find(([name])=>name===resource); summary.textContent=window?`${resource} availability: ${humanTime(window[1])} to ${humanTime(window[2])}.`:result.reason; }
    else summary.textContent=result.reason || "More detail is needed.";
    card.append(summary);
    const note=document.createElement("p");note.className="message-certainty";
    note.textContent=result.certainty==="ESTIMATE" ? "Estimate only · nothing was recorded. Report the actual time when known." : result.decision==="DRAFT" ? "Reported change · accepted commitments will not change. Sending asks the coordinator to review it." : result.reason;
    card.append(note);
    if(result.decision==="DRAFT") {
      pendingTextDraft={message,revision:result.based_on_revision};
      const button=document.createElement("button");button.type="button";button.className="button primary";button.textContent="Send report to coordinator";
      button.addEventListener("click",sendParticipantReport);card.append(button);
    }
    draftPanel.append(card);
  }
  async function previewParticipantReport(event) {
    event.preventDefault();
    const message=textInput.value.trim();pendingTextDraft=null;
    if(!message){showParticipantDraft("Describe one change to your assigned commitment.");return;}
    if(loadedRevision===null){showParticipantDraft("Load your event before reporting a change.");return;}
    try {
      const result=await api(`/events/${encodeURIComponent(eventInput.value.trim())}/disruption-drafts/preview`,
        {method:"POST",body:JSON.stringify({message})});
      if(result.decision==="DRAFT" && result.based_on_revision!==loadedRevision) {
        showParticipantDraft("The event changed while you were writing. Reload it, then review this message again.");return;
      }
      renderParticipantDraft(message,result);
    } catch(error){showParticipantDraft(`Could not review this report: ${error.message}`);}
  }
  async function sendParticipantReport() {
    const draft=pendingTextDraft;if(!draft)return;
    try {
      const result=await api(`/events/${encodeURIComponent(eventInput.value.trim())}/disruption-drafts`,
        {method:"POST",headers:{"Idempotency-Key":crypto.randomUUID()},
         body:JSON.stringify({message:draft.message,expected_revision:draft.revision})});
      if(result.decision==="SUBMITTED") {
        pendingTextDraft=null;textInput.value="";draftPanel.replaceChildren();
        await loadEvent();say("Report sent. Your accepted commitment remains unchanged while the coordinator reviews it.");
      } else {
        pendingTextDraft=null;showParticipantDraft(result.error || result.reason || "The report needs clarification.");
      }
    } catch(error){pendingTextDraft=null;showParticipantDraft(`Report was not sent: ${error.message}`);}
  }

  function signOut() {
    accessToken = null; accessExpiresAt = 0;
    stopRefresh(); loadedEvent="";
    document.querySelector(".participant-chat").hidden=true;
    sessionStorage.removeItem("pursuit.invite.token");pendingTextDraft=null;draftPanel.replaceChildren();
    textInput.disabled=true; reviewButton.disabled=true;
    document.querySelector("#participantMessage").hidden = true;
    loginButton.hidden = false;
    logoutButton.hidden = true;
    loadButton.disabled = true;
    accepted.textContent = "Sign in to view your accepted commitment.";
    proposals.textContent = "Sign in to view pending decisions.";
    const url = new URL("/logout", config.cognitoDomain);
    url.search = new URLSearchParams({client_id: config.clientId, logout_uri: config.logoutUris?.participant || redirectUri()});
    location.assign(url);
  }

  loginButton.addEventListener("click", () => signIn().catch((error) => say(error.message)));
  document.querySelector("#signup").addEventListener("click",()=>signIn(true).catch((error)=>say(error.message)));
  logoutButton.addEventListener("click", signOut);
  loadButton.addEventListener("click", loadEvent);
  document.querySelector("#participantMessage").addEventListener("submit",previewParticipantReport);
  textInput.addEventListener("input",()=>{if(pendingTextDraft){pendingTextDraft=null;draftPanel.replaceChildren();}});
  document.addEventListener("visibilitychange",()=>{if(document.hidden) stopRefresh(); else if(accessToken&&loadedEvent) { loadEvent(true); startRefresh(); }});
  eventInput.value = new URLSearchParams(location.search).get("event") || "";
  if(inviteFromLink){eventInput.closest("label").hidden=true;loadButton.hidden=true;}
  if (!validConfig) {
    loginButton.disabled = true;
    say("Authenticated mode is not configured. Add the private local auth-config.js from its example.");
    return;
  }
  completeSignIn().catch((error) => say(error.message));
})();
