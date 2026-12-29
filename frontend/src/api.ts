export type Role = 'assistant' | 'underwriter' | 'senior' | 'compliance'
export type Persona = { id: string; name: string; role: Role; title: string; authority: number; email: string }
export type Me = { persona: Persona | null; personas: Persona[]; demo_password: string }
export type Outcome = 'quote' | 'decline' | 'refer'
export type Status = 'processing' | 'needs_check' | 'awaiting_broker' | 'ready' | 'referred' | 'manual' | 'decided'

export type Row = {
  id: number; status: Status; why: string; subject: string; sender: string; insured: string; broker: string
  effective_date: string; tiv: number | null; recommendation: Outcome | null; received_at: string; first_response_at: string | null; yours: boolean
  policy_ref: string | null; outcome: Outcome | null; differs: boolean; owner: { id: string; name: string; at: string } | null
}
export type Queue = { items: Row[]; samples: { key: string; subject: string; received: number }[]; agents_ready: boolean; runs_left: number }
export type OverviewData = {
  received: number; responded: number; median_response_hours: number | null; within_target: number; waiting: number; waiting_over_a_day: number
  outcomes: { quote: number; decline: number }; compared: number; differed: number; values_found: number; values_matched: number; values_corrected: number
}
export type Evidence = { doc: string; loc: string; quote: string }
export type Correction = { value: string; by: string; at: string; note: string }
export type Fact = Evidence & { field: string; label: string; required: boolean; value: string; agent_value: string; verified: boolean; correction: Correction | null }
export type Location = Evidence & {
  address: string; city: string; state: string; occupancy: string; construction: string; year_built: string; sprinklered: string
  building_value: string; contents_value: string; business_income_value: string; verified: boolean; by?: string; note?: string
}
export type Loss = Evidence & { date: string; line: string; cause: string; paid: string; reserved: string; status: string; verified: boolean; by?: string; note?: string }
export type Flag = {
  id: string; kind: 'missing' | 'conflict' | 'unverified' | 'unreadable' | 'warning' | 'question'; field: string | null; label: string; detail: string
  options: { value: string; source: string }[]; state: 'open' | 'asked' | 'resolved'; resolution: Correction | null
}
export type Check = { id: string; label: string; status: 'pass' | 'refer' | 'decline' | 'unknown'; detail: string; section: string }
export type Reason = { point: string; basis: string; basis_ok: boolean }
export type Assessment = {
  business_class: string; class_reason: string; recommendation: Outcome; agent_recommendation: Outcome; forced_by: string[]; summary: string
  reasons_for: Reason[]; concerns: Reason[]; questions: string[]; guide_version: string
  looked_up: { tool: string; args: Record<string, string>; result: unknown }[]
}
export type Email = { to: string; subject: string; body: string; covers: string[]; sent_at: string | null; sent_by?: string; not_drafted?: boolean; kind?: 'reply' | 'reminder' }
export type Decision = { decision: Outcome; reason: string; by: string; title: string; at: string; recommendation: Outcome | null; referred_from: Decision | null }
export type Segment = { loc: string; text: string; cells?: string[] }
export type Doc = { id: number; key: string; filename: string; kind: 'pdf' | 'xlsx' | 'csv' | 'txt'; segments: Segment[]; problem: string | null }
export type Submission = Row & {
  stage: string; problem: string | null; fields: Fact[]; locations: Location[]; losses: Loss[]
  loss_history: (Evidence & { status: string; years_covered: string; verified: boolean; by?: string }) | null
  loss_summary: { claims: number; incurred: number; open_claims: number; years_covered: number; approx_loss_ratio?: number } | null
  flags: Flag[]; checks: Check[]; assessment: Assessment | null; email: Email | null; decision: Decision | null; documents: Doc[]
  sent: Email[]; sent_back: { kind: 'returned' | 'reopened'; by: string; at: string; note: string } | null; by_hand: boolean
  can: { edit: boolean; enter: boolean; send: boolean; remind: boolean; ask: boolean; return: boolean; reopen: boolean; take: boolean; work: boolean; decide: boolean; add_documents: boolean; sample_reply: boolean; refer: boolean; quote_block: string | null }
}
export type AuditEvent = { seq: number; at: string; actor: string; role: string; type: string; summary: string; data: Record<string, any>; hash: string }
export type RecordData = {
  submission: { id: number; insured: string; subject: string; policy_ref: string | null }
  integrity: { intact: boolean; entries: number; broken_at?: number; last_hash?: string; documents: number; altered_documents: string[]; decision_matches: boolean }
  agent_definitions: { name: string; sha256: string; unaltered: boolean; lyzr_agent_id: string; definition: { model: string; instructions: string } }[]
  events: AuditEvent[]
}

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData
  const response = await fetch('/api' + path, body === undefined ? {} : {
    method: 'POST', body: form ? body : JSON.stringify(body), headers: form ? {} : { 'Content-Type': 'application/json' },
  }).catch(() => { throw new Error('The desk could not be reached. Check your connection and try again.') })
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && path !== '/signin') window.dispatchEvent(new Event('signed-out'))
    throw new Error(typeof data?.detail === 'string' ? data.detail : 'Something in that request was not accepted. Check it and try again.')
  }
  return data
}

export const usd = (n: number | null | undefined) => n == null ? '' : '$' + Math.round(n).toLocaleString('en-US')
export const amount = (text: string) => /^\d+(\.\d+)?$/.test(text.replace(/,/g, '')) ? usd(Number(text.replace(/,/g, ''))) : text
export const when = (iso: string) => new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
export function age(iso: string) {
  const minutes = Math.max(0, (Date.now() - Date.parse(iso)) / 60000)
  if (minutes < 60) return `${Math.floor(minutes)} min`
  return minutes < 2880 ? `${Math.floor(minutes / 60)} hr` : `${Math.floor(minutes / 1440)} days`
}
export const OUTCOME: Record<Outcome, string> = { quote: 'Quote', decline: 'Decline', refer: 'Refer' }

const asDate = (iso: string) => /^\d{4}-\d\d-\d\d$/.test(iso) ? new Date(iso + 'T00:00:00') : null
export const day = (iso: string) => asDate(iso)?.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) ?? iso
export function daysUntil(iso: string) {
  const d = asDate(iso)
  return d && Math.ceil((d.getTime() - new Date().setHours(0, 0, 0, 0)) / 86400000)
}
