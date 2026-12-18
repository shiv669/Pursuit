(() => {
  const $ = (selector) => document.querySelector(selector);
  let evidence, index = 0;
  const time = (minute) => `${String(Math.floor(minute / 60) % 24).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
  const name = (id) => ({arrival:"Shuttle arrival",photos:"Photography",ceremony:"Ceremony",catering:"Catering",speeches:"Speeches",teardown:"Venue teardown"})[id] || id;
  function draw() {
    const row = evidence.steps[index], state = row.state, accepted = state?.accepted_plan;
    $("#stepCounter").textContent = `Recorded step ${index + 1} of ${evidence.steps.length} · event ${evidence.event_id}`;
    $("#stepLabel").textContent = `RECORDED STEP ${String(index + 1).padStart(2, "0")}`;
    $("#stepTitle").textContent = row.action === "approve" ? `${row.participant} participant decision` : row.action.replaceAll("_", " ");
    const outcome = row.outcome || {};
    $("#stepOutcome").textContent = `${outcome.status || "RECORDED"}${outcome.reason ? ` · ${outcome.reason}` : ""}${outcome.search_status ? ` · search ${outcome.search_status}` : ""}${outcome.accepted_plan_preserved ? " · original plan preserved" : ""}`;
    const blocked = new Set(state?.blocked_commitments || []);
    const activityById = Object.fromEntries((state?.event?.activities || []).map((activity) => [activity.name, activity]));
    $("#recordedTimeline").innerHTML = accepted ? accepted.commitments.slice().sort((a,b)=>a.start-b.start).map((commitment) =>
      `<div class="timeline-row"><span class="time">${time(commitment.start)}</span><span class="activity">${name(commitment.commitment_id)}<span class="meta">${commitment.participant || ""}</span></span><span class="flag ${blocked.has(commitment.commitment_id)?"blocked":""}">${blocked.has(commitment.commitment_id)?"Blocked":(["STARTED","IRREVERSIBLE","COMPLETED"].includes(activityById[commitment.commitment_id]?.state)?"Protected":"Accepted")}</span></div>`).join("") : "";
    const proposal = state?.proposals?.[state.proposals.length - 1];
    $("#recordedChanges").innerHTML = proposal?.changes?.map((change) =>
      `<div class="change-row"><div class="change-side"><span class="change-label">Previously accepted · ${name(change.commitment_id)}</span>${time(change.before_start)}</div><div class="change-side proposed"><span class="change-label">${proposal.state === "ACTIVE" ? "Activated replacement" : "Proposal · " + change.participant}</span>${time(change.after_start)}</div></div>`).join("") || "";
    if (proposal) {
      const approved = new Set(state.valid_approvals?.[proposal.proposal_id] || []);
      const needs = new Set(state.approvals_requiring_reconsideration?.[proposal.proposal_id] || []);
      const previousProposal = state.proposals.length > 1 ? state.proposals[state.proposals.length - 2] : null;
      const previousRequirements = new Map((previousProposal?.requirements || []).map((requirement) => [requirement.participant, requirement]));
      $("#recordedApprovals").innerHTML = proposal.requirements.map((requirement) => {
        const old = previousRequirements.get(requirement.participant);
        const before = new Map(old?.assumptions || []);
        const changed = requirement.assumptions.filter(([key, version]) => before.has(key) && before.get(key) !== version)
          .map(([key, version]) => `${key.replace("window:photos", "photography time window").replace("observed:arrival", "observed shuttle arrival")} now v${version}`);
        const status = proposal.state === "SUPERSEDED" ? "Proposal superseded · approval cannot activate it" : approved.has(requirement.participant) ? "Valid approval retained" : needs.has(requirement.participant) ? "Fresh approval needed" : proposal.state === "ACTIVE" ? "Replacement activated" : "Approval required";
        return `<div class="approval-row"><b>${requirement.participant}</b> · ${status}${changed.length ? `<br><span class="meta">Changed supporting assumption: ${changed.join(", ")}</span>` : ""}</div>`;
      }).join("");
    } else { $("#recordedApprovals").innerHTML = ""; }
    $("#previous").disabled = index === 0;
    $("#next").disabled = index === evidence.steps.length - 1;
  }
  function renderTables() {
    const title = {whole:"Whole plan",commitment:"Commitment content only",participant:"Pursuit dependency scoped"};
    $("#policyResults").innerHTML = Object.entries(evidence.comparison).map(([key,value]) =>
      `<div class="comparison-row"><b>${title[key] || key}</b><span>Initial requests ${value.initial_requests}</span><span>Additional ${value.additional_requests}</span><span>Retained ${value.retained}</span><span>Stale approvals kept ${value.invalid_retained_approvals}</span><span>Constraint violations ${value.hard_constraint_violations}</span><span>${value.activation}</span></div>`).join("");
    $("#sweepResults").innerHTML = Object.entries(evidence.affected_participant_sweep).map(([count,results]) =>
      `<p><b>${count} of 20 newly affected:</b> whole plan ${results.whole.additional_approval_requests} new requests; commitment content ${results.commitment.additional_approval_requests}; dependency scoped ${results.participant.additional_approval_requests}.</p>`).join("");
  }
  fetch("/judge-evidence.json", {cache:"no-store"}).then((response) => {
    if (!response.ok) throw new Error(`Evidence file returned HTTP ${response.status}`);
    return response.json();
  }).then((document) => {
    if (document.recording_type !== "REAL_ENGINE_SYNTHETIC_EXECUTION" || document.execution_mode !== "LOCAL_SYNTHETIC") throw new Error("Evidence provenance is invalid");
    evidence = document;
    $("#recordingStatus").textContent = `Recorded at ${new Date(evidence.generated_at_utc).toLocaleString()} · synthetic run · no live AWS calls`;
    renderTables(); draw();
  }).catch((error) => { $("#recordingStatus").textContent = `Recorded evidence unavailable: ${error.message}`; });
  $("#previous").addEventListener("click", () => { if (index > 0) { index--; draw(); } });
  $("#next").addEventListener("click", () => { if (evidence && index + 1 < evidence.steps.length) { index++; draw(); } });
})();
