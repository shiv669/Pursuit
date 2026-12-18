(() => {
  const config = window.PURSUIT_AUTH_CONFIG;
  const view = window.PursuitPresentation;
  const $ = (selector) => document.querySelector(selector);
  const status = $("#status");
  const eventId = $("#eventId");
  let accessToken = null;
  let accessExpiresAt = 0;
  let current = null;
  const say = (message, kind = "") => { status.textContent = message; status.className = `coord-status ${kind}`.trim(); };
  const encode = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const random = (size) => encode(crypto.getRandomValues(new Uint8Array(size)));
  const callback = () => config?.redirectUris?.coordinator;
  const configured = config && /^https:\/\//.test(config.apiBaseUrl) && /^https:\/\//.test(config.cognitoDomain)
    && config.clientId && !config.clientId.startsWith("REPLACE") && config.userPoolId && !config.userPoolId.includes("REPLACE")
    && config.issuer && !config.issuer.includes("REPLACE") && /^https:\/\//.test(config.redirectUris?.coordinator || "");

  function clearSession(message) {
    accessToken = null; accessExpiresAt = 0;
    sessionStorage.setItem("pursuit.coord.event", eventId.value.trim());
    $("#login").hidden = false; $("#logout").hidden = true; $("#load").disabled = true;
    say(`${message} Sign in again to continue. Your event key is retained in this tab.`, "error");
  }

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
    accessToken = token.access_token; accessExpiresAt = Date.now() + Math.max(0, Number(token.expires_in || 0) - 30) * 1000;
    eventId.value = sessionStorage.getItem("pursuit.coord.event") || eventId.value;
    sessionStorage.removeItem("pursuit.coord.event"); $("#login").hidden = true; $("#logout").hidden = false;
    $("#load").disabled = false; say("Signed in. Coordinator group and event membership are verified by the service.");
  }

  async function api(path, options = {}) {
    if (!accessToken) throw new Error("Sign in before making a coordinator request.");
    if (view.expired(accessExpiresAt)) { clearSession("Your sign-in session expired."); throw new Error("Your sign-in session expired. Sign in again."); }
    const response = await fetch(new URL(path, config.apiBaseUrl), { ...options,
      headers:{Authorization:`Bearer ${accessToken}`, ...(options.body ? {"content-type":"application/json"}:{}), ...(options.headers || {})}});
    let body; try { body = await response.json(); } catch { body = {error:"Invalid API response."}; }
    if (!response.ok) {
      const message = view.failureMessage(response.status, body, response.headers.get("x-amzn-requestid"));
      if (response.status === 401) clearSession(message);
      throw new Error(message);
    }
    return body;
  }
  const key = () => crypto.randomUUID();
  const path = () => `/events/${encodeURIComponent(eventId.value.trim())}`;
  const time = (minutes) => `${String(Math.floor(minutes/60)).padStart(2,"0")}:${String(minutes%60).padStart(2,"0")}`;
  const minuteValue = (value) => { const match = /^(\d{2}):(\d{2})$/.exec(value || ""); if (!match || Number(match[1])>23 || Number(match[2])>59) return null; return Number(match[1])*60 + Number(match[2]); };
  const line = (parent, text, cls = "") => { const node = document.createElement("p"); node.textContent = text; if (cls) node.className = cls; parent.append(node); return node; };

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
    const activity = $("#activity"); activity.replaceChildren();
    for (const row of current.event.activities) { const opt=document.createElement("option"); opt.value=row.name; opt.textContent=row.name; activity.append(opt); }
    const resources = [...new Set((current.event.resource_windows || []).map((row) => row[0]))];
    const resource = $("#resource"); resource.replaceChildren();
    for (const name of resources) { const opt=document.createElement("option"); opt.value=name; opt.textContent=name; resource.append(opt); }
    const labels = [...new Set(Object.values(current.participants || {}))];
    const select = $("#participantLabel"); select.replaceChildren();
    for (const name of labels) { const opt=document.createElement("option"); opt.value=name; opt.textContent=name; select.append(opt); }
    select.disabled = labels.length === 0;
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
      const searchText=proposal.search_status === "OPTIMAL" ? "Feasible; optimality established" : proposal.search_status === "FEASIBLE" ? "Feasible candidate; optimality not established" : proposal.search_status === "INFEASIBLE" ? "No feasible recovery" : proposal.search_status === "SEARCH_EXHAUSTED" ? "Search limit reached; feasibility unknown" : `Search state: ${proposal.search_status || "not recorded"}`;
      line(box, `${searchText} · expiry workflow: ${proposal.workflow_status || "not recorded"}`);
      line(box, proposal.expires_at_epoch ? `Approval deadline: ${new Date(proposal.expires_at_epoch*1000).toLocaleString()}` : "No persisted deadline");
      const valid=new Set(state.valid_approvals?.[proposal.proposal_id] || []);
      const waiting=new Set(state.approvals_requiring_reconsideration?.[proposal.proposal_id] || []);
      const summary=view.approvalSummary(proposal.requirements, [...valid]);
      const required=summary.required, approved=summary.approved;
      if (required) line(box, `Authorization: ${approved}/${required} required approvals valid. A feasible candidate is not executable until approval and activation succeed.`);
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
        if (approved < required) line(box, "Activation will be refused until every required participant has approved the current proposal.", "coord-warning");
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
    try { render(await api(`/events/${encodeURIComponent(id)}`)); return true; }
    catch(error) { say(error.message, "error"); return false; }
  }
  async function mutate(url, body) {
    try { const result=await api(url,{method:"POST",headers:{"Idempotency-Key":key()},body:JSON.stringify(body)});
      const outcome=result.search_status ? `Search: ${result.search_status}. ${result.search_status === "OPTIMAL" ? "Feasible candidate; optimality established." : result.search_status === "FEASIBLE" ? "Feasible candidate; optimality is not established." : "No feasible candidate was established."}`
        : result.status === "INFEASIBLE" ? "No feasible recovery was found. The accepted plan remains unchanged; affected commitments stay blocked."
        : result.status === "SEARCH_EXHAUSTED" ? "Search limit reached. Feasibility is unknown and no proposal was created."
        : `Command result: ${result.status || "completed"}`;
      const refreshed=await load();
      const refused=result.status === "REJECTED" || result.status === "INFEASIBLE" || result.status === "SEARCH_EXHAUSTED";
      say(refreshed ? `${outcome}${result.workflow_status ? ` · expiry workflow ${result.workflow_status}` : ""}.`
        : `${outcome}. The command response was received, but the current event could not be refreshed.`,
        refused || !refreshed ? "error" : "success");
      return result;
    } catch(error) { say(error.message, "error"); return null; }
  }
  async function createEvent() {
    try { const definition=buildDefinition(); const id=$("#newEventId").value.trim();
      if (!/^[A-Za-z0-9_-]{1,80}$/.test(id)) throw new Error("Use a unique event key with letters, numbers, hyphens, or underscores.");
      const participants=definition.participants; delete definition.participants;
      const result=await api("/events",{method:"POST",headers:{"Idempotency-Key":key()},body:JSON.stringify({event_id:id,event:definition,participants})});
      eventId.value=id; say(`Event created: ${result.status}. Loading its accepted plan.`, "success"); await load();
    } catch(error) { say(`Event creation failed: ${error.message}`, "error"); }
  }
  async function assign() {
    const subject=$("#subject").value.trim(), participant=$("#participantLabel").value;
    if (!subject || !participant) { say("Provide the verified Cognito subject and an assigned participant label."); return; }
    await mutate(`${path()}/members`,{subject,role:"PARTICIPANT",participant});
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
    await mutate(`${path()}/disruptions`,{disruption});
  }
  function switchDisruptionForm() {
    const resource=$("#kind").value==="resource_window";
    $("#activityWrap").hidden=resource; $("#resourceWrap").hidden=!resource;
    $("#endWrap").hidden=$("#kind").value==="observed_start";
  }
  function logout() {
    accessToken=null; accessExpiresAt=0; current=null; $("#login").hidden=false; $("#logout").hidden=true; $("#load").disabled=true;
    const url=new URL("/logout",config.cognitoDomain); url.search=new URLSearchParams({client_id:config.clientId,logout_uri:config.logoutUris?.coordinator || callback()}); location.assign(url);
  }
  $("#login").addEventListener("click",()=>signIn().catch((error)=>say(error.message)));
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
  addActivityRow();
  switchDisruptionForm();
  if (!configured) { $("#login").disabled=true; say("Cognito is not configured. Install the deployment-generated public auth-config.js."); return; }
  finishLogin().catch((error)=>say(error.message));
})();
