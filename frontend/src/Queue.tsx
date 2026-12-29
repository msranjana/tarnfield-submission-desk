import { ArrowDown, ArrowUp, UserRound } from 'lucide-react'
import { useState } from 'react'
import { age, api, day, daysUntil, OUTCOME, Persona, Queue, Row, usd } from './api'
import { Link } from './Link'
import { go, matches, MINE, mine, STAGES } from './nav'

const EMPTY = {
  assistant: 'Nothing to check. New submissions appear here once the agents have read them.',
  underwriter: 'Nothing to decide. Submissions appear here when an assistant passes them on, or straight away if they are outside appetite.',
  senior: 'No referrals waiting.', compliance: 'No submissions yet.',
}

type Column = 'insured' | 'why' | 'recommendation' | 'tiv' | 'effective_date' | 'received_at'
const COLUMNS: [Column, string, boolean][] = [['insured', 'Insured', false], ['why', 'Where it stands', false], ['recommendation', 'Agents suggest', false],
  ['tiv', 'Insured value', true], ['effective_date', 'Cover starts', false], ['received_at', 'Received', true]]
const DAY = 86400000

function Table({ rows, record, me }: { rows: Row[]; record: boolean; me: Persona }) {
  const [sort, setSort] = useState<{ by: Column; down: boolean } | null>(null)
  if (sort) rows = [...rows].sort((a, b) => {
    const x = a[sort.by] || null, y = b[sort.by] || null
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1
    return (typeof x === 'number' ? x - (y as number) : String(x).localeCompare(String(y))) * (sort.down ? -1 : 1)
  })
  return (
    <div className="scroll"><table className="queue">
      <thead><tr>{COLUMNS.map(([by, label, num]) => <th key={by} className={num ? 'num' : ''} aria-sort={sort?.by === by ? sort.down ? 'descending' : 'ascending' : undefined}>
        <button onClick={() => setSort(sort?.by !== by ? { by, down: false } : sort.down ? null : { by, down: true })}>{label}{sort?.by === by && (sort.down ? <ArrowDown size={13} aria-hidden /> : <ArrowUp size={13} aria-hidden />)}</button></th>)}</tr></thead>
      <tbody>{rows.map(r => {
        const to = `/${record ? 'record' : 'submission'}/${r.id}`, left = daysUntil(r.effective_date)
        return (
          <tr key={r.id} onClick={e => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey) go(to) }}>
            <td><Link to={to}>{r.insured || r.subject}</Link><small>{r.broker || r.sender}{r.policy_ref && <span className="mono">{r.policy_ref}</span>}</small></td>
            <td className={`state ${r.status}`}>{r.why}{r.owner && <small className="owner"><UserRound size={13} strokeWidth={1.5} aria-hidden />{r.owner.id === me.id ? 'You are working on this' : `${r.owner.name} is working on this`}</small>}</td>
            <td>{r.status !== 'processing' && r.recommendation && <span className={`verdict ${r.recommendation}`}>{OUTCOME[r.recommendation]}</span>}</td>
            <td className="num">{usd(r.tiv)}</td>
            <td className="nowrap">{day(r.effective_date)}{left != null && left >= 0 && r.status !== 'decided' && <small className={left <= 30 ? 'soon' : ''}>in {left} day{left === 1 ? '' : 's'}</small>}</td>
            <td className="num nowrap">{age(r.received_at)} ago{!r.first_response_at && r.status !== 'decided' && Date.now() - Date.parse(r.received_at) > DAY && <small className="soon">Broker not answered</small>}</td>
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
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [outcome, setOutcome] = useState('')
  const picked = STAGES.find(s => s.key === stage)
  const compliance = me.role === 'compliance'
  const problem = error || loadError
  if (!data) return <main className="page">{problem ? <p className="error">{problem}</p> : <p className="loading" role="status">Loading submissions</p>}</main>
  const all = search ? data.items.filter(r => matches(r, search)) : picked ? data.items.filter(r => picked.statuses.includes(r.status)) : mine(data.items, me)
  const rows = !outcome ? all : all.filter(r => outcome === 'differs' ? r.differs : outcome === 'open' ? r.status !== 'decided' : r.outcome === outcome)
  const receive = (key: string) => {
    setBusy(true)
    api('/inbox/next', { key }).then(() => { setError(''); reload(); go('/stage/agents') }, e => { setError(e.message); setBusy(false) })
  }
  const newestFirst = compliance || !!search || picked?.key === 'decided'
  const shown = newestFirst ? [...rows].reverse() : rows
  return (
    <main className="page">
      <div className="title">
        <h1>{search ? `${rows.length} result${rows.length === 1 ? '' : 's'} for “${search}”` : picked ? picked.label : MINE[me.role]}</h1>
        {!compliance && !search && <div className="actions">
          <button aria-expanded={adding} onClick={() => { setAdding(!adding); setPicking(false) }}>{adding ? 'Cancel' : 'Add a submission'}</button>
          <button aria-expanded={picking} onClick={() => { setPicking(!picking); setAdding(false) }}>{picking ? 'Close samples' : 'Receive a sample email'}</button>
        </div>}
        {compliance && <label className="filter">Show<select value={outcome} onChange={e => setOutcome(e.target.value)}>
          <option value="">Every submission</option><option value="quote">Decided to quote</option><option value="decline">Declined</option>
          <option value="differs">Decided differently from the agents</option><option value="open">Not decided yet</option></select></label>}
      </div>
      {problem && <p className="error" role="alert">{problem}</p>}
      {!data.agents_ready && <p className="notice">The agents are not connected, so new submissions will be passed to a person unread.</p>}
      {data.agents_ready && data.runs_left < 5 && <p className="notice">The daily limit on agent runs is nearly used up. New submissions may be passed to a person unread.</p>}
      {adding && <Upload onDone={() => { setAdding(false); reload(); go('/stage/agents') }} />}
      {picking && <section className="upload samples"><h2>Sample emails</h2><p className="hint">Each arrives as a fresh copy and goes to the real agents, which takes about a minute.</p>
        <ul>{data.samples.map(x => <li key={x.key}><span>{x.subject}{x.received > 0 && <small>Received {x.received === 1 ? 'once' : `${x.received} times`}</small>}</span>
          <button disabled={busy} aria-label={`Receive ${x.subject}`} onClick={() => receive(x.key)}>Receive</button></li>)}</ul></section>}
      {!picked && !search && rows.length > 0 && <Totals rows={rows} me={me} />}
      {shown.length ? <Table rows={shown} record={compliance} me={me} /> : <p className="empty">{outcome ? 'No submissions match this filter.' : search ? 'Search looks at the insured, broker, email subject, policy system reference and the people involved.' : picked ? 'No submissions at this stage.' : EMPTY[me.role]}</p>}
    </main>
  )
}
