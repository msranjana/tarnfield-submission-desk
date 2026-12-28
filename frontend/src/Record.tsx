import { useEffect, useState } from 'react'
import { api, RecordData } from './api'
import { go } from './main'

const stamp = (iso: string) => iso.slice(0, 19).replace('T', ' ')

export function RecordPage({ id }: { id: number }) {
  const [r, setR] = useState<RecordData | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { api<RecordData>(`/submissions/${id}/record`).then(setR, e => setError(e.message)) }, [id])
  if (!r) return <main className="page">{error && <p className="error">{error}</p>}</main>
  const ok = r.integrity.intact
  return (
    <main className="page narrow">
      <div className="title"><div><h1>Record: {r.submission.insured || r.submission.subject}</h1>
        <p className="meta">Submission {r.submission.id}{r.submission.policy_ref && ` · ${r.submission.policy_ref}`}</p></div>
        <div className="actions"><button onClick={() => go(`/submission/${id}`)}>Open submission</button>
          <a className="button" href={`/api/submissions/${id}/record.pdf`}>Export PDF</a><a className="button" href={`/api/submissions/${id}/record.json`}>Export JSON</a></div></div>
      <p className={ok ? 'integrity' : 'error'}>{ok ? `All ${r.integrity.entries} entries match their fingerprints. Nothing has been altered or removed between them.` : `Entry ${r.integrity.broken_at} does not match its fingerprint. Treat this record as altered.`}</p>
      <ol className="timeline">{r.events.map(e => (
        <li key={e.seq} className={e.type}>
          <time>{stamp(e.at)} UTC</time>
          <div><p><strong>{e.actor}</strong> {e.role !== 'agent' && e.role !== 'system' && <span className="hint">{e.role}</span>}</p><p>{e.summary}</p>
            {e.data.differs_from_recommendation && <p className="notice">This differs from the agents' suggestion, which was {e.data.decision.recommendation}.</p>}
            {Object.keys(e.data).length > 0 && <details><summary>Everything recorded</summary><pre>{JSON.stringify(e.data, null, 2)}</pre></details>}</div>
        </li>))}</ol>
      {r.agent_definitions.length > 0 && <section><h2>Agent versions used</h2>
        {r.agent_definitions.map(a => <details key={a.sha256}><summary>{a.name}, {a.definition.model}, version {a.sha256.slice(0, 8)}{a.unaltered ? '' : ' (altered)'}</summary><pre>{a.definition.instructions}</pre></details>)}</section>}
    </main>
  )
}
