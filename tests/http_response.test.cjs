const assert = require("node:assert/strict");
const {requestJson} = require("../web/js/http.js");

async function run() {
  global.fetch = async () => new Response('{"ok":true}', {status:200,headers:{"content-type":"application/json"}});
  const good = await requestJson("/state");
  assert.equal(good.data.ok, true);
  global.fetch = async () => new Response("", {status:200,headers:{"content-type":"application/json"}});
  await assert.rejects(requestJson("/empty"), /empty response/);
  global.fetch = async () => new Response("{bad", {status:200,headers:{"content-type":"application/json"}});
  await assert.rejects(requestJson("/invalid"), /malformed JSON/);
  global.fetch = async () => new Response("<!doctype html><h1>Not found</h1>", {status:200,headers:{"content-type":"text/html"}});
  await assert.rejects(requestJson("/fallback"), /not JSON/);
  global.fetch = async () => { throw new TypeError("network unavailable"); };
  await assert.rejects(requestJson("/offline"), /network unavailable/);
  global.fetch = async (_url, options) => new Promise((_resolve, reject) => options.signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), {name:"AbortError"}))));
  await assert.rejects(requestJson("/slow", {}, 5), /timed out/);
  console.log("HTTP response handling: PASS (empty, invalid, HTML fallback, network failure, timeout)");
}
run().catch((error) => { console.error(error); process.exitCode = 1; });
