import type { AuthConfig, Role } from "./contracts";
const key = (role: Role, name: string) => `pursuit.${role}.${name}`;
const base64url = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const random = (size: number) => base64url(crypto.getRandomValues(new Uint8Array(size)));
export function getConfig(role: Role): AuthConfig | null {
  const config = window.PURSUIT_AUTH_CONFIG;
  return config && /^https:\/\//.test(config.apiBaseUrl) && /^https:\/\//.test(config.cognitoDomain) && config.clientId && !config.clientId.startsWith("REPLACE") && /^https:\/\//.test(config.redirectUris?.[role] || "") ? config : null;
}
export async function beginAuth(role: Role, signup: boolean, eventId = "") {
  const config = getConfig(role); if (!config) throw new Error("Sign-in is not configured for this site.");
  const verifier = random(48), state = random(24);
  const challenge = base64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
  sessionStorage.setItem(key(role,"verifier"), verifier); sessionStorage.setItem(key(role,"state"), state);
  if (eventId) sessionStorage.setItem(key(role,"event"), eventId);
  const auth = new URL(signup ? "/signup" : "/oauth2/authorize", config.cognitoDomain);
  auth.search = new URLSearchParams({ client_id: config.clientId, response_type: "code", redirect_uri: config.redirectUris[role], scope: "openid email pursuit/read pursuit/write", state, code_challenge_method: "S256", code_challenge: challenge }).toString();
  location.assign(auth.toString());
}
export async function finishAuth(role: Role): Promise<{ accessToken: string; account: string; expiresAt: number } | null> {
  const params = new URLSearchParams(location.search); const code = params.get("code");
  if (!code) return null;
  const config = getConfig(role); if (!config) throw new Error("Sign-in is not configured for this site.");
  const legacy = role === "coordinator" ? { state: "pursuit.coord.state", verifier: "pursuit.coord.verifier" } : { state: "pursuit.pkce.state", verifier: "pursuit.pkce.verifier" };
  const suppliedState = params.get("state"), expectedState = sessionStorage.getItem(key(role,"state")) || sessionStorage.getItem(legacy.state), verifier = sessionStorage.getItem(key(role,"verifier")) || sessionStorage.getItem(legacy.verifier);
  if (!expectedState || suppliedState !== expectedState || !verifier) throw new Error("Sign-in could not be verified. Start again from the Pursuit sign-in page.");
  sessionStorage.removeItem(key(role,"state")); sessionStorage.removeItem(key(role,"verifier"));
  sessionStorage.removeItem(legacy.state); sessionStorage.removeItem(legacy.verifier);
  history.replaceState(null, "", location.pathname + location.hash);
  const response = await fetch(new URL("/oauth2/token", config.cognitoDomain), { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ grant_type: "authorization_code", client_id: config.clientId, code, redirect_uri: config.redirectUris[role], code_verifier: verifier }) });
  if (!response.ok) throw new Error(`Cognito sign-in could not be completed (${response.status}).`);
  const data = await response.json() as { access_token?: string; id_token?: string; expires_in?: number };
  if (!data.access_token) throw new Error("Cognito did not return an access token.");
  const identityToken = data.id_token || data.access_token;
  let account = "Signed-in account";
  try {
    const encoded = identityToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const payload = JSON.parse(atob(encoded + "=".repeat((4 - encoded.length % 4) % 4))) as Record<string, unknown>;
    const claim = [payload.email, payload.preferred_username, payload["cognito:username"], payload.username].find(value => typeof value === "string" && value.trim());
    if (typeof claim === "string") account = claim;
    else if (typeof payload.sub === "string") account = `Account ${payload.sub.slice(0, 8)}`;
  } catch { /* Account display is optional; API authorization uses the access token. */ }
  return { accessToken: data.access_token, account, expiresAt: Date.now() + Math.max(0, Number(data.expires_in || 0) - 30) * 1000 };
}
export function storedEvent(role: Role) {
  const legacySession = role === "coordinator" ? sessionStorage.getItem("pursuit.coord.event") : sessionStorage.getItem("pursuit.event");
  const legacyLocal = role === "coordinator" ? localStorage.getItem("pursuit.coord.lastEvent") : "";
  const event = sessionStorage.getItem(key(role,"event")) || localStorage.getItem(key(role,"last-event")) || legacySession || legacyLocal || "";
  if (event) setStoredEvent(role, event);
  return event;
}
export function setStoredEvent(role: Role, eventId: string) {
  sessionStorage.setItem(key(role,"event"), eventId);
  localStorage.setItem(key(role,"last-event"), eventId);
  if (role === "coordinator") localStorage.setItem("pursuit.coord.lastEvent", eventId);
  else sessionStorage.setItem("pursuit.event", eventId);
}
export function invitationFromUrl() { return new URLSearchParams(location.hash.slice(1)).get("invite") || sessionStorage.getItem("pursuit.invite.token") || ""; }
export function clearInvitation() { sessionStorage.removeItem("pursuit.invite.token"); }
// eslint-disable-next-line @next/next/no-location-assign-relative-destination
export function signOut(role: Role) { const config = getConfig(role); sessionStorage.removeItem(key(role,"event")); if (!config) { window.location.href="/"; return; } const url = new URL("/logout", config.cognitoDomain); url.search = new URLSearchParams({ client_id: config.clientId, logout_uri: config.logoutUris[role] }).toString(); location.assign(url.toString()); }


