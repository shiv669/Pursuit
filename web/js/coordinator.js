(() => {
  const config = window.PURSUIT_AUTH_CONFIG;
  const $ = (selector) => document.querySelector(selector);
  const status = $("#status");
  const eventId = $("#eventId");
  let accessToken = null;
  let current = null;
  const say = (message) => { status.textContent = message; };
  const encode = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const random = (size) => encode(crypto.getRandomValues(new Uint8Array(size)));
  const callback = () => config?.redirectUris?.coordinator;
  const configured = config && /^https:\/\//.test(config.apiBaseUrl) && /^https:\/\//.test(config.cognitoDomain)
    && config.clientId && !config.clientId.startsWith("REPLACE") && config.userPoolId && !config.userPoolId.includes("REPLACE")
    && config.issuer && !config.issuer.includes("REPLACE") && /^https:\/\//.test(config.redirectUris?.coordinator || "");

  async function signIn() {
    const verifier = random(48), state = random(24);
    const challenge = encode(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
    sessionStorage.setItem("pursuit.coord.verifier", verifier);
    sessionStorage.setItem("pursuit.coord.state", state);
    sessionStorage.setItem("pursuit.coord.event", eventId.value.trim());
    const url = new URL("/oauth2/authorize", config.cognitoDomain);
    url.search = new URLSearchParams({client_id: config.clientId, response_type: "code", redirect_uri: callback(),
      scope: "openid email pursuit/read pursuit/write", state, code_challenge_method: "S256", code_challenge: challenge});
    location.assign(url);
  }

  async function finishLogin() {
    const params = new URLSearchParams(location.search), code = params.get("code");
    if (!code) return;
    const expected = sessionStorage.getItem("pursuit.coord.state"), verifier = sessionStorage.getItem("pursuit.coord.verifier");
    history.replaceState(null, "", "/coordinator.html");
    if (!expected || params.get("state") !== expected || !verifier) throw new Error("Sign-in state check failed. Start login again.");
    sessionStorage.removeItem("pursuit.coord.state"); sessionStorage.removeItem("pursuit.coord.verifier");
    const response = await fetch(new URL("/oauth2/token", config.cognitoDomain), {method:"POST",
      headers:{"content-type":"application/x-www-form-urlencoded"}, body:new URLSearchParams({grant_type:"authorization_code",
        client_id:config.clientId, code, redirect_uri:callback(), code_verifier:verifier})});
    if (!response.ok) throw new Error(`Cognito token exchange failed (${response.status}).`);
    const token = await response.json();
    if (!token.access_token) throw new Error("Cognito returned no access token.");
    accessToken = token.access_token; eventId.value = sessionStorage.getItem("pursuit.coord.event") || eventId.value;
    sessionStorage.removeItem("pursuit.coord.event"); $("#login").hidden = true; $("#logout").hidden = false;
    $("#load").disabled = false; say("Signed in. Coordinator group and event membership are verified by the service.");
  }

  async function api(path, options = {}) {
    if (!accessToken) throw new Error("Sign in before making a coordinator request.");
    const response = await fetch(new URL(path, config.apiBaseUrl), { ...options,
      headers:{Authorization:`Bearer ${accessToken}`, ...(options.body ? {"content-type":"application/json"}:{}), ...(options.headers || {})}});
    let body; try { body = await response.json(); } catch { body = {error:"Invalid API response."}; }
    if (!response.ok) throw new Error(body.error || `Request rejected (${response.status}).`);
    return body;
  }
  const key = () => crypto.randomUUID();
  const path = () => `/events/${encodeURIComponent(eventId.value.trim())}`;
  const time = (minutes) => `${String(Math.floor(minutes/60)).padStart(2,"0")}:${String(minutes%60).padStart(2,"0")}`;
  const line = (parent, text, cls = "") => { const node = document.createElement("p"); node.textContent = text; if (cls) node.className = cls; parent.append(node); return node; };
  function closure(seeds) {
    const affected = new Set(seeds); let changed = true;
    while (changed) { changed = false; for (const activity of current.event.activities) {
      if (!affected.has(activity.name) && (activity.deps || []).some((dep) => affected.has(dep))) { affected.add(activity.name); changed = true; }
    }}
    return [...affected].sort();
  }
  function fillChoices() {
    const activity = $("#activity"); activity.replaceChildren();
    for (const row of current.event.activities) { const opt=document.createElement("option"); opt.value=row.name; opt.textContent=row.name; activity.append(opt); }
    const resources = [...new Set((current.event.resource_windows || []).map((row) => row[0]))];
    const resource = $("#resource"); resource.replaceChildren();
    for (const name of resources) { const opt=document.createElement("option"); opt.value=name; opt.textContent=name; resource.append(opt); }
    const labels = [...new Set(Object.values(current.participants || {}))];
    const select = document.createElement("select"); select.id="participantLabel";
    for (const name of labels) { const opt=document.createElement("option"); opt.value=name; opt.textContent=name; select.append(opt); }
    const old = $("#participantLabel"); old.replaceWith(select);
    $("#assign").disabled = labels.length === 0;
  }
  function render(state) {
    current = state; $("#revision").textContent = `Revision ${state.revision} · plan ${state.accepted_plan.version}`;
    const timeline=$("#timeline"); timeline.replaceChildren();
    const accepted = state.accepted_plan.commitments || [];
    for (const item of [...accepted].sort((a,b)=>a.start-b.start)) {
      const row=document.createElement("div"); row.className="coord-activity";
      const activity=(state.event.activities || []).find((value)=>value.name===item.commitment_id);
      const protectedState=activity?.state === "STARTED" || activity?.state === "COMPLETED" || activity?.change_prohibited;
      row.textContent=`${time(item.start)} · ${item.commitment_id} · ${item.participant} · ${item.state}${protectedState ? " · protected" : ""}`;
      timeline.append(row);
    }
    for (const blocked of state.blocked_commitments || []) line(timeline, `${blocked} · blocked pending recovery`, "coord-warning");
    for (const disruption of state.incoming_disruptions || []) line(timeline, `Observed reality: ${disruption.disruption_id} changed ${disruption.assumption} to version ${disruption.version}`, "coord-warning");
    fillChoices(); renderProposals(state); renderApprovals(state);
    const history=$("#history"); history.replaceChildren();
    for (const entry of state.history || []) { const li=document.createElement("li"); li.textContent=`${new Date(entry.at*1000).toLocaleString()} · ${entry.type} · ${entry.outcome}`; history.append(li); }
    $("#disrupt").disabled=false; $("#propose").disabled=false;
    say(`Event loaded from the authenticated API at revision ${state.revision}.`);
  }
  function renderProposals(state) {
    const root=$("#proposals"); root.replaceChildren();
    if (!(state.proposals || []).length) { root.textContent="No recovery proposal exists."; return; }
    for (const proposal of [...state.proposals].reverse()) {
      const box=document.createElement("article"); box.className="coord-proposal";
      const title=document.createElement("h3"); title.textContent=`${proposal.proposal_id} · ${proposal.state}`; box.append(title);
      line(box, `Search result: ${proposal.search_status || "not recorded"} · Workflow: ${proposal.workflow_status || "not recorded"}`);
      line(box, proposal.expires_at_epoch ? `Approval deadline: ${new Date(proposal.expires_at_epoch*1000).toLocaleString()}` : "No persisted deadline");
      const base=new Map((state.accepted_plan.commitments || []).map((item)=>[item.commitment_id,item.start]));
      for (const change of proposal.changes || []) {
        line(box, `${change.commitment_id}: ${time(change.before_start)} → ${time(change.after_start)} · ${change.participant}`, "coord-change");
        const deps=(proposal.dependencies || []).find(([id])=>id===change.commitment_id)?.[1] || [];
        if (deps.length) line(box, `Supporting dependency: ${deps.join(", ")}`);
      }
      const valid=new Set(state.valid_approvals?.[proposal.proposal_id] || []);
      const waiting=new Set(state.approvals_requiring_reconsideration?.[proposal.proposal_id] || []);
      for (const req of proposal.requirements || []) {
        const names=(req.commitments || []).join(", ") || proposal.changes.filter((change)=>change.participant===req.participant).map((change)=>change.commitment_id).join(", ");
        const status=valid.has(req.participant) ? "approval valid" : waiting.has(req.participant) ? "approval needed or reconsidered" : "not approved";
        line(box, `${req.participant} · ${names} · ${status}`, valid.has(req.participant) ? "coord-good" : "coord-warning");
        for (const assumption of req.assumptions || []) line(box, `Approval depends on ${assumption[0]} v${assumption[1]}`);
        if (!valid.has(req.participant)) {
          const earlier=[...(state.proposals || [])].reverse().find((item)=>item.proposal_id!==proposal.proposal_id
            && item.state==="SUPERSEDED" && (state.approvals?.[item.proposal_id] || []).includes(req.participant));
          if (earlier) {
            const prior=(earlier.requirements || []).find((item)=>item.participant===req.participant);
            const versions=new Map(prior?.assumptions || []);
            const changed=(req.assumptions || []).filter(([name,version])=>versions.has(name)&&versions.get(name)!==version);
            line(box, changed.length
              ? `Approval invalidated: ${changed.map(([name,version])=>`${name} changed from v${versions.get(name)} to v${version}`).join(", ")}.`
              : `Prior approval for ${earlier.proposal_id} cannot authorize this proposal.`, "coord-warning");
          }
        }
      }
      if (proposal.state === "PROPOSED") {
        const activate=document.createElement("button"); activate.className="button primary"; activate.textContent="Activate this approved replacement";
        activate.addEventListener("click",()=>mutate(`${path()}/proposals/${encodeURIComponent(proposal.proposal_id)}/activate`,{}));
        box.append(activate);
      }
      root.append(box);
    }
  }
  function renderApprovals(state) {
    const root=$("#approvals"); root.replaceChildren();
    for (const proposal of state.proposals || []) {
      const valid=new Set(state.valid_approvals?.[proposal.proposal_id] || []);
      const need=new Set(state.approvals_requiring_reconsideration?.[proposal.proposal_id] || []);
      line(root, `${proposal.proposal_id}: ${valid.size} valid · ${need.size} still needed or invalidated`);
    }
    if (!(state.proposals || []).length) root.textContent="No participant decisions requested yet.";
  }
  async function load() {
    const id=eventId.value.trim(); if (!/^[A-Za-z0-9_-]{1,80}$/.test(id)) { say("Enter a valid event key."); return; }
    try { render(await api(`/events/${encodeURIComponent(id)}`)); }
    catch(error) { say(error.message); }
  }
  async function mutate(url, body) {
    try { const result=await api(url,{method:"POST",headers:{"Idempotency-Key":key()},body:JSON.stringify(body)});
      say(`Command result: ${result.status || "completed"}${result.workflow_status ? ` · expiry workflow ${result.workflow_status}` : ""}.`); await load(); return result;
    } catch(error) { say(error.message); return null; }
  }
  async function createEvent() {
    try { const definition=JSON.parse($("#definition").value); const id=$("#newEventId").value.trim();
      const participants=definition.participants; delete definition.participants;
      const result=await api("/events",{method:"POST",headers:{"Idempotency-Key":key()},body:JSON.stringify({event_id:id,event:definition,participants})});
      eventId.value=id; say(`Event created: ${result.status}. Loading its accepted plan.`); await load();
    } catch(error) { say(`Event creation failed: ${error.message}`); }
  }
  async function assign() {
    const subject=$("#subject").value.trim(), participant=$("#participantLabel").value;
    if (!subject || !participant) { say("Provide the verified Cognito subject and an assigned participant label."); return; }
    await mutate(`${path()}/members`,{subject,role:"PARTICIPANT",participant});
  }
  async function disrupt() {
    const kind=$("#kind").value, name=$("#activity").value;
    const activities=new Map((current.event.activities || []).map((item)=>[item.name,item]));
    const id=`observation-${crypto.randomUUID()}`; let disruption;
    if (kind === "observed_start") {
      disruption={disruption_id:id,assumption:`observed:${name}`,version:(current.assumptions?.[`observed:${name}`]||0)+1,
        affected_commitments:closure([name]),actual_start:Number($("#start").value),commitment_id:name};
    } else if (kind === "activity_window") {
      disruption={disruption_id:id,assumption:`window:${name}`,version:(current.assumptions?.[`window:${name}`]||0)+1,
        affected_commitments:closure([name]),window_updates:[[name,Number($("#start").value),Number($("#end").value)]]};
    } else {
      const resource=$("#resource").value;
      const seeds=[...activities.values()].filter((item)=>(item.resources||[]).includes(resource)||(item.alternatives||[]).includes(resource)).map((item)=>item.name);
      const windows=(current.event.resource_windows || []).filter((row)=>row[0]!==resource).map((row)=>row);
      windows.push([resource,Number($("#start").value),Number($("#end").value)]);
      disruption={disruption_id:id,assumption:`resource:${resource}`,version:(current.assumptions?.[`resource:${resource}`]||0)+1,
        affected_commitments:closure(seeds),resource_windows:windows};
    }
    await mutate(`${path()}/disruptions`,{disruption});
  }
  function switchDisruptionForm() {
    const resource=$("#kind").value==="resource_window";
    $("#activityWrap").hidden=resource; $("#resourceWrap").hidden=!resource;
    $("#endWrap").hidden=$("#kind").value==="observed_start";
  }
  function logout() {
    accessToken=null; current=null; $("#login").hidden=false; $("#logout").hidden=true; $("#load").disabled=true;
    const url=new URL("/logout",config.cognitoDomain); url.search=new URLSearchParams({client_id:config.clientId,logout_uri:config.logoutUris?.coordinator || callback()}); location.assign(url);
  }
  $("#login").addEventListener("click",()=>signIn().catch((error)=>say(error.message)));
  $("#logout").addEventListener("click",logout); $("#load").addEventListener("click",load);
  $("#create").addEventListener("click",createEvent); $("#assign").addEventListener("click",assign);
  $("#disrupt").addEventListener("click",disrupt);
  $("#propose").addEventListener("click",()=>mutate(`${path()}/proposals`,{proposal_id:`recovery-${crypto.randomUUID()}`,search_bound:40000,approval_ttl_seconds:Number($("#ttl").value)}));
  $("#kind").addEventListener("change",switchDisruptionForm);
  if (!configured) { $("#login").disabled=true; say("Cognito is not configured. Install the deployment-generated public auth-config.js."); return; }
  finishLogin().catch((error)=>say(error.message));
})();
