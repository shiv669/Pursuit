const assert = require("node:assert/strict");
const fs = require("node:fs");
const {buildPresentation} = require("../web/js/judge-state.js");

const recording = JSON.parse(fs.readFileSync("web/judge-evidence.json", "utf8"));
const trace = recording.steps.map((row) => ({step:row.action, outcome:row.outcome}));
const firstStep = recording.steps.find((row) => row.action === "propose_first");
const firstView = buildPresentation(firstStep.state, trace.slice(0, recording.steps.indexOf(firstStep) + 1));
assert.equal(firstView.latest.state, "PROPOSED");
assert.deepEqual(firstView.approvals.map((item) => item.status).sort(), ["RECONSIDER", "RECONSIDER"]);
const supersededStep = recording.steps.find((row) => row.action === "photography_window");
const supersededView = buildPresentation(supersededStep.state, trace.slice(0, recording.steps.indexOf(supersededStep) + 1));
assert.equal(supersededView.latest.state, "SUPERSEDED");
assert.equal(supersededView.latest.proposal_id, supersededStep.state.proposals[0].proposal_id);
assert.ok(supersededView.history.some((item) => item.status === "SUPERSEDED" && !item.current));
const afterRevision = recording.steps.find((row) => row.action === "propose_second");
const awaiting = buildPresentation(afterRevision.state, trace.slice(0, recording.steps.indexOf(afterRevision) + 1));
assert.equal(awaiting.latest.state, "PROPOSED");
assert.deepEqual(awaiting.approvals.map((item) => [item.participant,item.status]).sort(),
  [["photographer","RECONSIDER"],["shuttle","VALID"]].sort());
const refused = recording.steps.find((row) => row.action === "activate_current" && row.outcome.status === "REJECTED");
const refusalView = buildPresentation(refused.state, trace.slice(0, recording.steps.indexOf(refused) + 1));
assert.equal(refusalView.operations.at(-1).status, "REJECTED");

const finalStep = recording.steps.find((row) => row.action === "activate_current" && row.outcome.status === "ACTIVATED");
assert.ok(finalStep, "recording has an actual successful activation response");
const finalIndex = recording.steps.indexOf(finalStep);
const finalView = buildPresentation(finalStep.state, trace.slice(0, finalIndex + 1));
assert.equal(finalView.latest.state, "ACTIVE");
assert.equal(finalView.latest.replacement.version, finalStep.state.accepted_plan.version);
assert.deepEqual(finalView.approvals.map((item) => [item.participant,item.status]).sort(),
  [["photographer","APPROVED_RENEWED"],["shuttle","APPROVED_RETAINED"]].sort());
for (const change of finalView.latest.changes) {
  const accepted = finalStep.state.accepted_plan.commitments.find((item) => item.commitment_id === change.commitment_id);
  assert.equal(accepted.start, change.after_start);
}
assert.ok(finalView.history.some((item) => item.status === "SUPERSEDED" && !item.current));

const comparisonIndex = recording.steps.findIndex((row) => row.action === "compare");
const comparisonView = buildPresentation(recording.steps[comparisonIndex].state, trace.slice(0, comparisonIndex + 1));
assert.equal(comparisonView.operations.at(-1).status, "COMPUTED");
assert.equal(comparisonView.comparison.commitment.invalid_retained_approvals, 1);
assert.equal(comparisonView.comparison.participant.invalid_retained_approvals, 0);
console.log("Rendered judge presentation state: PASS (recorded production responses)");
