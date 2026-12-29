import { useState } from 'react'
import { Persona, Row, Status } from './api'

export function go(path: string, replace = false) {
  history[replace ? 'replaceState' : 'pushState'](null, '', path)
  window.dispatchEvent(new PopStateEvent('popstate'))
  window.scrollTo(0, 0)
}

/** What someone typed is kept for this browser tab, so leaving the page does not lose it. */
export function useKept(key: string, initial: string) {
  const [value, setValue] = useState(() => sessionStorage.getItem(key) ?? initial)
  const set = (v: string) => { setValue(v); v === initial ? sessionStorage.removeItem(key) : sessionStorage.setItem(key, v) }
  return [value, set, () => sessionStorage.removeItem(key)] as const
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
/** The search text lives in the address, so a search can be shared and survives a refresh. */
export function searchIn(path: string) {
  if (!path.startsWith('/search/')) return ''
  try { return decodeURIComponent(path.slice(8)) } catch { return '' }
}
export function matches(r: Row, text: string) {
  const all = [r.insured, r.broker, r.subject, r.sender, r.policy_ref, r.why, r.owner?.name].join(' ').toLowerCase()
  return text.toLowerCase().split(/\s+/).every(word => all.includes(word))
}
export const MINE = { assistant: 'To check', underwriter: 'To decide', senior: 'Referred to me', compliance: 'All records' }
export const mine = (rows: Row[], me: Persona) => me.role === 'compliance' ? rows : rows.filter(r => r.yours)
