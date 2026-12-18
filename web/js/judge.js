(() => {
  const $ = (selector) => document.querySelector(selector);
  const notice = $("#notice");
  const time = (minutes) => `${String(Math.floor(minutes / 60) % 24).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
  const label = (value) => ({arrival:"Shuttle arrival",photos:"Photography",ceremony:"Ceremony",catering:"Catering",speeches:"Speeches",teardown:"Venue teardown"})[value] || value;
  async function request(path, body) {
    const response = await fetch(path, body ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }
  function showResult(data) {
    const result = data.outcome || {};
    const successful = ["CREATED","RECORDED","PROPOSED","APPROVED","ACTIVATED","RESET","COMPUTED"].includes(result.status);
    notice.className = successful ? "good" : "bad";
    notice.textContent = result.status === "REJECTED" ? `Refused: ${result.reason || "the current requirements are not met"}` :
      result.status === "INFEASIBLE" ? "Recovery refused: no valid plan satisfies the protected commitments and event constraints." :
      result.status === "ACTIVATED" ? `Replacement activated. Accepted plan is now version ${result.plan_version}.` :
      result.status ? `Engine result: ${result.status}${result.search_status ? ` · search ${result.search_status}` : ""}${result.reason ? ` · ${result.reason}` : ""}` : "Ready.";
    render(data);
  }
  function renderComparison(results) {
    if (!results) return;
    $("#comparison").classList.remove("hidden");
    $("#comparisonRows").innerHTML = Object.entries(results).map(([policy,row]) =>
      `<div class="comparison-row"><b>${policy === "whole" ? "Whole plan" : policy === "commitment" ? "Commitment content only" : "Pursuit dependency scoped"}</b><span>Initial asks: ${row.initial_requests}</span><span>New asks: ${row.additional_requests}</span><span>Stale approvals kept: ${row.invalid_retained_approvals}</span></div>`).join("");
  }
  function render(data) {
    const state = data.state;
    $("#eventKey").textContent = state ? `Isolated event ${state.event_id} · revision ${state.revision}` : (data.event_id ? `Run key ${data.event_id}` : "");
    if (!state) return;
    const plan = state.accepted_plan;
    $("#planTitle").textContent = `${state.event.name} · accepted plan v${plan.version}`;
    const activityById = Object.fromEntries(state.event.activities.map((a) => [a.name, a]));
    const blocked = new Set(state.blocked_commitments || []);
    const presentation = window.PursuitJudgeState.buildPresentation(state, data.steps);
    const latest = presentation.latest;
    const proposed = new Map((latest?.state === "PROPOSED" ? latest.changes : []).map((change) => [change.commitment_id, change]));
    $("#timeline").innerHTML = plan.commitments.slice().sort((a,b)=>a.start-b.start).map((commitment) => {
      const activity = activityById[commitment.commitment_id] || {};
      const change = proposed.get(commitment.commitment_id);
      const status = blocked.has(commitment.commitment_id) ? "Blocked pending recovery" :
        ["STARTED","IRREVERSIBLE","COMPLETED"].includes(activity.state) ? "Protected / already started" : "Accepted";
      const flagClass = blocked.has(commitment.commitment_id) ? "flag blocked" :
        ["STARTED","IRREVERSIBLE","COMPLETED"].includes(activity.state) ? "flag protected" : "flag";
      return `<div class="timeline-row"><span class="time">${time(commitment.start)}</span><span class="activity">${label(commitment.commitment_id)}<span class="meta">${commitment.participant || ""}${activity.deps?.length ? ` · follows ${activity.deps.map(label).join(", ")}` : ""}${change ? ` · proposed ${time(change.after_start)}` : ""}</span></span><span class="${flagClass}">${status}</span></div>`;
    }).join("");
    $("#disruptions").innerHTML = (state.incoming_disruptions || []).map((item) =>
      `<div class="disruption-row"><b>Observed:</b> ${item.disruption_id.replaceAll("-"," ")} · affects ${(item.affected_commitments || []).map(label).join(", ")}</div>`).join("");
    if (latest) {
      $("#changes").innerHTML = latest.changes.length ? latest.changes.map((change) =>
        `<div class="change-row"><div class="change-side"><span class="change-label">${latest.state === "SUPERSEDED" ? "Earlier accepted · historical" : "Earlier accepted"} · ${label(change.commitment_id)}</span>${time(change.before_start)}</div><div class="change-side proposed"><span class="change-label">${latest.state === "ACTIVE" ? `Activated plan v${latest.replacement.version}` : latest.state === "SUPERSEDED" ? "Superseded proposal · history" : "Proposed · " + change.participant}</span>${time(change.after_start)}</div></div>`).join("") : "No commitment changes in this proposal.";
      const approvalStates = new Map(presentation.approvals.map((item) => [item.participant, item]));
      $("#approvals").innerHTML = `<div class="state-line">Search: ${presentation.searchStatus || "Outcome unavailable in command history"} · proposal ${latest.state} · deadline ${latest.expires_at_epoch ? new Date(latest.expires_at_epoch*1000).toLocaleTimeString() : "not supplied"}</div>` +
        latest.requirements.map((requirement) => {
          const decision = approvalStates.get(requirement.participant);
          const statusLabels = {VALID:"Approval retained and valid",RECONSIDER:"Needs a fresh decision",RECORDED:"Approval recorded",AWAITING:"Awaiting approval",APPROVED_RETAINED:"Approved and activated · retained",APPROVED_RENEWED:"Approved and activated · renewed",APPROVAL_RECORD_MISSING:"Activation lacks visible approval record",HISTORICAL_APPROVAL:"Historical approval · proposal superseded",SUPERSEDED:"Proposal superseded"};
          const detail = decision?.changedAssumptions?.length ? `Supporting assumption changed: ${decision.changedAssumptions.map(([key,version])=>`${assumptionLabel(key)} v${version}`).join(", ")}` :
            decision?.status === "VALID" ? "Approved content and supporting versions still match." : "The proposed change requires this participant’s approval.";
          return `<div class="approval-row"><b>${requirement.participant}</b> · ${statusLabels[decision?.status] || "Approval status unavailable"}<br><span class="meta">${detail}</span></div>`;
        }).join("");
    } else { $("#changes").textContent = "No recovery proposal has been generated."; $("#approvals").textContent = "No participant decisions are pending."; }
    $("#stepsLog").innerHTML = presentation.history.map((proposal) => `<div class="log-row"><b>Proposal generation ${proposal.generation}:</b> ${proposal.status} · ${proposal.id}${proposal.current ? " · latest" : " · history"}</div>`).concat(presentation.operations.map((row) => `<div class="log-row"><b>${row.step}:</b> ${row.status}</div>`)).join("");
    renderComparison(presentation.comparison);
  }
  function assumptionLabel(key) {
    if (key.startsWith("window:")) return `${label(key.slice(7))} time window`;
    if (key.startsWith("observed:")) return `${label(key.slice(9))} observed start`;
    if (key.startsWith("resource:")) return `${label(key.slice(9))} resource availability`;
    return `Unrecognized assumption (${key})`;
  }
  async function refresh() { render(await request("/api/judge-demo/state")); }
  async function act(action, participant, value) {
    try { showResult(await request("/api/judge-demo/action", {action, participant, value})); }
    catch (error) { notice.className = "bad"; notice.textContent = `No change recorded: ${error.message}`; }
  }
  $("#start").addEventListener("click", () => act("start"));
  $("#reset").addEventListener("click", () => act("reset"));
  document.querySelectorAll("[data-action]").forEach((button) => button.addEventListener("click", () => {
    const input = button.dataset.valueSource ? document.getElementById(button.dataset.valueSource) : null;
    act(button.dataset.action, button.dataset.person, input ? Number(input.value) : undefined);
  }));
  refresh().catch((error) => {notice.className="bad";notice.textContent=`Demo unavailable: ${error.message}`;});
})();
