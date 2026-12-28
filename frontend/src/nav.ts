import { Persona, Row, Status } from './api'

export function go(path: string) {
  history.pushState(null, '', path)
  window.dispatchEvent(new PopStateEvent('popstate'))
  window.scrollTo(0, 0)
}

export type Stage = { key: string; label: string; statuses: Status[] }
export const STAGES: Stage[] = [
  { key: 'agents', label: 'Agents reading', statuses: ['processing'] },
  { key: 'assistants', label: 'With assistants', statuses: ['needs_check', 'manual'] },
  { key: 'broker', label: 'Waiting on broker', statuses: ['awaiting_broker'] },
  { key: 'underwriters', label: 'With underwriters', statuses: ['ready'] },
  { key: 'senior', label: 'Referred', statuses: ['referred'] },
  { key: 'decided', label: 'Decided', statuses: ['decided'] },
]
export const MINE = { assistant: 'To check', underwriter: 'To decide', senior: 'Referred to me', compliance: 'All records' }
export const mine = (rows: Row[], me: Persona) => me.role === 'compliance' ? rows : rows.filter(r => r.yours)
