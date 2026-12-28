import { useCallback, useEffect, useState } from 'react'
import { age, api, OUTCOME, Persona, Queue, Row, usd } from './api'
import { go } from './main'

const HEADING = { assistant: 'To check', underwriter: 'To decide', senior: 'Referred to you', compliance: '' }
const EMPTY = {
  assistant: 'Nothing to check. New submissions appear here once the agents have read them.',
  underwriter: 'Nothing to decide. Submissions appear here when an assistant passes them on, or straight away if they are outside appetite.',
  senior: 'No referrals waiting.', compliance: '',
}

function Table({ rows, record }: { rows: Row[]; record?: boolean }) {
  return (
    <div className="scroll"><table className="queue">
      <thead><tr><th>Insured</th><th>Where it stands</th><th className="num">Insured value</th><th>Effective</th><th>Agents suggest</th><th className="num">Received</th></tr></thead>
      <tbody>{rows.map(r => {
        const to = `/${record ? 'record' : 'submission'}/${r.id}`
        return (
          <tr key={r.id} onClick={() => go(to)}>
            <td><a href={to} onClick={e => { e.preventDefault(); e.stopPropagation(); go(to) }}>{r.insured || r.subject}</a><small>{r.broker || r.sender}</small></td>
            <td className={`st ${r.status}`}>{r.why}</td>
            <td className="num">{usd(r.tiv)}</td><td className="nowrap">{r.effective_date}</td>
            <td>{r.status !== 'processing' && r.recommendation ? OUTCOME[r.recommendation] : ''}</td>
            <td className="num nowrap">{age(r.received_at)} ago</td>
          </tr>
        )
      })}</tbody>
    </table></div>
  )
}

function Upload({ onDone }: { onDone: () => void }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <form className="panel upload" onSubmit={async e => {
      e.preventDefault(); setBusy(true); setError('')
      try { await api('/submissions', new FormData(e.currentTarget)); onDone() } catch (e) { setError((e as Error).message); setBusy(false) }
    }}>
      <h2>Add a submission</h2>
      <div className="pair">
        <label>Subject<input name="subject" required minLength={3} placeholder="New submission: insured name" /></label>
        <label>Broker's email<input name="sender" required minLength={3} placeholder="name@broker.example" /></label>
      </div>
      <label>Covering note (optional)<textarea name="note" rows={3} /></label>
      <label>Files<input type="file" name="files" multiple required accept=".pdf,.xlsx,.csv,.txt" /></label>
      <p className="hint">PDF, XLSX, CSV or TXT, up to 8 files. This is a demonstration, so please use invented data only.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? 'Adding' : 'Add submission'}</button>
    </form>
  )
}

export function QueuePage({ me }: { me: Persona }) {
  const [data, setData] = useState<Queue | null>(null)
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const load = useCallback(() => api<Queue>('/queue').then(d => { setData(d); setError('') }, e => setError(e.message)), [])
  useEffect(() => { load(); const t = setInterval(load, 4000); return () => clearInterval(t) }, [load])
  if (!data) return <main className="page">{error && <p className="error">{error}</p>}</main>

  const yours = data.items.filter(r => r.yours)
  const moving = data.items.filter(r => !r.yours && r.status !== 'decided')
  const done = data.items.filter(r => r.status === 'decided').reverse()
  const compliance = me.role === 'compliance'
  return (
    <main className="page">
      <div className="title">
        <h1>{compliance ? 'Submission records' : HEADING[me.role]}{!compliance && yours.length > 0 && <span> {yours.length}</span>}</h1>
        {!compliance && <div className="actions">
          <button onClick={() => setAdding(!adding)}>{adding ? 'Cancel' : 'Add a submission'}</button>
          {data.more_samples && <button onClick={() => api('/inbox/next', {}).then(load, e => setError(e.message))}>Receive next sample email</button>}
        </div>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {!data.agents_ready && <p className="notice">The agents are not connected, so new submissions will be passed to a person unread.</p>}
      {data.agents_ready && data.runs_left < 5 && <p className="notice">The daily limit on agent runs is nearly used up. New submissions may be passed to a person unread.</p>}
      {adding && <Upload onDone={() => { setAdding(false); load() }} />}
      {compliance ? (data.items.length ? <Table rows={[...data.items].reverse()} record /> : <p className="empty">No submissions yet.</p>) : <>
        {yours.length ? <Table rows={yours} /> : <p className="empty">{EMPTY[me.role]}</p>}
        {moving.length > 0 && <><h2 className="group">With someone else</h2><Table rows={moving} /></>}
        {done.length > 0 && <><h2 className="group">Decided</h2><Table rows={done} /></>}
      </>}
    </main>
  )
}
