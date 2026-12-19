import type { Disruption, EventState, Proposal } from "./contracts";

export class PursuitApiError extends Error {
  constructor(message: string, readonly status: number, readonly requestId?: string) { super(message); }
}

async function request<T>(path: string, token: string, init: RequestInit = {}): Promise<T> {
  const config = window.PURSUIT_AUTH_CONFIG;
  if (!config?.apiBaseUrl) throw new Error("Pursuit is not connected to its event service. Contact your coordinator.");
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  if (init.body) headers.set("Content-Type", "application/json");
  const response = await fetch(new URL(path, config.apiBaseUrl), { ...init, headers, signal: AbortSignal.timeout(12000) });
  const kind = response.headers.get("content-type")?.toLowerCase() || "";
  const raw = await response.text();
  if (!raw) throw new PursuitApiError(`Pursuit returned an empty response (${response.status}).`, response.status, response.headers.get("x-amzn-requestid") || undefined);
  if (!kind.includes("application/json")) throw new PursuitApiError(`Pursuit returned an unreadable response (${response.status}).`, response.status, response.headers.get("x-amzn-requestid") || undefined);
  let data: unknown;
  try { data = JSON.parse(raw); } catch { throw new PursuitApiError(`Pursuit returned an invalid response (${response.status}).`, response.status); }
  if (!response.ok) {
    const body = data as { error?: string; message?: string };
    const explain = response.status === 401 ? "Your sign-in expired. Please sign in again." : response.status === 403 ? "You do not have access to this event or decision." : body.error || body.message || `Pursuit could not complete that action (${response.status}).`;
    throw new PursuitApiError(explain, response.status, response.headers.get("x-amzn-requestid") || undefined);
  }
  return data as T;
}

const idempotency = () => crypto.randomUUID();
const post = (body: unknown): RequestInit => ({ method: "POST", headers: { "Idempotency-Key": idempotency() }, body: JSON.stringify(body) });
export const api = {
  read: (eventId: string, token: string) => request<EventState>(`/events/${encodeURIComponent(eventId)}`, token),
  create: (event: unknown, participants: Record<string,string>, token: string) => request<{ event_id: string }>("/events", token, post({ event, participants })),
  invite: (eventId: string, participant: string, token: string) => request<{ invitation_url: string }>(`/events/${encodeURIComponent(eventId)}/invitations`, token, post({ participant, expires_in_seconds: 86400 })),
  assignMember: (eventId: string, subject: string, participant: string, whatsappNumber: string, token: string) => request(`/events/${encodeURIComponent(eventId)}/members`, token, post({ subject, role: "PARTICIPANT", participant, ...(whatsappNumber ? { whatsapp_number: whatsappNumber } : {}) })),
  acceptInvite: (eventId: string, tokenValue: string, token: string) => request(`/events/${encodeURIComponent(eventId)}/invitations/accept`, token, post({ token: tokenValue })),
  preview: (eventId: string, message: string, token: string) => request<{ decision: string; certainty?: string; reason?: string; target?: string; disruption?: Disruption; based_on_revision?: number }>(`/events/${encodeURIComponent(eventId)}/disruption-drafts/preview`, token, post({ message })),
  sendReport: (eventId: string, message: string, revision: number, token: string) => request<{ decision: string; status?: string }>(`/events/${encodeURIComponent(eventId)}/disruption-drafts`, token, post({ message, expected_revision: revision })),
  record: (eventId: string, disruption: Disruption, revision: number, token: string) => request(`/events/${encodeURIComponent(eventId)}/disruptions`, token, post({ disruption: { ...disruption, disruption_id: `observation-${crypto.randomUUID()}` }, expected_revision: revision })),
  propose: (eventId: string, token: string) => request<{ status: string; search_status?: string; proposal_id?: string; proposal?: Proposal }>(`/events/${encodeURIComponent(eventId)}/proposals`, token, post({ proposal_id: `recovery-${crypto.randomUUID()}`, search_bound: 40000, approval_ttl_seconds: 3600 })),
  decide: (eventId: string, proposalId: string, decision: "APPROVE" | "REJECT", token: string) => request(`/events/${encodeURIComponent(eventId)}/proposals/${encodeURIComponent(proposalId)}/decision`, token, post({ decision })),
  activate: (eventId: string, proposalId: string, token: string) => request(`/events/${encodeURIComponent(eventId)}/proposals/${encodeURIComponent(proposalId)}/activate`, token, post({})),
  reports: (eventId: string, token: string) => request<{ drafts: NonNullable<EventState["whatsapp_drafts"]> }>(`/events/${encodeURIComponent(eventId)}/whatsapp/drafts`, token),
  confirmReport: (eventId: string, draftId: string, token: string) => request(`/events/${encodeURIComponent(eventId)}/whatsapp/drafts/${encodeURIComponent(draftId)}/confirm`, token, post({})),
  rejectReport: (eventId: string, draftId: string, token: string) => request(`/events/${encodeURIComponent(eventId)}/whatsapp/drafts/${encodeURIComponent(draftId)}/reject`, token, post({})),
};

export const clock = (minutes: number) => `${minutes % 1440 >= 720 ? (Math.floor(minutes / 60) % 12 || 12) : (Math.floor(minutes / 60) % 12 || 12)}:${String(minutes % 60).padStart(2, "0")} ${minutes % 1440 >= 720 ? "PM" : "AM"}`;
export const label = (value: string) => value.replace(/[_:-]+/g, " ").replace(/\b\w/g, (char) => char.toUpperCase());
