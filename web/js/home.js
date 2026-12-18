(() => {
  const $ = (selector) => document.querySelector(selector);
  const escape = (value) => String(value).replace(/[&<>"']/g, (ch) => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[ch]));
  const clock = (minute) => `${String(Math.floor(minute / 60) % 24).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
  const friendly = (id) => ({arrival:"Shuttle arrival",photos:"Wedding portraits",ceremony:"Ceremony",catering:"Catering",speeches:"Speeches",teardown:"Venue close"})[id] || id;
  function paint(container, commitments, changed, protectedIds) {
    container.innerHTML = commitments.slice().sort((a,b) => a.start - b.start).map((item) => {
      const status = protectedIds.has(item.commitment_id) ? "Protected" : changed.has(item.commitment_id) ? "Changed" : "Unchanged";
      const marker = status === "Changed" ? "changed" : status === "Protected" ? "protected" : "unchanged";
      return `<div class="timeline-row ${marker}"><time>${clock(item.start)}</time><span>${escape(friendly(item.commitment_id))}</span><b>${status}</b></div>`;
    }).join("");
  }
  async function load() {
    const note = $("#evidence-state");
    try {
      const {response, data} = await window.PursuitHttp.requestJson("/judge-evidence.json", {cache:"no-store"});
      if (!response.ok) throw new Error(`Evidence unavailable (HTTP ${response.status}).`);
      if (data.recording_type !== "REAL_ENGINE_SYNTHETIC_EXECUTION" || data.execution_mode !== "LOCAL_SYNTHETIC" || !Array.isArray(data.steps)) throw new Error("Recorded evidence provenance or contents are invalid.");
      const initial = data.steps.find((step) => step.action === "start")?.state?.accepted_plan;
      const activated = data.steps.find((step) => step.outcome?.status === "ACTIVATED");
      if (!initial || !activated?.state?.accepted_plan) throw new Error("The recording does not contain both accepted plans.");
      const finalPlan = activated.state.accepted_plan;
      const changes = new Set(activated.state.proposals.find((proposal) => proposal.state === "ACTIVE")?.changes?.map((change) => change.commitment_id) || []);
      const protectedIds = new Set((activated.state.event.activities || []).filter((activity) => ["STARTED","IRREVERSIBLE","COMPLETED"].includes(activity.state)).map((activity) => activity.name));
      paint($("#before-timeline"), initial.commitments, changes, protectedIds);
      paint($("#after-timeline"), finalPlan.commitments, changes, protectedIds);
      const view = window.PursuitJudgeState.buildPresentation(activated.state, data.steps.map((step) => ({step:step.action,outcome:step.outcome})));
      const kept = view.approvals.filter((entry) => entry.status === "APPROVED_RETAINED").length;
      const renewed = view.approvals.filter((entry) => entry.status === "APPROVED_RENEWED").length;
      $("#approval-summary").textContent = `After the photography window changed, ${kept} approval remained valid and ${renewed} required a fresh decision. The revised plan was activated; protected commitments were preserved.`;
      note.textContent = `Recorded synthetic execution · accepted plan ${initial.version} → ${finalPlan.version}`;
    } catch (error) {
      note.textContent = `Recorded plan could not be loaded: ${error.message}`;
      note.classList.add("error");
      $("#before-timeline").textContent = "No plan is shown because the evidence could not be verified.";
      $("#after-timeline").textContent = "Open the recorded demo to retry loading the evidence.";
      $("#approval-summary").textContent = "Approval results are unavailable until valid recorded evidence loads.";
    }
  }
  load();
})();
