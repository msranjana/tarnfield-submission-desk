import { UserRound } from 'lucide-react'
import { useState } from 'react'
import { age, api, day, daysUntil, OUTCOME, Persona, Queue, Row, usd } from './api'
import { go, matches, MINE, mine, STAGES } from './nav'

const EMPTY = {
  assistant: 'Nothing to check. New submissions appear here once the agents have read them.',
  underwriter: 'Nothing to decide. Submissions appear here when an assistant passes them on, or straight away if they are outside appetite.',
  senior: 'No referrals waiting.', compliance: 'No submissions yet.',
}

function Table({ rows, record, me }: { rows: Row[]; record: boolean; me: Persona }) {
  return (
    <div className="scroll"><table className="queue">
      <thead><tr><th>Insured</th><th>Where it stands</th><th>Agents suggest</th><th className="num">Insured value</th><th>Cover starts</th><th className="num">Received</th></tr></thead>
      <tbody>{rows.map(r => {
        const to = `/${record ? 'record' : 'submission'}/${r.id}`, left = daysUntil(r.effective_date)
        return (
          <tr key={r.id} onClick={() => go(to)}>
            <td><a href={to} onClick={e => { e.preventDefault(); e.stopPropagation(); go(to) }}>{r.insured || r.subject}</a><small>{r.broker || r.sender}{r.policy_ref && <span className="mono">{r.policy_ref}</span>}</small></td>
            <td className={`state ${r.status}`}>{r.why}{r.owner && <small className="owner"><UserRound size={13} strokeWidth={1.5} aria-hidden />{r.owner.id === me.id ? 'You are working on this' : `${r.owner.name} is working on this`}</small>}</td>
            <td>{r.status !== 'processing' && r.recommendation && <span className={`verdict ${r.recommendation}`}>{OUTCOME[r.recommendation]}</span>}</td>
            <td className="num">{usd(r.tiv)}</td>
            <td className="nowrap">{day(r.effective_date)}{left != null && left >= 0 && r.status !== 'decided' && <small className={left <= 30 ? 'soon' : ''}>in {left} day{left === 1 ? '' : 's'}</small>}</td>
            <td className="num nowrap">{age(r.received_at)} ago</td>
          </tr>
        )
      })}</tbody>
    </table></div>
  )
}

function Totals({ rows, me }: { rows: Row[]; me: Persona }) {
  const count = (f: (r: Row) => boolean) => rows.filter(f).length
  const oldest = rows.reduce<string | null>((o, r) => !o || r.received_at < o ? r.received_at : o, null)
  const wait: [string, string | number] = ['Longest wait', oldest ? age(oldest) : 'None']
  const outside = count(r => r.recommendation === 'decline')
  const figures: Record<Persona['role'], [string, string | number][]> = {
    assistant: [['Waiting', rows.length], ['With items to settle', count(r => r.why.includes('settle'))], ['Ready to pass on', count(r => r.why.startsWith('Nothing missing'))], wait],
    underwriter: [['Waiting', rows.length], ['Agents suggest declining', outside], ['Above your authority', count(r => (r.tiv ?? 0) > me.authority)], wait],
    senior: [['Waiting', rows.length], ['Total insured value', usd(rows.reduce((n, r) => n + (r.tiv ?? 0), 0))], wait],
    compliance: [['Submissions', rows.length], ['Decided', count(r => r.status === 'decided')], ['In progress', count(r => r.status !== 'decided')]],
  }
  return <dl className="totals">{figures[me.role].map(([label, n]) => <div key={label}><dt>{label}</dt><dd>{n}</dd></div>)}</dl>
}

function Upload({ onDone }: { onDone: () => void }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <form className="upload" onSubmit={async e => {
      e.preventDefault(); setBusy(true); setError('')
      try { await api('/submissions', new FormData(e.currentTarget)); onDone() } catch (e) { setError((e as Error).message); setBusy(false) }
    }}>
      <h2>Add a submission</h2>
      <div className="pair">
        <label>Subject<input name="subject" required minLength={3} placeholder="New submission: insured name" /></label>
        <label>Broker’s email<input name="sender" required minLength={3} placeholder="name@broker.example" /></label>
      </div>
      <label>Covering note (optional)<textarea name="note" rows={3} /></label>
      <label>Files<input type="file" name="files" multiple required accept=".pdf,.xlsx,.csv,.txt" /></label>
      <p className="hint">PDF, XLSX, CSV or TXT, up to 8 files. This is a demonstration, so please use invented data only.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? 'Adding' : 'Add submission'}</button>
    </form>
  )
}

export function QueuePage({ me, data, loadError, reload, stage, search }: { me: Persona; data: Queue | null; loadError: string; reload: () => void; stage?: string; search: string }) {
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const picked = STAGES.find(s => s.key === stage)
  const compliance = me.role === 'compliance'
  const problem = error || loadError
  if (!data) return <main className="page">{problem && <p className="error">{problem}</p>}</main>
  const rows = search ? data.items.filter(r => matches(r, search)) : picked ? data.items.filter(r => picked.statuses.includes(r.status)) : mine(data.items, me)
  const newestFirst = compliance || !!search || picked?.key === 'decided'
  const shown = newestFirst ? [...rows].reverse() : rows
  return (
    <main className="page">
      <div className="title">
        <h1>{search ? `${rows.length} result${rows.length === 1 ? '' : 's'} for “${search}”` : picked ? picked.label : MINE[me.role]}</h1>
        {!compliance && !search && <div className="actions">
          <button onClick={() => setAdding(!adding)}>{adding ? 'Cancel' : 'Add a submission'}</button>
          {data.more_samples && <button onClick={() => api('/inbox/next', {}).then(() => { setError(''); reload(); go('/stage/agents') }, e => setError(e.message))}>Receive next sample email</button>}
        </div>}
      </div>
      {problem && <p className="error" role="alert">{problem}</p>}
      {!data.agents_ready && <p className="notice">The agents are not connected, so new submissions will be passed to a person unread.</p>}
      {data.agents_ready && data.runs_left < 5 && <p className="notice">The daily limit on agent runs is nearly used up. New submissions may be passed to a person unread.</p>}
      {adding && <Upload onDone={() => { setAdding(false); reload(); go('/stage/agents') }} />}
      {!picked && !search && rows.length > 0 && <Totals rows={rows} me={me} />}
      {shown.length ? <Table rows={shown} record={compliance} me={me} /> : <p className="empty">{search ? 'Search looks at the insured, broker, email subject, policy system reference and the people involved.' : picked ? 'No submissions at this stage.' : EMPTY[me.role]}</p>}
    </main>
  )
}
