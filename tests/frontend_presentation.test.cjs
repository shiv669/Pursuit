const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const view = require("../web/js/presentation.js");

assert.match(view.failureMessage(409, {reason: "required approvals missing or invalid"}), /Activation refused/);
assert.match(view.failureMessage(409, {error: "superseded or inactive proposal"}), /superseded/);
assert.match(view.failureMessage(409, {error: "proposal approval deadline has passed"}), /expired/);
assert.match(view.failureMessage(403, {error: "this identity is not a member of the event"}), /not authorized/);
assert.match(view.failureMessage(401, {}), /Sign in again/);
assert.match(view.failureMessage(502, {}, "req-123"), /req-123/);
assert.match(view.assumptionLabel("resource:photographer"), /Photographer availability/);
assert.match(view.assumptionLabel("window:loading_dock"), /Loading dock time window/i);
assert.match(view.assumptionLabel("custom:weather"), /Unknown supporting condition/);
assert.match(view.searchSummary("SEARCH_EXHAUSTED"), /cannot say whether/);
assert.match(view.searchSummary("INFEASIBLE"), /No workable replacement/);
assert.equal(view.approvalSummary([{participant:"one"},{participant:"two"}], ["one"]).remaining, 1);
assert.equal(view.expired(1000, 1000), true);
assert.equal(view.expired(1001, 1000), false);
for (const [file, eventKey] of [["coordinator.js", "pursuit.coord.event"], ["participant.js", "pursuit.event"]]) {
  const source = fs.readFileSync(path.join(__dirname, "..", "web", "js", file), "utf8");
  assert.match(source, new RegExp(`sessionStorage\\.setItem\\("${eventKey}"`));
  assert.match(source, /function clearSession/);
  assert.match(source, /accessToken = null/);
  assert.doesNotMatch(source, /sessionStorage\.setItem\([^\n]*(?:accessToken|access_token)/);
}
assert.match(fs.readFileSync(path.join(__dirname, "..", "web", "js", "coordinator.js"), "utf8"), /Sign-in state check failed/);
assert.match(fs.readFileSync(path.join(__dirname, "..", "web", "js", "participant.js"), "utf8"), /Sign-in state check failed/);
console.log("frontend presentation checks: PASS");
