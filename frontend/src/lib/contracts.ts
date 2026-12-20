export type Role = "coordinator" | "participant";
export type Commitment = { commitment_id: string; start: number; duration?: number; participant?: string };
export type Activity = { name: string; duration: number; start: number; window: [number, number]; deps?: string[]; resources?: string[]; state?: string; change_prohibited?: boolean };
export type ProposalChange = { commitment_id: string; before_start: number; after_start: number; participant: string };
export type Requirement = { participant: string; content_hash?: string; assumptions?: [string, number][]; commitments?: string[] };
export type Proposal = { proposal_id: string; state: string; search_status?: string; changes?: ProposalChange[]; requirements?: Requirement[]; resolves_blocked?: string[]; expires_at_epoch?: number };
export type Disruption = { commitment_id?: string; assumption?: string; version?: number; actual_start?: number; affected_commitments?: string[]; window_updates?: [string, number, number][]; resource_windows?: [string, number, number][] };
export type EventState = {
  event_id: string; revision: number; event: { name: string; activities: Activity[]; resource_windows?: [string, number, number][] };
  participants: Record<string, string>; accepted_plan?: { version: number; commitments: Commitment[] };
  incoming_disruptions?: Disruption[]; proposals?: Proposal[]; blocked_commitments?: string[];
  valid_approvals?: Record<string, string[]>; approvals?: Record<string, string[]>; approvals_requiring_reconsideration?: Record<string, string[]>;
  whatsapp_drafts?: { draft_id: string; source?: string; participant?: string; message?: string; status: string; disruption?: Disruption }[];
};
export type AuthConfig = { apiBaseUrl: string; cognitoDomain: string; userPoolId: string; clientId: string; issuer: string; redirectUris: Record<Role, string>; logoutUris: Record<Role, string> };
declare global { interface Window { PURSUIT_AUTH_CONFIG?: AuthConfig; PursuitEventSetup?: { createEventSetup: (onCreate: (payload: unknown) => void) => EventSetupWizard } } }
export type EventSetupResponse = { kind: "question"; text: string } | { kind: "review"; name: string; activities: Activity[]; participants: Record<string,string>; resource_windows: [string,number,number][] };
export type EventSetupWizard = { submit: (text: string) => EventSetupResponse; confirm: () => void; updateActivity: (index: number, patch: Partial<Activity> & { participant?: string }) => unknown; step: string };
