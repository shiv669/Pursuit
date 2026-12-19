(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.PursuitHttp = api;
})(typeof window === "undefined" ? globalThis : window, function () {
  async function requestJson(url, options = {}, timeoutMs = 12000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, {...options, signal: controller.signal});
      const type = (response.headers.get("content-type") || "").toLowerCase();
      const text = await response.text();
      if (!text.trim()) throw new Error(`Server returned an empty response (HTTP ${response.status}).`);
      if (!type.includes("application/json") && !type.includes("+json")) {
        throw new Error(`Server returned ${type || "an unknown content type"}, not JSON (HTTP ${response.status}).`);
      }
      let data;
      try { data = JSON.parse(text); }
      catch { throw new Error(`Server returned malformed JSON (HTTP ${response.status}).`); }
      return {response, data};
    } catch (error) {
      if (error.name === "AbortError") throw new Error(`Request timed out after ${timeoutMs / 1000} seconds.`);
      throw error;
    } finally { clearTimeout(timer); }
  }
  return {requestJson};
});
