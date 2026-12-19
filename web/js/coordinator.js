(() => {
  const config = window.PURSUIT_AUTH_CONFIG;
  const view = window.PursuitPresentation;
  const $ = (selector) => document.querySelector(selector);
  const status = $("#status");
  const eventId = $("#eventId");
  let accessToken = null;
  let accessExpiresAt = 0;
  let current = null;
  let refreshTimer = null;
  let refreshRunning = false;
  let outcomeEvent = "";
  const recentOutcomes = [];
  const recentInvitationUrls = new Map();
  let pendingTextDraft = null;
  let setupWizard = null;
  const say = (message, kind = "") => { status.textContent = message; status.className = `coord-status ${kind}`.trim(); };
  const encode = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const random = (size) => encode(crypto.getRandomValues(new Uint8Array(size)));
  const callback = () => config?.redirectUris?.coordinator;
  const configured = config && /^https:\/\//.test(config.apiBaseUrl) && /^https:\/\//.test(config.cognitoDomain)
    && config.clientId && !config.clientId.startsWith("REPLACE") && config.userPoolId && !config.userPoolId.includes("REPLACE")
    && config.issuer && !config.issuer.includes("REPLACE") && /^https:\/\//.test(config.redirectUris?.coordinator || "");

  function clearSession(message) {
    document.body.classList.remove("is-signed-in");
    accessToken = null; accessExpiresAt = 0;
    stopRefresh();
    current = null; $("#conversation").replaceChildren(); $(".coord-chat").hidden=true; $("#revision").textContent = "Sign in to load an event";
    $("#eventSetup").hidden=true; $("#setupMessages").replaceChildren(); $("#setupReview").replaceChildren(); setupWizard=null;
    $(".chat-next").hidden = true;
    $("#coordinatorText").disabled=true; $("#coordinatorReview").disabled=true;
    $("#coordinatorMessage").hidden = true;
    sessionStorage.setItem("pursuit.coord.event", eventId.value.trim());
    $("#login").hidden = false; $("#signup").hidden = false; $("#logout").hidden = true; $("#load").disabled = true;
    say(`${message} Sign in again to continue. Your event key is retained in this tab.`, "error");
  }

  async function signIn(createAccount = false) {
    const verifier = random(48), state = random(24);
    const challenge = encode(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
    sessionStorage.setItem("pursuit.coord.verifier", verifier);
    sessionStorage.setItem("pursuit.coord.state", state);
    sessionStorage.setItem("pursuit.coord.event", eventId.value.trim());
    const url = new URL(createAccount ? "/signup" : "/oauth2/authorize", config.cognitoDomain);
    url.search = new URLSearchParams({client_id: config.clientId, response_type: "code", redirect_uri: callback(),
      scope: "openid email pursuit/read pursuit/write", state, code_challenge_method: "S256", code_challenge: challenge});
    location.assign(url);
  }

  async function finishLogin() {
    const params = new URLSearchParams(location.search), code = params.get("code");
    if (!code) { say("Sign in to open your event. New coordinators can create one after signing in."); return; }
    const expected = sessionStorage.getItem("pursuit.coord.state"), verifier = sessionStorage.getItem("pursuit.coord.verifier");
    history.replaceState(null, "", "/coordinator.html");
    if (!expected || params.get("state") !== expected || !verifier) throw new Error("Sign-in state check failed. Start login again.");
    sessionStorage.removeItem("pursuit.coord.state"); sessionStorage.removeItem("pursuit.coord.verifier");
    const {response,data:token} = await window.PursuitHttp.requestJson(new URL("/oauth2/token", config.cognitoDomain), {method:"POST",
      headers:{"content-type":"application/x-www-form-urlencoded"}, body:new URLSearchParams({grant_type:"authorization_code",
        client_id:config.clientId, code, redirect_uri:callback(), code_verifier:verifier})});
    if (!response.ok) throw new Error(`Cognito token exchange failed (${response.status}).`);
    if (!token.access_token) throw new Error("Cognito returned no access token.");
    accessToken = token.access_token; accessExpiresAt = Date.now() + Math.max(0, Number(token.expires_in || 0) - 30) * 1000;
    eventId.value = sessionStorage.getItem("pursuit.coord.event") || eventId.value;
    sessionStorage.removeItem("pursuit.coord.event"); $("#login").hidden = true; $("#logout").hidden = false; $("#signup").hidden = true;
    document.body.classList.add("is-signed-in");
    $("#load").disabled = false; say("Signed in. Pursuit checks your access separately for each event.");
    if(eventId.value) await load(); else startSetup();
  }

  async function api(path, options = {}) {
    if (!accessToken) throw new Error("Sign in before making a coordinator request.");
    if (view.expired(accessExpiresAt)) { clearSession("Your sign-in session expired."); throw new Error("Your sign-in session expired. Sign in again."); }
    const {response,data:body} = await window.PursuitHttp.requestJson(new URL(path, config.apiBaseUrl), { ...options,
      headers:{Authorization:`Bearer ${accessToken}`, ...(options.body ? {"content-type":"application/json"}:{}), ...(options.headers || {})}});
    if (!response.ok) {
      const message = view.failureMessage(response.status, body, response.headers.get("x-amzn-requestid"));
      if (response.status === 401) clearSession(message);
      throw new Error(message);
    }
    return body;
  }
  const key = () => crypto.randomUUID();
  const path = () => `/events/${encodeURIComponent(eventId.value.trim())}`;
  const time = (minutes) => { const hour=Math.floor(minutes/60); return `${hour%12||12}:${String(minutes%60).padStart(2,"0")} ${hour<12?"AM":"PM"}`; };
  const minuteValue = (value) => { const match = /^(\d{2}):(\d{2})$/.exec(value || ""); if (!match || Number(match[1])>23 || Number(match[2])>59) return null; return Number(match[1])*60 + Number(match[2]); };
  const line = (parent, text, cls = "") => { const node = document.createElement("p"); node.textContent = text; if (cls) node.className = cls; parent.append(node); return node; };

  function stopRefresh() {
    if (refreshTimer) clearInterval(refreshTimer);
    refreshTimer = null;
  }

  function startRefresh() {
    stopRefresh();
    if (!accessToken || !current || document.hidden) return;
    refreshTimer = setInterval(() => { if (!refreshRunning) load(true); }, 15000);
  }

  function bubble(root, kind, heading, text) {
    const card = document.createElement("article");
    card.className = `chat-message ${kind || "system"}`;
    const title = document.createElement("h3"); title.textContent = heading; card.append(title);
    if (text) line(card, text, "chat-copy");
    root.append(card);
    return card;
  }

  function renderConversation(state) {
    const root = $("#conversation"); root.replaceChildren();
    const plan = state.accepted_plan || {};
    const commitments = [...(plan.commitments || [])].sort((a,b)=>a.start-b.start);
    const accepted = bubble(root, "accepted", "Current plan",
      "These are the event's scheduled commitments. Participant decisions appear with each proposed change.");
    const blocked = new Set(state.blocked_commitments || []);
    for (const item of commitments) {
      const activity = (state.event?.activities || []).find((row)=>row.name===item.commitment_id);
      const protectedCommitment = activity && (activity.state === "STARTED" || activity.state === "COMPLETED" || activity.change_prohibited);
      line(accepted, `${time(item.start)} · ${view.humanize(item.commitment_id)} · ${view.humanize(item.participant)}${blocked.has(item.commitment_id) ? " · waiting for recovery" : protectedCommitment ? " · cannot be moved" : " · agreed"}`, blocked.has(item.commitment_id) ? "chat-blocked" : "chat-line");
    }
    const labels=[...new Set(Object.values(state.participants||{}))].filter(Boolean);
    if(labels.length){
      const invites=document.createElement("details");invites.className="chat-message invitation-tools";const inviteTitle=document.createElement("summary");inviteTitle.textContent="Invite participants";invites.append(inviteTitle);line(invites,"Each invitation is limited to one assigned commitment and can be used once.");root.append(invites);
      for(const label of labels){const button=document.createElement("button");button.type="button";button.className="button secondary";button.textContent="Create invite for "+view.humanize(label);button.addEventListener("click",()=>createInvitation(label));invites.append(button);
        const inviteUrl=recentInvitationUrls.get(label);if(inviteUrl){const row=document.createElement("p"),link=document.createElement("a");link.href=inviteUrl;link.textContent="Copy one-use invitation";link.rel="noreferrer";link.addEventListener("click",async(event)=>{event.preventDefault();try{await navigator.clipboard.writeText(inviteUrl);link.textContent="Invitation copied";}catch{link.textContent=inviteUrl;}});row.append(link);invites.append(row);}}
    }
    for (const disruption of state.incoming_disruptions || []) {
      const assumption = bubble(root, "observed", "Observed change", `${view.assumptionLabel(disruption.assumption)} changed.`);
      if (Number.isInteger(disruption.actual_start)) line(assumption, `${view.humanize(disruption.commitment_id || "Activity")} actually started at ${time(disruption.actual_start)}.`, "chat-line");
      for (const [name,start,end] of disruption.window_updates || []) line(assumption, `${view.humanize(name)} availability changed to ${time(start)}–${time(end)}.`, "chat-line");
      const resources = disruption.resource_windows || [];
      for (const [name,start,end] of resources) line(assumption, `${view.humanize(name)} availability: ${time(start)}–${time(end)}.`, "chat-line");
      if (disruption.affected_commitments?.length) line(assumption, `This also affects: ${disruption.affected_commitments.map(view.humanize).join(", ")}.`, "chat-impact");
      for (const id of disruption.affected_commitments || []) if (blocked.has(id)) line(assumption, `${view.humanize(id)} is waiting for an approved replacement.`, "chat-blocked");
    }
    for (const draft of state.whatsapp_drafts || []) {
      const report = bubble(root, "report", `${draft.source === "WEB" ? "Participant report" : "Vendor report"} · ${draft.participant} · ${draft.status}`, draft.message);
      const data = draft.disruption || {};
      if (Number.isInteger(data.actual_start)) line(report, `Interpreted as ${data.commitment_id} starting at ${time(data.actual_start)}.`, "chat-impact");
      for (const [name,start,end] of data.window_updates || []) line(report, `Interpreted availability: ${name}, ${time(start)}–${time(end)}.`, "chat-impact");
      for (const [name,start,end] of data.resource_windows || []) line(report, `Interpreted resource window: ${name}, ${time(start)}–${time(end)}.`, "chat-impact");
      if (draft.status === "PENDING") {
        line(report, "This is a draft. Confirming records the observed disruption; it does not approve or activate a replacement.", "chat-copy");
        for (const [label,action] of [["Confirm report", "confirm"], ["Dismiss", "reject"]]) {
          const button=document.createElement("button"); button.className=`button ${action === "confirm" ? "primary" : "secondary"}`; button.textContent=label;
          button.addEventListener("click",()=>mutate(`${path()}/whatsapp/drafts/${encodeURIComponent(draft.draft_id)}/${action}`,{})); report.append(button);
        }
      }
    }
    const proposals = state.proposals || [];
    const active = [...proposals].reverse().find((item)=>item.state === "PROPOSED");
    const historical = proposals.filter((item)=>item !== active);
    const renderProposal = (proposal, historyOnly = false) => {
      const currentProposal = proposal === active && !historyOnly;
      const valid = new Set(state.valid_approvals?.[proposal.proposal_id] || []);
      const search = view.searchSummary(proposal.search_status, proposal.state);
      const stateLabel = proposal.state === "PROPOSED" ? "Ready for review" : ["ACTIVATED","ACTIVE"].includes(proposal.state) ? "Now in effect" : proposal.state === "SUPERSEDED" ? "Replaced by newer conditions" : proposal.state === "EXPIRED" ? "Review deadline passed" : view.humanize(proposal.state);
      const card = bubble(root, currentProposal ? "proposal current" : "proposal historical", currentProposal ? "Possible replacement" : `Earlier decision · ${stateLabel}`, search);
      if (historyOnly) card.classList.add("chat-history-item");
      const changes = proposal.changes || [];
      if (!changes.length) line(card, "No commitment changes were recorded for this proposal.", "chat-copy");
      for (const change of changes) line(card, `${view.humanize(change.commitment_id)} · ${time(change.before_start)} → ${time(change.after_start)} · ${view.humanize(change.participant)}`, "chat-change");
      const currentCommitments = new Set(changes.map((item)=>item.commitment_id));
      const affected = new Set((proposal.resolves_blocked || []));
      for (const item of commitments) if (!currentCommitments.has(item.commitment_id) && affected.has(item.commitment_id)) line(card, `${view.humanize(item.commitment_id)} stays at ${time(item.start)}.`, "chat-impact");
      for (const requirement of proposal.requirements || []) {
        const recorded = (state.approvals?.[proposal.proposal_id] || []).includes(requirement.participant);
        const ok = proposal.state === "PROPOSED" ? valid.has(requirement.participant) : recorded;
        const earlier = proposals.find((item)=>item !== proposal && item.state === "SUPERSEDED" && (state.approvals?.[item.proposal_id] || []).includes(requirement.participant));
        const oldRequirement = earlier?.requirements?.find((item)=>item.participant===requirement.participant);
        const oldVersions = new Map(oldRequirement?.assumptions || []);
        const changed = (requirement.assumptions || []).filter(([name,version])=>oldVersions.has(name)&&oldVersions.get(name)!==version);
        const decisionText = proposal.state === "PROPOSED" ? (ok ? (earlier && oldRequirement?.content_hash === requirement.content_hash ? "earlier confirmation still counts" : earlier ? "renewed confirmation is valid" : "confirmation is valid") : changed.length ? "needs to confirm again" : "needs to decide") : (recorded ? "approved this proposal" : "no approval recorded in saved history");
        line(card, `${view.humanize(requirement.participant)}: ${decisionText}${requirement.commitments?.length ? ` / ${requirement.commitments.map(view.humanize).join(", ")}` : ""}.`, ok ? "chat-valid" : proposal.state === "PROPOSED" ? "chat-pending" : "chat-copy");
        if (changed.length) line(card, `Please confirm again because ${changed.map(([name])=>view.assumptionLabel(name)).join(" and ")} changed.`, "chat-impact");
        else if (!ok && earlier && oldRequirement?.content_hash !== requirement.content_hash) line(card, "The earlier agreement no longer covers this version. Please ask this person to review it again.", "chat-impact");
        if (proposal.state === "PROPOSED" && ok && earlier && oldRequirement?.content_hash === requirement.content_hash) line(card, "Earlier approval retained: its commitment and supporting assumptions still match.", "chat-copy");
        else if (proposal.state === "PROPOSED" && ok && earlier && oldRequirement?.content_hash !== requirement.content_hash) line(card, "A current approval is recorded for the changed proposal.", "chat-copy");
        else if (proposal.state === "PROPOSED" && ok) line(card, "Approval is valid for this proposal.", "chat-copy");
      }
      const required = (proposal.requirements || []).length;
      const approved = (proposal.requirements || []).filter((item)=>proposal.state === "PROPOSED" ? valid.has(item.participant) : (state.approvals?.[proposal.proposal_id] || []).includes(item.participant)).length;
      if (required) line(card, proposal.state === "PROPOSED" ? `${approved} of ${required} required approvals are valid.` : `${approved} of ${required} recorded decisions approved this proposal.`, "chat-copy");
      if (proposal.expires_at_epoch && proposal.state === "PROPOSED") line(card, `Please reply by ${new Date(proposal.expires_at_epoch*1000).toLocaleString()}.`, "chat-copy");
      if (proposal.state !== "PROPOSED") line(card, `This proposal is ${proposal.state.toLowerCase()} and cannot be activated.`, "chat-blocked");
      if (currentProposal && proposal.search_status === "INFEASIBLE") line(card, "The accepted plan remains in place. No replacement was established.", "chat-blocked");
      if (currentProposal && proposal.search_status === "SEARCH_EXHAUSTED") line(card, "Pursuit could not finish checking. It cannot yet say whether a workable replacement exists.", "chat-blocked");
      if (currentProposal && required > 0 && approved === required) {
        const button=document.createElement("button"); button.className="button primary"; button.textContent="Use this revised plan";
        button.addEventListener("click",()=>mutate(`${path()}/proposals/${encodeURIComponent(proposal.proposal_id)}/activate`,{})); card.append(button);
      } else if (currentProposal && approved < required) line(card, `${required - approved} more ${required - approved === 1 ? "person needs" : "people need"} to confirm before this plan can take effect.`, "chat-pending");
      return card;
    };
    if (active) renderProposal(active);
    const activated = [...proposals].reverse().find((item)=>["ACTIVE","ACTIVATED"].includes(item.state));
    if (!active && activated) {
      const result=bubble(root,"system current-outcome","Recovery is active","The accepted plan now includes this replacement.");
      for(const change of activated.changes || []){
        const acceptedNow=commitments.find((item)=>item.commitment_id===change.commitment_id);
        if(acceptedNow)line(result,`${view.humanize(change.commitment_id)} is now scheduled for ${time(acceptedNow.start)}.`,"chat-change");
      }
      for (const requirement of activated.requirements || []) {
        const recorded=(state.approvals?.[activated.proposal_id] || []).includes(requirement.participant);
        const earlier=[...proposals].reverse().find((item)=>item.state==="SUPERSEDED" && (state.approvals?.[item.proposal_id] || []).includes(requirement.participant));
        const previous=(earlier?.requirements || []).find((item)=>item.participant===requirement.participant);
        const current=(activated.requirements || []).find((item)=>item.participant===requirement.participant);
        const oldVersions=new Map(previous?.assumptions || []);
        const changed=(current?.assumptions || []).filter(([name,version])=>oldVersions.has(name)&&oldVersions.get(name)!==version).map(([name])=>view.assumptionLabel(name));
        const decision=recorded ? (earlier ? (changed.length ? `approval renewed after ${changed.join(" and ")} changed` : "earlier approval retained") : "approval recorded") : "no approval recorded in saved history";
        line(result,`${view.humanize(requirement.participant)}: ${decision}.`,recorded ? "chat-valid" : "chat-copy");
      }
    }
    if (historical.length) {
      const history = document.createElement("details"); history.className="chat-history";
      const summary=document.createElement("summary"); summary.textContent=`Earlier proposals (${historical.length})`; history.append(summary); root.append(history);
      for (const proposal of historical) history.append(renderProposal(proposal, true));
    }
    const activationHistory = (state.history || []).filter((item)=>item.type === "activate" || item.type === "reject_proposal");
    if (activationHistory.length) {
      const history=document.createElement("details");history.className="chat-history decision-history";
      const summary=document.createElement("summary");summary.textContent="Decision history";history.append(summary);root.append(history);
      const records=bubble(history, "system", "Recorded outcomes", "These decisions are saved with the event.");
      for (const item of activationHistory.slice(-5)) {
        const activated = item.type === "activate" && item.outcome === "ACTIVATED";
        const message = item.type === "activate"
          ? (activated ? "The replacement became the accepted plan." : "Pursuit refused to change the accepted plan.")
          : "A participant declined the proposed change.";
        line(records, `${message} · ${new Date(item.at*1000).toLocaleString()}.`, activated ? "chat-valid" : "chat-copy");
      }
    }
    for (const outcome of recentOutcomes) bubble(root, outcome.refused ? "observed" : "system", outcome.title, outcome.text);
    if (!active && !proposals.length && !state.incoming_disruptions?.length && !state.whatsapp_drafts?.length) line(root, "Nothing needs attention. The accepted plan remains current.", "chat-empty");
  }

  function addField(parent, title, value, key, type = "text", options = null) {
    const label=document.createElement("label"); label.textContent=title;
    let input;
    if (options) { input=document.createElement("select"); for (const [v,text] of options) { const option=document.createElement("option"); option.value=v; option.textContent=text; input.append(option); } }
    else { input=document.createElement("input"); input.type=type; }
    input.dataset.key=key; input.value=value ?? ""; if (type==="number") { input.min="1"; input.step="1"; }
    label.append(input); parent.append(label); return input;
  }
  function addActivityRow(value = {}) {
    const box=document.createElement("article"); box.className="builder-row activity-definition";
    const fields=document.createElement("div"); fields.className="builder-fields";
    addField(fields,"Activity name",value.name,"name");
    addField(fields,"Participant / vendor label",value.participant,"participant");
    addField(fields,"Accepted start",""+(value.start==null?"":time(value.start)),"start","time");
    addField(fields,"Duration (minutes)",value.duration,"duration","number");
    addField(fields,"Earliest start",value.window?time(value.window[0]):"","earliest","time");
    addField(fields,"Latest finish",value.window?time(value.window[1]):"","latest","time");
    addField(fields,"Must follow (comma separated)",(value.deps||[]).join(", "),"deps");
    addField(fields,"Resources (comma separated)",(value.resources||[]).join(", "),"resources");
    addField(fields,"Commitment state",value.state||"PROPOSED","state","text",[["PROPOSED","Flexible / proposed"],["ACCEPTED","Accepted"],["STARTED","Already started"],["IRREVERSIBLE","Irreversible"],["COMPLETED","Completed"]]);
    const lockLabel=document.createElement("label"), lock=document.createElement("input"); lock.type="checkbox"; lock.dataset.key="change_prohibited"; lock.checked=Boolean(value.change_prohibited); lockLabel.append(lock," Do not move this commitment"); fields.append(lockLabel);
    box.append(fields); const remove=document.createElement("button"); remove.type="button"; remove.className="button secondary"; remove.textContent="Remove activity"; remove.addEventListener("click",()=>{box.remove(); updatePreview();}); box.append(remove);
    $("#activityRows").append(box); box.addEventListener("input",updatePreview); box.addEventListener("change",updatePreview); updatePreview();
  }
  function addResourceRow(value = {}) {
    const box=document.createElement("article"); box.className="builder-row resource-definition"; const fields=document.createElement("div"); fields.className="builder-fields";
    addField(fields,"Resource name",value.name,"name"); addField(fields,"Available from",value.from==null?"":time(value.from),"from","time"); addField(fields,"Available until",value.until==null?"":time(value.until),"until","time");
    box.append(fields); const remove=document.createElement("button"); remove.type="button"; remove.className="button secondary"; remove.textContent="Remove resource"; remove.addEventListener("click",()=>{box.remove(); updatePreview();}); box.append(remove);
    $("#resourceRows").append(box); box.addEventListener("input",updatePreview); box.addEventListener("change",updatePreview); updatePreview();
  }
  function readFields(row) { return Object.fromEntries([...row.querySelectorAll("[data-key]")].map((input)=>[input.dataset.key,input.type==="checkbox"?input.checked:input.value.trim()])); }
  function buildDefinition() {
    const name=$("#eventName").value.trim(), activityRows=[...document.querySelectorAll(".activity-definition")].map(readFields), resourceRows=[...document.querySelectorAll(".resource-definition")].map(readFields);
    if (!name || !activityRows.length) throw new Error("Enter an event name and at least one activity.");
    const names=activityRows.map((a)=>a.name); if (names.some((v)=>!v) || new Set(names).size!==names.length) throw new Error("Activity names must be present and unique.");
    const resources=new Map();
    for (const row of resourceRows) { const from=minuteValue(row.from), until=minuteValue(row.until); if (!row.name || from===null || until===null || from>=until || resources.has(row.name)) throw new Error("Each resource needs a unique name and a valid availability interval."); resources.set(row.name,[from,until]); }
    const participants={}; const activities=activityRows.map((row)=>{
      const start=minuteValue(row.start), earliest=minuteValue(row.earliest), latest=minuteValue(row.latest), duration=Number(row.duration), deps=row.deps.split(",").map((v)=>v.trim()).filter(Boolean), used=row.resources.split(",").map((v)=>v.trim()).filter(Boolean);
      if (start===null || earliest===null || latest===null || !Number.isInteger(duration) || duration<1 || start<earliest || start+duration>latest) throw new Error(`${row.name}: enter valid times and a duration that fits its window.`);
      if (!row.participant) throw new Error(`${row.name}: enter the assigned participant or vendor label.`);
      if (deps.some((d)=>!names.includes(d)||d===row.name)) throw new Error(`${row.name}: a dependency is missing or refers to itself.`);
      if (used.some((resource)=>!resources.has(resource))) throw new Error(`${row.name}: every required resource needs an availability interval.`);
      if (deps.some((dep)=>{const before=activityRows.find((a)=>a.name===dep), beforeStart=minuteValue(before.start), beforeDuration=Number(before.duration); return beforeStart===null || !Number.isInteger(beforeDuration) || beforeStart+beforeDuration>start;})) throw new Error(`${row.name}: its accepted start violates a dependency.`);
      if (used.some((r)=>{const [lo,hi]=resources.get(r); return start<lo||start+duration>hi;})) throw new Error(`${row.name}: its accepted time is outside a required resource's availability.`);
      participants[row.name]=row.participant;
      return {name:row.name,duration,start,window:[earliest,latest],state:row.state,deps,resources:used,alternatives:[],consent_to_move:!row.change_prohibited,change_prohibited:row.change_prohibited};
    });
    return {name,activities,resource_windows:[...resources].map(([resource,[lo,hi]])=>[resource,lo,hi]),participants};
  }
  function updatePreview() { const preview=$("#definitionPreview"); if (!preview) return; try { preview.textContent=JSON.stringify(buildDefinition(),null,2); } catch(error) { preview.textContent=error.message; } }
  function loadDefinition(definition) {
    if (!definition || typeof definition.name!=="string" || !Array.isArray(definition.activities) || !Array.isArray(definition.resource_windows) || !definition.participants || typeof definition.participants!=="object") throw new Error("Expected name, activities, resource_windows, and participants fields.");
    $("#eventName").value=definition.name; $("#activityRows").replaceChildren(); $("#resourceRows").replaceChildren();
    for (const a of definition.activities) addActivityRow({...a,participant:definition.participants[a.name]});
    for (const [name,from,until] of definition.resource_windows) addResourceRow({name,from,until}); updatePreview();
  }
  function loadWeddingExample() {
    loadDefinition({name:"Pine Lodge winter wedding (editable example)",activities:[
      {name:"arrival",duration:20,start:900,window:[900,1000],state:"PROPOSED"},
      {name:"photos",duration:20,start:920,window:[920,1100],deps:["arrival"],resources:["photographer"]},
      {name:"ceremony",duration:15,start:990,window:[990,1100],deps:["photos"]},
      {name:"catering",duration:30,start:1100,window:[1100,1130],state:"STARTED",resources:["kitchen"]},
      {name:"speeches",duration:15,start:1130,window:[1130,1160],deps:["catering"],change_prohibited:true},
      {name:"teardown",duration:10,start:1200,window:[1200,1220],resources:["venue"],change_prohibited:true}],
      resource_windows:[["photographer",900,1100],["kitchen",1100,1130],["venue",1200,1220]],
      participants:{arrival:"shuttle",photos:"photographer",ceremony:"coordinator",catering:"caterer",speeches:"couple",teardown:"venue_manager"}});
    say("Editable synthetic example loaded. Review its commitments before creating the event.","success");
  }
  function closure(seeds) {
    const affected = new Set(seeds); let changed = true;
    while (changed) { changed = false; for (const activity of current.event.activities) {
      if (!affected.has(activity.name) && (activity.deps || []).some((dep) => affected.has(dep))) { affected.add(activity.name); changed = true; }
    }}
    return [...affected].sort();
  }
  function fillChoices() {
    const activity = $("#activity"), previousActivity = activity.value; activity.replaceChildren();
    for (const row of current.event.activities) { const opt=document.createElement("option"); opt.value=row.name; opt.textContent=row.name; activity.append(opt); }
    if ([...activity.options].some((option)=>option.value===previousActivity)) activity.value=previousActivity;
    const resources = [...new Set((current.event.resource_windows || []).map((row) => row[0]))];
    const resource = $("#resource"), previousResource = resource.value; resource.replaceChildren();
    for (const name of resources) { const opt=document.createElement("option"); opt.value=name; opt.textContent=name; resource.append(opt); }
    if ([...resource.options].some((option)=>option.value===previousResource)) resource.value=previousResource;
    const labels = [...new Set(Object.values(current.participants || {}))];
    const select = $("#participantLabel"); select.replaceChildren();
    for (const name of labels) { const opt=document.createElement("option"); opt.value=name; opt.textContent=name; select.append(opt); }
    select.disabled = labels.length === 0;
    $("#assign").disabled = labels.length === 0;
  }
  function render(state) {
    $(".coord-chat").hidden=false;
    current = state; $("#revision").textContent = `Revision ${state.revision} · plan ${state.accepted_plan.version}`;
    $("#coordinatorMessage").hidden = false;
    if (pendingTextDraft && pendingTextDraft.revision !== state.revision) {
      pendingTextDraft = null;
      showDraftNotice("The event changed after this text was reviewed. Review it again against the current event before recording.");
    }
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
    fillChoices(); renderConversation(state); renderProposals(state); renderApprovals(state); renderWhatsAppDrafts(state.whatsapp_drafts || []); renderDirective(state);
    $("#coordinatorText").disabled=false; $("#coordinatorReview").disabled=false;
    const history=$("#history"); history.replaceChildren();
    for (const entry of state.history || []) { const li=document.createElement("li"); li.textContent=`${new Date(entry.at*1000).toLocaleString()} · ${entry.type} · ${entry.outcome}`; history.append(li); }
    $("#disrupt").disabled=false; $("#propose").disabled=false;
  }
  function renderDirective(state) {
    const title=$("#directiveTitle"), text=$("#directiveText"), action=$("#directiveAction");
    document.querySelector(".chat-next").hidden = false;
    action.hidden=true; action.onclick=null;
    const jump=(selector,label)=>{action.textContent=label;action.hidden=false;action.onclick=()=>{const advanced=$("#advancedControls");if(advanced)advanced.open=true;document.querySelector(selector)?.scrollIntoView({behavior:"smooth",block:"center"});};};
    const pending=(state.whatsapp_drafts||[]).filter((draft)=>draft.status==="PENDING");
    if (pending.length) {
      title.textContent="Review the incoming vendor report";
      text.textContent=`${pending.length} report${pending.length===1?" is":"s are"} awaiting your confirmation. The accepted plan has not changed.`;
      action.hidden=true; return;
    }
    const proposals=state.proposals||[];
    const active=[...proposals].reverse().find((proposal)=>proposal.state==="PROPOSED");
    if (active) {
      const valid=new Set(state.valid_approvals?.[active.proposal_id]||[]);
      const waiting=(active.requirements||[]).filter((requirement)=>!valid.has(requirement.participant)).map((requirement)=>requirement.participant);
      if (!waiting.length && active.search_status!=="SEARCH_EXHAUSTED") {
        title.textContent="All required approvals are valid";
        text.textContent="The current proposal message shows the replacement and its activation action.";
        action.hidden=true;
      } else {
        title.textContent="Waiting for participant decisions";
        text.textContent=waiting.length ? `Still needed or reconsidered: ${[...new Set(waiting)].join(", ")}. The accepted plan remains in place.` : "Search ended before feasibility was established. Do not treat this proposal as a confirmed recovery.";
        action.hidden=true;
      }
      return;
    }
    const latest=[...proposals].reverse()[0];
    if (latest?.state==="SUPERSEDED" && (state.blocked_commitments||[]).length) {
      title.textContent="The earlier proposal is superseded";
      text.textContent="Do not activate that version. New observed conditions require a current recovery proposal; the accepted plan has not changed.";
      action.textContent="Generate current recovery"; action.hidden=false;
      action.onclick=()=>{const advanced=$("#advancedControls");advanced.open=true;$("#propose").click();}; return;
    }
    if (latest?.search_status==="INFEASIBLE") {
      title.textContent="No valid recovery was found";
      text.textContent="The accepted plan is unchanged. Review the blocking constraints and report new facts only when they are confirmed.";
      return;
    }
    if (latest?.search_status==="SEARCH_EXHAUSTED") {
      title.textContent="Recovery is still unknown";
      text.textContent="The search limit was reached; that does not prove the event is infeasible.";
      return;
    }
    if ((state.blocked_commitments||[]).length) {
      title.textContent="Observed changes need a replacement plan";
      text.textContent=`${state.blocked_commitments.length} commitment${state.blocked_commitments.length===1?" is":"s are"} blocked pending recovery.`;
      action.textContent="Generate recovery proposal"; action.hidden=false;
      action.onclick=()=>{const advanced=$("#advancedControls");advanced.open=true;$("#propose").click();}; return;
    }
    title.textContent="The accepted plan is current";
    text.textContent="No disruption is waiting for recovery. Record a change only after it is observed.";
  }
  function renderWhatsAppDrafts(drafts) {
    $("#whatsappPanel").hidden = !drafts.length;
    const root=$("#whatsappDrafts"); root.replaceChildren();
    if (!drafts.length) { root.textContent="No incoming reports."; return; }
    for (const draft of [...drafts].reverse()) {
      const box=document.createElement("article"); box.className="coord-proposal";
      line(box,`${draft.participant}: ${draft.status}`);
      const message=document.createElement("p"); message.textContent=draft.message; box.append(message);
      const observed=draft.disruption || {};
      const interpretation=document.createElement("p"); interpretation.className="coord-warning";
      if (observed.actual_start !== null && observed.actual_start !== undefined) {
        interpretation.textContent=`Reported fact for confirmation: ${observed.commitment_id || observed.affected_commitments?.[0] || "Unknown activity"} actually started at ${time(observed.actual_start)}.`;
      } else if ((observed.window_updates || []).length) {
        interpretation.textContent="Reported availability for confirmation: " + observed.window_updates.map(([name,start,end])=>`${name}, ${time(start)}–${time(end)}`).join("; ") + ".";
      } else if ((observed.resource_windows || []).length) {
        const resource=(observed.assumption || "").replace(/^resource:/,"");
        interpretation.textContent="Reported resource availability for confirmation: " + observed.resource_windows.filter(([name])=>name===resource).map(([name,start,end])=>`${name}, ${time(start)}–${time(end)}`).join("; ") + ".";
      } else interpretation.textContent="The message did not produce a supported structured disruption.";
      box.append(interpretation);
      if (draft.status === "PENDING") for (const [label,action] of [["Confirm disruption","confirm"],["Dismiss report","reject"]]) {
        const button=document.createElement("button"); button.className=action === "confirm" ? "button primary" : "button secondary"; button.textContent=label;
        button.addEventListener("click",()=>mutate(`${path()}/whatsapp/drafts/${encodeURIComponent(draft.draft_id)}/${action}`,{})); box.append(button);
      }
      root.append(box);
    }
  }
  function renderProposals(state) {
    const root=$("#proposals"); root.replaceChildren();
    if (!(state.proposals || []).length) { root.textContent="No recovery proposal exists."; return; }
    for (const proposal of [...state.proposals].reverse()) {
      const box=document.createElement("article"); box.className="coord-proposal";
      const title=document.createElement("h3"); title.textContent=`${proposal.proposal_id} · ${proposal.state}`; box.append(title);
      const searchText=proposal.search_status === "OPTIMAL" ? "Feasible; optimality established" : proposal.search_status === "FEASIBLE" ? "Feasible candidate; optimality not established" : proposal.search_status === "INFEASIBLE" ? "No feasible recovery" : proposal.search_status === "SEARCH_EXHAUSTED" ? "Search limit reached; feasibility unknown" : `Search state: ${proposal.search_status || "not recorded"}`;
      line(box, proposal.search_status ? searchText : proposal.state === "PROPOSED" ? "A recovery proposal is saved for review. Search detail is not part of the saved event state." : view.searchSummary(undefined, proposal.state));
      line(box, proposal.expires_at_epoch ? `Approval deadline: ${new Date(proposal.expires_at_epoch*1000).toLocaleString()}` : "No persisted deadline");
      const valid=new Set(state.valid_approvals?.[proposal.proposal_id] || []);
      const waiting=new Set(state.approvals_requiring_reconsideration?.[proposal.proposal_id] || []);
      const summary=view.approvalSummary(proposal.requirements, [...valid]);
      const required=summary.required;
      const approved=proposal.state === "PROPOSED" ? summary.approved : (proposal.requirements || []).filter((item)=>(state.approvals?.[proposal.proposal_id] || []).includes(item.participant)).length;
      if (required) line(box, proposal.state === "PROPOSED" ? `Authorization: ${approved}/${required} required approvals currently valid.` : `${approved}/${required} participant decisions recorded as approvals for this historical proposal.`);
      if (proposal.state !== "PROPOSED") line(box, `This proposal is ${proposal.state.toLowerCase()} and cannot be activated.` , "coord-warning");
      const changedIds=new Set((proposal.changes || []).map((change)=>change.commitment_id));
      const acceptedById=new Map((state.accepted_plan.commitments || []).map((item)=>[item.commitment_id,item]));
      const observedAffected=new Set((state.incoming_disruptions || []).flatMap((item)=>item.affected_commitments || []));
      for (const change of proposal.changes || []) {
        line(box, `Accepted ${time(change.before_start)} → proposed ${time(change.after_start)} · ${change.commitment_id} · ${change.participant}`, "coord-change");
        const deps=(proposal.dependencies || []).find(([id])=>id===change.commitment_id)?.[1] || [];
        if (deps.length) line(box, `Supporting dependency: ${deps.join(", ")}`);
      }
      for (const item of state.accepted_plan.commitments || []) if (!changedIds.has(item.commitment_id)) {
        const isBlocked=(state.blocked_commitments || []).includes(item.commitment_id);
        const assumptionsChanged=observedAffected.has(item.commitment_id);
        line(box, `${item.commitment_id}: ${time(item.start)} · ${assumptionsChanged ? "commitment time unchanged, supporting conditions changed" : "unchanged in this proposal"}${isBlocked ? " · blocked until recovery activates" : " · accepted and unblocked"}`, assumptionsChanged ? "coord-warning" : "");
      }
      for (const blocked of state.blocked_commitments || []) if (!acceptedById.has(blocked)) line(box, `${blocked}: blocked pending a valid recovery`, "coord-warning");
      for (const req of proposal.requirements || []) {
        const names=(req.commitments || []).join(", ") || proposal.changes.filter((change)=>change.participant===req.participant).map((change)=>change.commitment_id).join(", ");
        const recorded=(state.approvals?.[proposal.proposal_id] || []).includes(req.participant);
        const currentValid=proposal.state === "PROPOSED" && valid.has(req.participant);
        const status=proposal.state === "PROPOSED" ? (currentValid ? "approval valid" : waiting.has(req.participant) ? "approval needs reconsideration" : "not approved") : (recorded ? "approval recorded" : "no approval recorded");
        line(box, `${req.participant} / ${names} / ${status}`, currentValid || (proposal.state !== "PROPOSED" && recorded) ? "coord-good" : "coord-warning");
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
      if (proposal.state === "PROPOSED" && required > 0 && approved === required) {
        const activate=document.createElement("button"); activate.className="button primary"; activate.textContent="Activate this approved replacement";
        activate.addEventListener("click",()=>mutate(`${path()}/proposals/${encodeURIComponent(proposal.proposal_id)}/activate`,{}));
        box.append(activate);
      } else if (proposal.state === "PROPOSED" && approved < required) {
        line(box, "Wait for every required participant to approve this version before activation.", "coord-warning");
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
  async function load(silent = false) {
    const id=eventId.value.trim(); if (!/^[A-Za-z0-9_-]{1,80}$/.test(id)) { say("Enter a valid event key."); return; }
    if (outcomeEvent && outcomeEvent !== id) recentOutcomes.length=0;
    outcomeEvent=id;
    if (refreshRunning) return false;
    refreshRunning = true;
    try { render(await api(`/events/${encodeURIComponent(id)}`)); if (!silent) { const feed=$("#conversation"), focus=feed.querySelector(".proposal.current,.current-outcome"); feed.scrollTop=focus ? focus.getBoundingClientRect().top-feed.getBoundingClientRect().top+feed.scrollTop : 0; say(`Event refreshed at revision ${current.revision}.`, "success"); } startRefresh(); return true; }
    catch(error) { say(error.message, "error"); return false; }
    finally { refreshRunning = false; }
  }
  async function mutate(url, body) {
    try { const result=await api(url,{method:"POST",headers:{"Idempotency-Key":key()},body:JSON.stringify(body)});
      const confirmedReport=result.disruption_status === "RECORDED" ? "Incoming report confirmed and recorded. " : "";
      const outcome=result.search_status ? `${confirmedReport}Search: ${result.search_status}. ${result.search_status === "OPTIMAL" ? "Feasible candidate; optimality established." : result.search_status === "FEASIBLE" ? "Feasible candidate; optimality is not established." : result.search_status === "INFEASIBLE" ? "No feasible recovery exists under the recorded constraints." : result.search_status === "SEARCH_EXHAUSTED" ? "Search limit reached; feasibility remains unknown." : "Search did not return a recognized outcome."}`
        : result.status === "INFEASIBLE" ? "No feasible recovery was found. The accepted plan remains unchanged; affected commitments stay blocked."
        : result.status === "SEARCH_EXHAUSTED" ? "Search limit reached. Feasibility is unknown and no proposal was created."
        : `Command result: ${result.status || "completed"}`;
      const refreshed=await load();
      const delivery=result.whatsapp_delivery;
      const deliveryNote=delivery && (delivery.failed || 0) > 0 ? " External notification was not confirmed. Participants can review the change in their signed-in event page." : "";
      if (result.status === "ACTIVATED") recentOutcomes.length=0;
      const refused=result.status === "REJECTED" || result.status === "INFEASIBLE" || result.status === "SEARCH_EXHAUSTED" || (delivery?.failed || 0)>0;
      if(refused){recentOutcomes.length=0;recentOutcomes.push({title:"Action needs attention",text:`${outcome}${result.reason ? ` ${result.reason}` : ""}${deliveryNote}`,refused:true});}
      if (current) renderConversation(current);
      say(refreshed ? `${outcome}${result.workflow_status ? ` · expiry workflow ${result.workflow_status}` : ""}.${deliveryNote}`
        : `${outcome}.${deliveryNote} The command response was received, but the current event could not be refreshed.`,
        refused || !refreshed ? "error" : "success");
      return result;
    } catch(error) {
      if (url.endsWith("/activate") && current) {
        recentOutcomes.push({title:"Activation refused",text:`${error.message} The accepted plan remains unchanged until a valid activation succeeds.`,refused:true});
        if(recentOutcomes.length>4) recentOutcomes.shift();
        await load(true);
      }
      say(error.message, "error"); return null;
    }
  }
  async function createEvent() {
    try { const definition=buildDefinition(); const id=$("#newEventId").value.trim();
      if (id && !/^[A-Za-z0-9_-]{1,80}$/.test(id)) throw new Error("Use letters, numbers, hyphens, or underscores for an optional event code.");
      const participants=definition.participants; delete definition.participants;
      const result=await api("/events",{method:"POST",headers:{"Idempotency-Key":key()},body:JSON.stringify(Object.assign({event:definition,participants},id?{event_id:id}:{}))});
      eventId.value=result.event_id; localStorage.setItem("pursuit.coord.lastEvent",result.event_id); say("Your event is ready. Loading the accepted plan.", "success"); await load();
    } catch(error) { say(`Event creation failed: ${error.message}`, "error"); }
  }
  async function createInvitation(participant){
    try{
      const result=await api(path()+"/invitations",{method:"POST",headers:{"Idempotency-Key":key()},
        body:JSON.stringify({participant,expires_in_seconds:86400})});
      recentInvitationUrls.set(participant,result.invitation_url);if(current)renderConversation(current);
    }catch(error){say("Could not create invitation: "+error.message,"error");}
  }

  function setupMessage(text,kind="system"){
    const node=document.createElement("article");node.className="chat-message "+kind;
    const p=document.createElement("p");p.className="chat-copy";p.textContent=text;node.append(p);
    $("#setupMessages").append(node);
  }
  function startSetup(){
    if(!accessToken)return;
    $("#eventSetup").hidden=false;$(".coord-chat").hidden=true;
    $("#setupMessages").hidden=false;$("#setupReply").hidden=false;$("#setupRestart").hidden=false;
    $("#eventSetup header p").textContent="I'll ask about one commitment at a time. Nothing is saved until you review and create it.";
    $("#setupMessages").replaceChildren();$("#setupReview").replaceChildren();
    setupWizard=window.PursuitEventSetup.createEventSetup(async definition=>{
      try{
        const result=await api("/events",{method:"POST",headers:{"Idempotency-Key":key()},body:JSON.stringify(definition)});
        eventId.value=result.event_id;localStorage.setItem("pursuit.coord.lastEvent",result.event_id);
        $("#eventSetup").hidden=true;$(".coord-chat").hidden=false;
        say("Your event is created. Loading its accepted commitments.","success");await load();
      }catch(error){setupMessage("The event was not created: "+error.message,"refusal");}
    });
    setupMessage("What should we call your event?");
  }
  function renderSetupReview(review){
    const root=$("#setupReview");root.replaceChildren();
    const title=document.createElement("h3");title.textContent=review.name;root.append(title);
    const list=document.createElement("div");list.className="setup-review-list";
    review.activities.forEach((activity,index)=>{
      const card=document.createElement("article");card.className="setup-review-item";
      const heading=document.createElement("h4");heading.textContent=activity.name;card.append(heading);
      line(card,`${view.humanize(review.participants[activity.name])} · ${time(activity.start)} · ${activity.duration} minutes`);
      line(card,`Available ${time(activity.window[0])} to ${time(activity.window[1])}${activity.change_prohibited ? " · fixed commitment" : ""}`);
      if(activity.deps?.length)line(card,`After ${activity.deps.map(view.humanize).join(", ")}`);
      if(activity.resources?.length)line(card,`Needs ${activity.resources.map(view.humanize).join(", ")}`);
      const edit=document.createElement("button");edit.type="button";edit.className="button secondary";edit.textContent="Edit commitment";card.append(edit);
      edit.addEventListener("click",()=>{
        if(card.querySelector("form"))return;
        const form=document.createElement("form");form.className="setup-edit-form";
        const fields=[["Commitment name","text",activity.name],["Person or vendor","text",review.participants[activity.name]],["Start time","time",new Date(0,0,0,Math.floor(activity.start/60),activity.start%60).toTimeString().slice(0,5)],["Duration in minutes","number",activity.duration],["Earliest allowed time","time",new Date(0,0,0,Math.floor(activity.window[0]/60),activity.window[0]%60).toTimeString().slice(0,5)],["Latest finish","time",new Date(0,0,0,Math.floor(activity.window[1]/60),activity.window[1]%60).toTimeString().slice(0,5)]];
        const inputs={};for(const [labelText,type,value] of fields){const label=document.createElement("label");label.textContent=labelText;const input=document.createElement("input");input.type=type;input.value=value;if(type==="number"){input.min="1";input.max="720";input.step="1";}label.append(input);form.append(label);inputs[labelText]=input;}
        const fixedLabel=document.createElement("label"),fixed=document.createElement("input");fixed.type="checkbox";fixed.checked=Boolean(activity.change_prohibited);fixedLabel.append(fixed," Keep this commitment fixed");form.append(fixedLabel);
        const error=document.createElement("p");error.className="coord-status error";error.setAttribute("role","status");form.append(error);
        const save=document.createElement("button");save.type="submit";save.className="button primary";save.textContent="Save this change";form.append(save);
        form.addEventListener("submit",event=>{event.preventDefault();try{const start=minuteValue(inputs["Start time"].value),earliest=minuteValue(inputs["Earliest allowed time"].value),latest=minuteValue(inputs["Latest finish"].value);if([start,earliest,latest].some(value=>value===null))throw new Error("Enter a valid time for the schedule and its allowed window.");const updated=setupWizard.updateActivity(index,{name:inputs["Commitment name"].value,participant:inputs["Person or vendor"].value,start,duration:Number(inputs["Duration in minutes"].value),window:[earliest,latest],change_prohibited:fixed.checked});renderSetupReview(updated);}catch(failure){error.textContent=failure.message;}});
        card.append(form);
      });
      list.append(card);
    });
    root.append(list);
    const create=document.createElement("button");create.type="button";create.className="button primary";create.textContent="Create this event";create.addEventListener("click",()=>setupWizard.confirm());root.append(create);
  }
  function setupReply(event){
    event.preventDefault();const input=$("#setupText"),value=input.value.trim();if(!setupWizard||!value)return;
    $("#setupMessages").querySelectorAll(".setup-quick-replies").forEach(node=>node.remove());
    setupMessage(value,"user");input.value="";
    const response=setupWizard.submit(value);
    if(response.kind==="review"){
      setupMessage("Review the people, times and allowed changes. Nothing is saved until you create the event.");
      $("#eventSetup header p").textContent="Review each commitment. Edit any detail before you create the event.";
      $("#setupMessages").hidden=true;$("#setupReply").hidden=true;renderSetupReview(response);
      return;
    }
    setupMessage(response.text);
    const replies={
      more:[["Add a commitment","yes"],["Review event","no"]],
      dependency:[["No dependency","no dependency"]],
      resource:[["No shared resource","none"]],
      window:[["Keep this commitment fixed","fixed"]]
    }[setupWizard.step] || [];
    if(replies.length){
      const choices=document.createElement("div");choices.className="setup-quick-replies";
      for(const [label,value] of replies){const button=document.createElement("button");button.type="button";button.className="button secondary";button.textContent=label;button.addEventListener("click",()=>{const input=$("#setupText");input.value=value;$("#setupReply").requestSubmit();});choices.append(button);}
      $("#setupMessages").append(choices);
    }
  }
  async function assign() {
    const subject=$("#subject").value.trim(), participant=$("#participantLabel").value;
    const whatsapp_number=$("#whatsappNumber").value.trim();
    if (!subject || !participant) { say("Provide the verified Cognito subject and an assigned participant label."); return; }
    await mutate(`${path()}/members`,{subject,role:"PARTICIPANT",participant,...(whatsapp_number ? {whatsapp_number} : {})});
  }
  async function disrupt() {
    const kind=$("#kind").value, name=$("#activity").value;
    const start=minuteValue($("#start").value), end=minuteValue($("#end").value);
    if (start===null || (kind!=="observed_start" && (end===null || start>=end))) { say("Enter a valid 24-hour time range before recording this observed change.", "error"); return; }
    const activities=new Map((current.event.activities || []).map((item)=>[item.name,item]));
    const id=`observation-${crypto.randomUUID()}`; let disruption;
    if (kind === "observed_start") {
      disruption={disruption_id:id,assumption:`observed:${name}`,version:(current.assumptions?.[`observed:${name}`]||0)+1,
        affected_commitments:closure([name]),actual_start:start,commitment_id:name};
    } else if (kind === "activity_window") {
      disruption={disruption_id:id,assumption:`window:${name}`,version:(current.assumptions?.[`window:${name}`]||0)+1,
        affected_commitments:closure([name]),window_updates:[[name,start,end]]};
    } else {
      const resource=$("#resource").value;
      const seeds=[...activities.values()].filter((item)=>(item.resources||[]).includes(resource)||(item.alternatives||[]).includes(resource)).map((item)=>item.name);
      const windows=(current.event.resource_windows || []).filter((row)=>row[0]!==resource).map((row)=>row);
      windows.push([resource,start,end]);
      disruption={disruption_id:id,assumption:`resource:${resource}`,version:(current.assumptions?.[`resource:${resource}`]||0)+1,
        affected_commitments:closure(seeds),resource_windows:windows};
    }
    await mutate(`${path()}/disruptions`,{disruption,expected_revision:current.revision});
  }
  function showDraftNotice(message) {
    const root=$("#coordinatorDraft"); root.replaceChildren();
    const card=document.createElement("article"); card.className="message-draft";
    const text=document.createElement("p"); text.textContent=message; card.append(text); root.append(card);
  }
  function summarizeDraft(draft) {
    const data=draft.disruption;
    if (Number.isInteger(data.actual_start)) return `${draft.target} reported start: ${time(data.actual_start)}.`;
    if (data.window_updates?.length) return data.window_updates.map(([name,start,end])=>`${name} availability: ${time(start)} to ${time(end)}.`).join(" ");
    const resource=(data.assumption||"").replace(/^resource:/,"");
    const window=(data.resource_windows||[]).find(([name])=>name===resource);
    return window ? `${resource} availability: ${time(window[1])} to ${time(window[2])}.` : "Availability change.";
  }
  async function previewCoordinatorMessage(event) {
    event.preventDefault();
    const message=$("#coordinatorText").value.trim();
    pendingTextDraft=null;
    if(!message){showDraftNotice("Describe one observed change first.");return;}
    try {
      const result=await api(`${path()}/disruption-drafts/preview`,{method:"POST",body:JSON.stringify({message})});
      const root=$("#coordinatorDraft"); root.replaceChildren();
      const card=document.createElement("article"); card.className="message-draft";
      const quote=document.createElement("p"); quote.textContent=`You wrote: “${message}”`; card.append(quote);
      const summary=document.createElement("p"); summary.textContent=result.decision==="DRAFT" ? summarizeDraft(result) : result.reason; card.append(summary);
      const certainty=document.createElement("p"); certainty.className="message-certainty";
      certainty.textContent=result.certainty==="ESTIMATE" ? "Estimate only · nothing was recorded. Confirm the actual time when known." : result.decision==="DRAFT" ? "Reported change · not yet part of event state." : "Needs clarification · nothing was recorded."; card.append(certainty);
      if(result.decision==="DRAFT") {
        pendingTextDraft={message,revision:result.based_on_revision,disruption:result.disruption,target:result.target};
        const actions=document.createElement("div");actions.className="message-draft-actions";
        const confirm=document.createElement("button");confirm.type="button";confirm.className="button primary";confirm.textContent="Confirm and record observed change";
        confirm.addEventListener("click",confirmCoordinatorDraft); actions.append(confirm); card.append(actions);
      }
      root.append(card);
    } catch(error){ showDraftNotice(`Could not review this report: ${error.message}`); }
  }
  async function confirmCoordinatorDraft() {
    const draft=pendingTextDraft;if(!draft)return;
    try {
      const latest=await api(path());
      if(latest.revision!==draft.revision){pendingTextDraft=null;render(latest);showDraftNotice("Event changed since review. Read the updated thread and review this message again.");return;}
      const disruption={...draft.disruption,disruption_id:`observation-${crypto.randomUUID()}`};
      const result=await mutate(`${path()}/disruptions`,{disruption,expected_revision:draft.revision});
      if(result?.status==="RECORDED"){$("#coordinatorText").value="";pendingTextDraft=null;$("#coordinatorDraft").replaceChildren();}
    }catch(error){showDraftNotice(`The report was not recorded: ${error.message}`);}
  }
  function switchDisruptionForm() {
    const resource=$("#kind").value==="resource_window";
    $("#activityWrap").hidden=resource; $("#resourceWrap").hidden=!resource;
    $("#endWrap").hidden=$("#kind").value==="observed_start";
  }
  function logout() {
    accessToken=null; accessExpiresAt=0; current=null; stopRefresh(); $("#conversation").replaceChildren(); $(".coord-chat").hidden=true; $("#login").hidden=false; $("#logout").hidden=true; $("#load").disabled=true;
    $("#eventSetup").hidden=true; $("#setupMessages").replaceChildren(); $("#setupReview").replaceChildren(); setupWizard=null; recentInvitationUrls.clear();
    $("#coordinatorText").disabled=true; $("#coordinatorReview").disabled=true;
    const url=new URL("/logout",config.cognitoDomain); url.search=new URLSearchParams({client_id:config.clientId,logout_uri:config.logoutUris?.coordinator || callback()}); location.assign(url);
  }
  $("#login").addEventListener("click",()=>signIn().catch((error)=>say(error.message)));
  $("#signup").addEventListener("click",()=>signIn(true).catch((error)=>say(error.message)));
  $("#setupReply").addEventListener("submit",setupReply);
  $("#setupRestart").addEventListener("click",startSetup);
  $("#logout").addEventListener("click",logout); $("#load").addEventListener("click",load);
  $("#create").addEventListener("click",createEvent); $("#assign").addEventListener("click",assign);
  $("#example").addEventListener("click",()=>{try { loadWeddingExample(); } catch(error) { say(error.message,"error"); }});
  $("#addActivity").addEventListener("click",()=>addActivityRow());
  $("#addResource").addEventListener("click",()=>addResourceRow());
  $("#importJson").addEventListener("click",()=>{try { loadDefinition(JSON.parse($("#advancedDefinition").value)); say("JSON loaded into the editable form. Review it before creating the event.","success"); } catch(error) { say(`Import failed: ${error.message}`,"error"); }});
  $("#eventName").addEventListener("input",updatePreview);
  $("#disrupt").addEventListener("click",disrupt);
  $("#propose").addEventListener("click",()=>mutate(`${path()}/proposals`,{proposal_id:`recovery-${crypto.randomUUID()}`,search_bound:40000,approval_ttl_seconds:Number($("#ttl").value)}));
  $("#kind").addEventListener("change",switchDisruptionForm);
  $("#coordinatorMessage").addEventListener("submit",previewCoordinatorMessage);
  $("#coordinatorText").addEventListener("input",()=>{if(pendingTextDraft){pendingTextDraft=null;$("#coordinatorDraft").replaceChildren();}});
  document.addEventListener("visibilitychange",()=>{if(document.hidden) stopRefresh(); else if(accessToken&&current) { load(true); startRefresh(); }});
  addActivityRow();
  if(!eventId.value) eventId.value=localStorage.getItem("pursuit.coord.lastEvent")||"";
  switchDisruptionForm();
  if (!configured) { $("#login").disabled=true; say("Cognito is not configured. Install the deployment-generated public auth-config.js."); return; }
  finishLogin().catch((error)=>say(error.message));
})();
