(function (root) {
  function failureMessage(status, payload, requestId) {
    const detail = String(payload?.error || payload?.reason || payload?.status || "");
    const lower = detail.toLowerCase();
    if (status === 401) return "Your sign-in session is no longer accepted. Sign in again.";
    if (status === 403) return lower.includes("event") || lower.includes("member")
      ? "This account is not authorized for that event or commitment."
      : "This account is not permitted to perform that action.";
    if (lower.includes("deadline") || lower.includes("expired")) return "This proposal has expired; its approval cannot authorize activation.";
    if (lower.includes("required approvals missing")) return "Activation refused: " + detail + ". The accepted plan is unchanged.";
    if (lower.includes("approval")) return "The participant decision was refused: " + detail + ".";
    if (lower.includes("superseded") || lower.includes("inactive proposal")) return "This proposal was superseded and cannot be activated.";
    if (lower.includes("infeasible")) return "No feasible recovery was established: " + detail + ".";
    if (lower.includes("search_exhausted") || lower.includes("search exhausted")) return "The search limit was reached. Feasibility remains unknown.";
    if (detail) return detail;
    return `Request failed (${status})${requestId ? ` · reference ${requestId}` : ""}. No successful result was received.`;
  }

  function assumptionLabel(identifier) {
    const [kind, ...parts] = String(identifier).split(":");
    const subject = parts.join(":");
    const labels = {
      observed: "Observed start",
      participant: "Participant commitment",
      resource: "Resource availability",
      window: "Activity time window",
      protected: "Protected commitment"
    };
    if (!subject || !labels[kind]) return `Unknown supporting assumption (${identifier})`;
    return `${labels[kind]}: ${subject}`;
  }

  function approvalSummary(requirements, valid) {
    const required = requirements || [];
    const approved = new Set(valid || []);
    const count = required.reduce((total, item) => total + Number(approved.has(item.participant)), 0);
    return {required: required.length, approved: count, remaining: required.length - count};
  }

  const api = {failureMessage, assumptionLabel, approvalSummary,
    expired: (expiresAt, now = Date.now()) => !Number.isFinite(expiresAt) || now >= expiresAt};
  root.PursuitPresentation = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
