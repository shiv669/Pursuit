(() => {
  const $ = (selector) => document.querySelector(selector);
  const momentNames = {start:"Accepted plan",arrival:"Shuttle delay",propose_first:"First recovery",approve:"Participant approval",photography_window:"Changed availability",propose_second:"Revised recovery",activate_old:"Superseded proposal refused",impossible:"Protected plan refused",compare:"Policy comparison"};
  const activityNames = {arrival:"Shuttle arrival",photos:"Wedding portraits",ceremony:"Ceremony",catering:"Catering service",speeches:"Speeches",teardown:"Venue close"};
  const assumptionNames = {"window:photos":"photography availability","observed:arrival":"actual shuttle arrival","resource:photographer":"photographer resource availability"};
  const clock = (minute) => `${String(Math.floor(minute / 60) % 24).padStart(2,"0")}:${String(minute % 60).padStart(2,"0")}`;
  const safe = (value) => String(value).replace(/[&<>"']/g,(ch)=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[ch]));
  let evidence = null, index = 0;
  function titleFor(row) { return row.action === "approve" ? `${row.participant} makes a decision` : momentNames[row.action] || row.action.replaceAll("_"," "); }
  function statusText(outcome, proposal) {
    if (outcome.search_status === "FEASIBLE") return "FEASIBLE · A valid candidate was found; the search did not prove it optimal.";
    if (outcome.search_status === "OPTIMAL") return "OPTIMAL · The search established the lowest-cost feasible candidate.";
    if (outcome.status === "INFEASIBLE") return "INFEASIBLE · The protected commitments and hard constraints leave no valid recovery.";
    if (outcome.status === "SEARCH_EXHAUSTED") return "SEARCH EXHAUSTED · The search budget ended; infeasibility was not proven.";
    if (outcome.status === "REJECTED") return `REFUSED · ${outcome.reason || "The current requirements were not met."}`;
    if (outcome.status === "ACTIVATED") return `ACTIVATED · Accepted plan is now version ${outcome.plan_version}.`;
    if (proposal?.state === "SUPERSEDED") return "SUPERSEDED · This earlier proposal cannot be activated.";
    return `${outcome.status || "RECORDED"}${outcome.reason ? ` · ${outcome.reason}` : ""}`;
  }
  function planRows(state, proposal) {
    const accepted = state?.accepted_plan;
    const blocked = new Set(state?.blocked_commitments || []);
    const acts = new Map((state?.event?.activities || []).map((activity) => [activity.name, activity]));
    const changed = new Set(proposal?.changes?.map((change) => change.commitment_id) || []);
    $("#planVersion").textContent = accepted ? `v${accepted.version}` : "No accepted plan";
    $("#recordedTimeline").innerHTML = accepted ? accepted.commitments.slice().sort((a,b)=>a.start-b.start).map((item) => {
      const protectedState = ["STARTED","IRREVERSIBLE","COMPLETED"].includes(item.state) || acts.get(item.commitment_id)?.change_prohibited;
      const stateLabel = blocked.has(item.commitment_id) ? "Blocked" : protectedState ? "Protected" : changed.has(item.commitment_id) ? "Change proposed" : "Unchanged";
      const cls = blocked.has(item.commitment_id) ? "blocked" : protectedState ? "protected" : changed.has(item.commitment_id) ? "changed" : "";
      return `<li class="plan-row ${cls}"><time>${clock(item.start)}</time><span>${safe(activityNames[item.commitment_id] || item.commitment_id)}<small>${safe(item.participant || "")}</small></span><span class="state-word">${stateLabel}</span></li>`;
    }).join("") : "";
  }
  function changeRows(proposal, current) {
    const host = $("#recordedChanges");
    if (!proposal || !proposal.changes?.length) { host.innerHTML = ""; return; }
    const historical = proposal.state === "SUPERSEDED";
    const stateLabel = historical ? "Superseded history" : proposal.state === "ACTIVE" ? "Activated replacement" : "Current proposal";
    host.innerHTML = `<p class="proposal-label" data-proposal-state="${safe(proposal.state)}" data-proposal-id="${safe(proposal.proposal_id)}"><span>${historical ? "Historical proposal · not executable" : stateLabel}</span><span>Generation ${proposal.generation}</span></p>` + proposal.changes.map((change) =>
      `<div class="change-row"><div class="change-side"><span class="change-label">Accepted · ${safe(activityNames[change.commitment_id] || change.commitment_id)}</span>${clock(change.before_start)}</div><div class="change-side proposed"><span class="change-label">${stateLabel} · ${safe(change.participant)}</span>${clock(change.after_start)}</div></div>`).join("");
  }
  function approvals(view, proposal) {
    const host = $("#recordedApprovals");
    if (!proposal?.requirements?.length) { host.innerHTML = "<li>No participant decision is attached to this step.</li>"; return; }
    host.innerHTML = view.approvals.map((item) => {
      const status = {VALID:"Approval remains valid",RECONSIDER:"Fresh approval required",AWAITING:"Awaiting approval",RECORDED:"Decision recorded",APPROVED_RETAINED:"Approved · retained",APPROVED_RENEWED:"Approved · renewed",HISTORICAL_APPROVAL:"Earlier approval · superseded",SUPERSEDED:"Proposal superseded",APPROVAL_RECORD_MISSING:"Approval record unavailable"}[item.status] || item.status;
      const cls = item.status.includes("RECONSIDER") || item.status.includes("MISSING") || item.status === "SUPERSEDED" ? "invalid" : item.status.includes("AWAITING") ? "awaiting" : "";
      const causes = item.changedAssumptions.map(([key,version]) => `Supporting assumption changed: ${safe(assumptionNames[key] || `Unmapped assumption ${key}`)} (now v${version}).`).join(" ");
      return `<li class="approval-row" data-participant="${safe(item.participant)}" data-approval-status="${safe(item.status)}"><b>${safe(item.participant)}</b><span class="approval-status ${cls}">${safe(status)}</span>${causes ? `<span class="cause">${causes}</span>` : ""}</li>`;
    }).join("");
  }
  function history(state, selected) {
    const list = (state?.proposals || []).slice().sort((a,b)=>a.generation-b.generation);
    $("#proposalHistory").textContent = list.length ? `Proposal history: ${list.map((proposal)=>`generation ${proposal.generation} ${proposal.state}${proposal.proposal_id === selected?.proposal_id ? " (shown)" : ""}`).join(" · ")}` : "No recovery proposal exists yet.";
  }
  function draw() {
    const row = evidence.steps[index], state = row.state, trace = evidence.steps.slice(0,index+1).map((item)=>({step:item.action,outcome:item.outcome}));
    const view = window.PursuitJudgeState.buildPresentation(state, trace);
    const proposal = view.latest;
    $("#stepCounter").textContent = `Recorded moment ${index+1} of ${evidence.steps.length} · synthetic event`;
    $("#stepLabel").textContent = `RECORDED MOMENT ${String(index+1).padStart(2,"0")}`;
    $("#stepTitle").textContent = titleFor(row);
    $("#stepOutcome").textContent = statusText(row.outcome || {}, proposal);
    $("#stepOutcome").dataset.status = row.outcome?.status || proposal?.state || "RECORDED";
    $("#acceptedTitle").textContent = row.outcome?.status === "ACTIVATED" ? "Accepted replacement" : "Currently accepted plan";
    planRows(state, proposal);
    changeRows(proposal, state);
    approvals(view, proposal);
    history(state, proposal);
    $("#previous").disabled = index === 0;
    $("#next").disabled = index === evidence.steps.length-1;
    for (const button of document.querySelectorAll("#journey button")) {
      button.setAttribute("aria-current", Number(button.dataset.step) === index ? "step" : "false");
    }
  }
  function drawBenchmark() {
    const labels = {whole:"Whole-plan approval",commitment:"Commitment-content approval",participant:"Pursuit dependency-scoped approval"};
    const items = Object.entries(evidence.comparison);
    $("#policyResults").innerHTML = items.map(([key,value]) => `<div class="comparison-row" data-policy="${safe(key)}"><strong>${safe(labels[key] || key)}</strong><span data-field="initial_requests" data-value="${value.initial_requests}">Initial ${value.initial_requests}</span><span data-field="additional_requests" data-value="${value.additional_requests}">Additional ${value.additional_requests}</span><span data-field="retained" data-value="${value.retained}">Retained ${value.retained}</span><span data-field="invalid_retained_approvals" data-value="${value.invalid_retained_approvals}">Stale kept ${value.invalid_retained_approvals}</span><span data-field="hard_constraint_violations" data-value="${value.hard_constraint_violations}">Violations ${value.hard_constraint_violations}</span><span data-field="activation" data-value="${safe(value.activation)}">${safe(value.activation)}</span></div>`).join("");
    const whole = evidence.comparison.whole, pursuit = evidence.comparison.participant;
    const reduction = whole.additional_requests ? Math.round((whole.additional_requests-pursuit.additional_requests)/whole.additional_requests*100) : null;
    $("#requestReduction").textContent = reduction === null ? "No request reduction can be calculated for this comparison." : `${reduction}% fewer additional approval requests than the whole-plan baseline in this synthetic case.`;
    const sweep = evidence.affected_participant_sweep;
    const total = evidence.comparison.whole.initial_requests;
    $("#sweepResults").innerHTML = Object.keys(sweep).sort((a,b)=>Number(a)-Number(b)).map((count)=>{
      const scenario = sweep[count];
    return `<p class="sweep-case" data-affected="${count}"><b>${count} of ${total} affected:</b><span data-policy="whole" data-value="${scenario.whole.additional_approval_requests}">whole plan ${scenario.whole.additional_approval_requests} additional</span><span data-policy="commitment" data-value="${scenario.commitment.additional_approval_requests}">content-only ${scenario.commitment.additional_approval_requests} additional</span><span data-policy="participant" data-value="${scenario.participant.additional_approval_requests}">dependency-scoped ${scenario.participant.additional_approval_requests} additional</span></p>`;
    }).join("");
  }
  function journeyButtons() {
    const locate = (test) => evidence.steps.findIndex(test);
    const choices = [
      locate((row)=>row.action==="start"), locate((row)=>row.action==="arrival"),
      locate((row)=>row.action==="propose_first"), locate((row)=>row.action==="approve"),
      locate((row)=>row.action==="photography_window"), locate((row)=>row.action==="propose_second"),
      locate((row)=>row.action==="activate_old"),
      locate((row)=>row.action==="activate_current" && row.outcome?.status==="REJECTED"),
      locate((row)=>row.action==="approve" && row.participant==="photographer" && row.state?.proposals?.some((proposal)=>proposal.generation>1)),
      locate((row)=>row.action==="activate_current" && row.outcome?.status==="ACTIVATED"),
      locate((row)=>row.action==="impossible"), locate((row)=>row.action==="compare")
    ].filter((step,index,array)=>step>=0 && array.indexOf(step)===index);
    const label = (step) => {
      const row=evidence.steps[step];
      if(row.action==="activate_current") return row.outcome?.status==="ACTIVATED" ? "Replacement activated" : "Premature activation refused";
      if(row.action==="approve" && row.participant==="photographer" && row.state?.proposals?.some((proposal)=>proposal.generation>1)) return "Photographer renews approval";
      return momentNames[row.action] || titleFor(row);
    };
    $("#journey").innerHTML = choices.map((step)=>`<button type="button" data-step="${step}">${safe(label(step))}</button>`).join("");
    $("#journey").addEventListener("click",(event)=>{const button=event.target.closest("button[data-step]");if(button){index=Number(button.dataset.step);draw();}});
  }
  async function load() {
    const state = $("#recordingStatus");
    try {
      const {response,data} = await window.PursuitHttp.requestJson("/judge-evidence.json",{cache:"no-store"});
      if (!response.ok) throw new Error(`Evidence file returned HTTP ${response.status}.`);
      if (data.recording_type!=="REAL_ENGINE_SYNTHETIC_EXECUTION" || data.execution_mode!=="LOCAL_SYNTHETIC" || !Array.isArray(data.steps) || !data.comparison || !data.affected_participant_sweep) throw new Error("Recorded evidence schema or provenance is invalid.");
      evidence=data; state.classList.remove("error"); $("#retryEvidence").hidden=true; state.textContent=`Recorded engine output · ${evidence.steps.length} steps · not live AWS`;
      journeyButtons(); drawBenchmark(); draw();
    } catch(error) { state.textContent=`Recorded evidence unavailable: ${error.message}`; state.classList.add("error"); $("#retryEvidence").hidden=false; }
  }
  $("#retryEvidence").addEventListener("click",()=>{ $("#retryEvidence").hidden=true; load(); });
  $("#restart").addEventListener("click",()=>{if(evidence){index=0;draw();}});
  $("#previous").addEventListener("click",()=>{if(index>0){index--;draw();}});
  $("#next").addEventListener("click",()=>{if(evidence&&index<evidence.steps.length-1){index++;draw();}});
  load();
})();
