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

  function humanize(identifier) {
    return String(identifier).replace(/[_-]+/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2")
      .trim().replace(/\b\w/g, (letter) => letter.toUpperCase());
  }

  function assumptionLabel(identifier) {
    const [kind, ...parts] = String(identifier).split(":");
    const subject = parts.join(":");
    const readable = humanize(subject);
    if (!subject) return `Unknown supporting condition (${humanize(identifier)})`;
    if (kind === "observed") return `Observed start for ${readable}`;
    if (kind === "participant") return `${readable}'s commitment`;
    if (kind === "resource") return `${readable} availability`;
    if (kind === "window") return `${readable} time window`;
    if (kind === "protected") return `Protected ${readable} commitment`;
    return `Unknown supporting condition (${humanize(identifier)})`;
  }

  function searchSummary(status, proposalState) {
    if (proposalState === "ACTIVE" || proposalState === "ACTIVATED") return "This replacement is now part of the accepted plan.";
    if (!status && proposalState === "PROPOSED") return "A recovery proposal is ready for review.";
    if (!status && proposalState === "SUPERSEDED") return "This proposal was replaced after event conditions changed.";
    if (!status && proposalState === "EXPIRED") return "The review deadline passed; this proposal cannot be activated.";
    if (status === "OPTIMAL") return "A workable replacement was found; the search also established it is best within the checked options.";
    if (status === "FEASIBLE") return "A workable replacement was found. The search did not establish that it is the best possible option.";
    if (status === "INFEASIBLE") return "No workable replacement was found within the checked options.";
    if (status === "SEARCH_EXHAUSTED") return "Pursuit could not finish checking, so it cannot say whether a workable replacement exists.";
    return "The recovery result is not available.";
  }

  function approvalSummary(requirements, valid) {
    const required = requirements || [];
    const approved = new Set(valid || []);
    const count = required.reduce((total, item) => total + Number(approved.has(item.participant)), 0);
    return {required: required.length, approved: count, remaining: required.length - count};
  }

  const api = {failureMessage, assumptionLabel, approvalSummary, humanize, searchSummary,
    expired: (expiresAt, now = Date.now()) => !Number.isFinite(expiresAt) || now >= expiresAt};
  root.PursuitPresentation = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
