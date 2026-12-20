(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.PursuitJudgeState = api;
})(typeof window === "undefined" ? globalThis : window, function () {
  function buildPresentation(state, steps) {
    const proposals = [...(state?.proposals || [])].sort((a, b) => a.generation - b.generation);
    const latest = proposals[proposals.length - 1] || null;
    const previous = latest && proposals.find((proposal) => proposal.generation === latest.generation - 1);
    const submitted = new Set(latest ? state.approvals?.[latest.proposal_id] || [] : []);
    const valid = new Set(latest ? state.valid_approvals?.[latest.proposal_id] || [] : []);
    const reconsider = new Set(latest ? state.approvals_requiring_reconsideration?.[latest.proposal_id] || [] : []);
    const before = new Map((previous?.requirements || []).map((requirement) => [requirement.participant, requirement]));
    const approvals = (latest?.requirements || []).map((requirement) => {
      const prior = before.get(requirement.participant);
      const retained = Boolean(prior && prior.content_hash === requirement.content_hash && submitted.has(requirement.participant));
      let status;
      if (latest.state === "ACTIVE") status = submitted.has(requirement.participant) ? (retained ? "APPROVED_RETAINED" : "APPROVED_RENEWED") : "APPROVAL_RECORD_MISSING";
      else if (latest.state === "SUPERSEDED") status = submitted.has(requirement.participant) ? "HISTORICAL_APPROVAL" : "SUPERSEDED";
      else if (valid.has(requirement.participant)) status = "VALID";
      else if (reconsider.has(requirement.participant)) status = "RECONSIDER";
      else if (submitted.has(requirement.participant)) status = "RECORDED";
      else status = "AWAITING";
      const priorAssumptions = new Map(prior?.assumptions || []);
      const changedAssumptions = requirement.assumptions.filter(([key, version]) => priorAssumptions.has(key) && priorAssumptions.get(key) !== version);
      return {participant:requirement.participant, status, changedAssumptions};
    });
    const generation = latest && [...(steps || [])].find((row) => row.outcome?.proposal_id === latest.proposal_id)?.outcome;
    const comparison = [...(steps || [])].reverse().find((row) => row.outcome?.status === "COMPUTED" && row.outcome.results);
    const history = [...proposals].map((proposal) => ({id:proposal.proposal_id, generation:proposal.generation,
      status:proposal.state, current:proposal.proposal_id === latest?.proposal_id && proposal.state !== "SUPERSEDED"}));
    const operations = [...(steps || [])].map((row) => ({step:row.step, status:row.outcome?.status || "OUTCOME_UNAVAILABLE"}));
    return {latest, previous, approvals, searchStatus:generation?.search_status || null,
      comparison:comparison?.outcome.results || null, history, operations};
  }
  return {buildPresentation};
});
