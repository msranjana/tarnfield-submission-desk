import { Download, FileSearch, ShieldAlert, ShieldCheck, Server, UserRound } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, RecordData } from './api'
import { Link } from './Link'
import { Readable } from './Readable'

const kind = (role: string) => role === 'agent' ? 'agent' : role === 'system' ? 'system' : 'person'
const ICON = { agent: FileSearch, system: Server, person: UserRound }

export function RecordPage({ id }: { id: number }) {
  const [r, setR] = useState<RecordData | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { api<RecordData>(`/submissions/${id}/record`).then(setR, e => setError(e.message)) }, [id])
  if (!r) return <main className="page">{error ? <p className="error">{error}</p> : <p className="loading" role="status">Loading the record</p>}</main>
  const ok = r.integrity.intact
  const date = (iso: string) => new Date(iso).toLocaleDateString('en-US', { timeZone: 'UTC', year: 'numeric', month: 'long', day: 'numeric' })
  return (
    <main className="page record">
      <div className="title"><div><p className="crumb">Record of submission {r.submission.id}{r.submission.policy_ref && <span className="mono"> {r.submission.policy_ref}</span>}</p>
        <h1>{r.submission.insured || r.submission.subject}</h1></div>
        <div className="actions"><Link className="button" to={`/submission/${id}`}>Open submission</Link>
          <a className="button" href={`/api/submissions/${id}/record.pdf`}><Download size={16} strokeWidth={1.5} aria-hidden />Export PDF</a>
          <a className="button" href={`/api/submissions/${id}/record.json`}><Download size={16} strokeWidth={1.5} aria-hidden />Export JSON</a></div></div>
      <p className={`integrity ${ok ? '' : 'broken'}`} role="status">{ok ? <ShieldCheck size={18} strokeWidth={1.5} aria-hidden /> : <ShieldAlert size={18} strokeWidth={1.5} aria-hidden />}
        {ok ? `All ${r.integrity.entries} entries and ${r.integrity.documents} stored files match their fingerprints.` : `${r.integrity.broken_at ? `Entry ${r.integrity.broken_at} does not match its fingerprint` : r.integrity.altered_documents.length ? `Stored files differ from those received: ${r.integrity.altered_documents.join(', ')}` : 'The decision on the submission differs from the one recorded'}. Treat this record as altered.`}</p>
      <ol className="timeline">{r.events.map((e, i) => {
        const k = kind(e.role), Icon = ICON[k]
        const newDay = i === 0 || date(e.at) !== date(r.events[i - 1].at)
        return (
          <li key={e.seq} className={`${k} ${e.type}`}>
            {newDay && <h2>{date(e.at)}, times in UTC</h2>}
            <time dateTime={e.at}>{e.at.slice(11, 19)}</time>
            <i><Icon size={16} strokeWidth={1.5} aria-hidden /></i>
            <div><p><strong>{e.actor}</strong>{k === 'person' && <span className="hint"> {e.role}</span>}</p><p>{e.summary}</p>
              {e.data.differs_from_recommendation && <p className="notice">This differs from the agents’ suggestion, which was {e.data.decision.recommendation}.</p>}
              {Object.keys(e.data).length > 0 && <details><summary>Details</summary><Readable data={e.data} /></details>}</div>
          </li>
        )
      })}</ol>
      {r.agent_definitions.length > 0 && <section className="versions"><h2>Agent versions used</h2>
        {r.agent_definitions.map(a => <details key={a.sha256}><summary>{a.name[0].toUpperCase() + a.name.slice(1)} <span className="mono">{a.definition.model} {a.sha256.slice(0, 8)}</span>{a.unaltered ? '' : ' (altered)'}</summary><pre>{a.definition.instructions}</pre></details>)}</section>}
    </main>
  )
}
