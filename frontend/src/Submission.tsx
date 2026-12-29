import { ArrowLeft, Check as Tick, Circle, LoaderCircle, UserRound } from 'lucide-react'
import { ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { age, amount, api, Check, day, Doc, Evidence, Flag, Outcome, OUTCOME, Persona, Queue, Reason, Submission, usd, when } from './api'
import { EvidencePane } from './Evidence'
import { Link } from './Link'
import { useKept } from './nav'
import { Readable } from './Readable'

type Act = (path: string, body?: unknown, done?: string) => Promise<boolean>
type Edit = { kind: 'locations' | 'losses'; index: number | null } | null
type Show = (e: Evidence) => void

const KIND = { missing: 'Missing', conflict: 'Conflict', unverified: 'Not proven', unreadable: 'Cannot be read', warning: 'Look at this', question: 'Underwriter’s question' }
const TOOL: Record<string, string> = {
  search_appetite_guide: 'Appetite guide', check_policy_system: 'Policy system', get_location_hazards: 'Location hazards', get_loss_summary: 'Loss summary',
}
const MONEY = new Set(['annual_revenue', 'total_insured_value', 'gl_occurrence_limit', 'expiring_premium'])
const CHECK = { pass: 'Fits', refer: 'Refer', decline: 'Outside', unknown: 'Unknown' }

/** A place in a document, always drawn with the highlighter. */
function Source({ e, docs, show, children }: { e: Evidence; docs: Doc[]; show: Show; children?: React.ReactNode }) {
  const doc = docs.find(d => d.key === e.doc)
  const place = e.loc.split('!').pop()!.replace(/^p/, 'page ').replace(/^R/, 'row ').replace(/^L/, 'line ')
  return <button className="source" title={`${doc?.filename ?? e.doc}, ${place}`} aria-label={`Show source in ${doc?.filename ?? e.doc}, ${place}`} onClick={() => show(e)}>{children ?? place}</button>
}

function Item({ flag, s, act, edit }: { flag: Flag; s: Submission; act: Act; edit: (e: Edit) => void }) {
  const [value, setValue] = useState('')
  const [text, setText] = useState('')
  const [accepting, setAccepting] = useState(false)
  const url = `/submissions/${s.id}/flags/${encodeURIComponent(flag.id)}`
  const isFact = s.fields.some(f => f.field === flag.field)
  const table = flag.field === 'locations' ? 'locations' : flag.field === 'losses' ? 'losses' : null
  const at = /^(location|loss):(\d+)$/.exec(flag.id)
  const note = flag.kind === 'question' ? 'What the broker answered' : 'Why this can go ahead as it is'
  const inEmail = !!s.email && s.email.covers.includes(flag.id)
  return (
    <li className={`item ${flag.state}`}>
      <div><span className={`kind ${flag.kind}`}>{KIND[flag.kind]}</span> <strong>{flag.label}</strong><p>{flag.detail}</p></div>
      {flag.state === 'resolved' && <p className="settled">{flag.resolution?.value ? `${flag.resolution.value}, ` : ''}settled by {flag.resolution?.by}{flag.resolution?.note && ` (${flag.resolution.note})`}</p>}
      {flag.state === 'asked' && <p className="settled">Asked the broker</p>}
      {s.can.work && s.status === 'needs_check' && (flag.state !== 'open'
        ? <button className="quiet" onClick={() => act(url, { action: 'reopen' })}>Reopen</button>
        : <div className="settle">
          {flag.kind === 'unverified' && isFact && <button onClick={() => act(url, { action: 'accept' })}>{flag.options[0].value} is right</button>}
          {flag.kind === 'conflict' && flag.options.map(o => <button key={o.source} onClick={() => act(url, { action: 'set', value: o.value, note: o.source })}>Use {o.value}<small>{o.source}</small></button>)}
          {isFact && <form onSubmit={e => { e.preventDefault(); act(url, { action: 'set', value }) }}>
            <input aria-label={`Value for ${flag.label}`} placeholder="Enter a value" value={value} onChange={e => setValue(e.target.value)} /><button disabled={!value.trim()}>Save</button></form>}
          {at && <button onClick={() => edit({ kind: at[1] === 'loss' ? 'losses' : 'locations', index: Number(at[2]) - 1 })}>Correct the details</button>}
          {flag.id === 'locations' && <button onClick={() => edit({ kind: 'locations', index: null })}>Add a location</button>}
          {flag.id.startsWith('changed:') && table && <button onClick={() => act(`/submissions/${s.id}/rows/${table}`, { use_documents: true, note: 'Using the latest documents' })}>Use the latest documents</button>}
          {(!isFact || flag.kind === 'warning') && (accepting
            ? <form onSubmit={e => { e.preventDefault(); act(url, { action: 'accept', note: text }) }}>
              <input autoFocus aria-label={note} placeholder={note} value={text} onChange={e => setText(e.target.value)} /><button disabled={text.trim().length < 5}>Save</button></form>
            : <button onClick={() => setAccepting(true)}>{flag.kind === 'question' ? 'Enter the answer' : 'Settle with a note'}</button>)}
          {inEmail && !s.email!.sent_at && <span className="hint">or ask in the email below</span>}
        </div>)}
    </li>
  )
}

const MAIL = {
  reply: ['Tell the broker', 'Standard wording. Your reasons and Tarnfield’s guide are left out on purpose.', 'Send the decision'],
  reminder: ['Remind the broker', 'Standard wording.', 'Send reminder'],
}

function EmailBox({ s, act }: { s: Submission; act: Act }) {
  const email = s.email!
  const [subject, setSubject, dropSubject] = useKept(`subject:${s.id}:${email.subject}`, email.subject)
  const [body, setBody, dropBody] = useKept(`mail:${s.id}:${email.body.length}:${email.covers.join()}`, email.body)
  const settled = s.flags.filter(f => email.covers.includes(f.id) && f.state === 'resolved')
  if (email.covers.length > 0 && settled.length === email.covers.length) return null
  const [title, hint, button] = email.kind ? MAIL[email.kind] : ['Email to the broker',
    email.not_drafted ? 'A plain list, because the email agent was unavailable.' : email.covers.length ? 'Drafted by an agent.' : 'Standard wording.', 'Send to broker']
  return (
    <section>
      <h2>{title}</h2>
      <p className="hint">{hint} Nothing is sent until you send it. To {email.to}</p>
      {settled.length > 0 && <p className="notice">You have settled {settled.map(f => f.label.toLowerCase()).join(', ')} since this was drafted.{' '}
        <button className="quiet" onClick={() => act(`/submissions/${s.id}/email/redraft`, {})}>Draft again without it</button></p>}
      <label>Subject<input value={subject} onChange={e => setSubject(e.target.value)} /></label>
      <label>Message<textarea rows={email.kind ? 8 : 11} value={body} onChange={e => setBody(e.target.value)} /></label>
      <button className={email.kind === 'reply' ? 'primary' : ''} disabled={subject.trim().length < 3 || body.trim().length < 10}
        onClick={() => act(`/submissions/${s.id}/email/send`, { subject, body }, 'Sent to the broker.').then(ok => { if (ok) { dropSubject(); dropBody() } })}>{button}</button>
    </section>
  )
}

function Sent({ s }: { s: Submission }) {
  return <section><h2>Sent to the broker</h2>{s.sent.map((m, i) => <details key={i} className="sent" open={i === s.sent.length - 1}>
    <summary>{m.subject}<small>{m.sent_by}, {when(m.sent_at!)}</small></summary><pre className="mail">{m.body}</pre></details>)}</section>
}

/** A short form that opens in place. Every correction needs a note, because it goes on the record. */
function Reasoned({ label, button, min = 5, kept, onSave, onCancel, children }: { label: string; button: string; min?: number; kept: string; onSave: (text: string) => Promise<boolean>; onCancel: () => void; children?: ReactNode }) {
  const [text, setText, drop] = useKept(kept, '')
  return (
    <form className="inline" onSubmit={e => { e.preventDefault(); onSave(text).then(ok => { if (ok) { drop(); onCancel() } }) }}>
      {children}
      <label>{label}<textarea autoFocus={!children} rows={2} value={text} onChange={e => setText(e.target.value)} placeholder="This goes on the permanent record" /></label>
      <div className="actions"><button className="primary" disabled={text.trim().length < min}>{button}</button><button type="button" className="quiet" onClick={onCancel}>Cancel</button></div>
    </form>
  )
}

const COLUMNS: Record<'locations' | 'losses', [string, string][]> = {
  locations: [['address', 'Address'], ['city', 'City'], ['state', 'State'], ['occupancy', 'Used for'], ['construction', 'Construction'], ['year_built', 'Year built'],
    ['sprinklered', 'Sprinklers'], ['building_value', 'Building value'], ['contents_value', 'Contents value'], ['business_income_value', 'Business income']],
  losses: [['date', 'Date'], ['line', 'Line of cover'], ['cause', 'Cause'], ['paid', 'Paid'], ['reserved', 'Reserved'], ['status', 'Status']],
}
const CHOICES: Record<string, string[]> = { sprinklered: ['', 'Yes', 'No'], status: ['Open', 'Closed'] }

function RowForm({ s, edit, act, close }: { s: Submission; edit: NonNullable<Edit>; act: Act; close: () => void }) {
  const { kind, index } = edit, one = kind === 'locations' ? 'location' : 'claim'
  const [row, setRow] = useState<Record<string, string>>(() => {
    const was = index == null ? {} : (s[kind][index] ?? {}) as unknown as Record<string, string>
    return Object.fromEntries(COLUMNS[kind].map(([k]) => [k, was[k] ?? (k === 'status' ? 'Open' : '')]))
  })
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { box.current?.scrollIntoView({ block: 'center' }); box.current?.querySelector('input')?.focus() }, [])
  const save = (body: object, done: string) => (note: string) => act(`/submissions/${s.id}/rows/${kind}`, { index, note, ...body }, done)
  const [removing, setRemoving] = useState(false)
  const kept = `row:${s.id}:${kind}:${index}`
  return (
    <div ref={box} className="rowform"><h3>{index == null ? `Add a ${one}` : `Correct this ${one}`}</h3>
      {removing ? <Reasoned key="remove" kept={kept + ':remove'} label={`Why remove this ${one}?`} button={`Remove ${one}`} onSave={save({ row: null }, 'Removed.')} onCancel={close} />
        : <Reasoned kept={kept} label="How do you know?" button="Save" onSave={save({ row }, 'Saved, and the checks have run again.')} onCancel={close}>
          <div className="fields">{COLUMNS[kind].map(([k, label]) => <label key={k}>{label}{CHOICES[k]
            ? <select value={row[k]} onChange={e => setRow({ ...row, [k]: e.target.value })}>{[...new Set([...CHOICES[k], row[k]])].map(c => <option key={c} value={c}>{c || 'Not known'}</option>)}</select>
            : <input value={row[k]} onChange={e => setRow({ ...row, [k]: e.target.value })} />}</label>)}</div>
          {index != null && <p><button type="button" className="quiet" onClick={() => setRemoving(true)}>Remove this {one} instead</button></p>}
        </Reasoned>}
    </div>
  )
}

function FactForm({ s, field, act, close }: { s: Submission; field: string; act: Act; close: () => void }) {
  const f = s.fields.find(x => x.field === field)!
  const [value, setValue] = useState(f.value)
  return (
    <Reasoned kept={`fact:${s.id}:${field}`} label="How do you know?" button="Save" onCancel={close}
      onSave={note => act(`/submissions/${s.id}/facts/${field}`, { value, note }, 'Saved, and the checks have run again.')}>
      <label>{f.label}{field === 'effective_date' && ', as YYYY-MM-DD'}{field === 'operations' ? <textarea autoFocus rows={3} value={value} onChange={e => setValue(e.target.value)} />
        : <input autoFocus value={value} onChange={e => setValue(e.target.value)} />}</label>
    </Reasoned>
  )
}

function LossRunsForm({ s, act, close }: { s: Submission; act: Act; close: () => void }) {
  const [years, setYears] = useState('5')
  return (
    <Reasoned kept={`runs:${s.id}`} label="Which document, and what does it show?" button="Confirm loss runs" onCancel={close}
      onSave={note => act(`/submissions/${s.id}/loss-runs`, { years: Number(years), note }, 'Loss runs confirmed.')}>
      <label>Years covered by the carrier loss runs<input autoFocus type="number" min={1} max={20} required value={years} onChange={e => setYears(e.target.value)} /></label>
    </Reasoned>
  )
}

function Files({ s, act }: { s: Submission; act: Act }) {
  return (
    <section>
      <h2>{s.status === 'awaiting_broker' ? 'Broker has replied' : 'New documents'}</h2>
      <p className="hint">New files are read together with the earlier ones, and the checks run again.{(s.status === 'ready' || s.status === 'referred') && ' This brings the submission back from underwriting to the assistants.'}</p>
      <div className="actions">
        {s.can.sample_reply && <button onClick={() => act(`/submissions/${s.id}/sample-reply`, {})}>Receive the sample reply</button>}
        <label className="filebutton">Add files<input type="file" multiple accept=".pdf,.xlsx,.csv,.txt" onChange={e => {
          if (!e.target.files?.length) return
          const form = new FormData()
          for (const f of e.target.files) form.append('files', f)
          act(`/submissions/${s.id}/documents`, form)
        }} /></label>
      </div>
    </section>
  )
}

function Reasons({ title, items, s, show }: { title: string; items: Reason[]; s: Submission; show: Show }) {
  if (!items.length) return null
  const basis = (r: Reason) => {
    const [kind, ref] = r.basis.split(/:(.*)/)
    if (!r.basis_ok) return <span className="hint">No source given</span>
    if (kind === 'guide') return <span className="hint">Guide {ref}</span>
    if (kind === 'tool') return <span className="hint">{TOOL[ref] ?? ref}</span>
    const fact = s.fields.find(f => f.field === ref)
    return fact?.quote ? <Source e={fact} docs={s.documents} show={show}>{fact.label}</Source> : <span className="hint">Submission</span>
  }
  return <div><h3>{title}</h3><ul className="reasons">{items.map((r, i) => <li key={i}>{r.point} {basis(r)}</li>)}</ul></div>
}

function Brief({ s, show }: { s: Submission; show: Show }) {
  const a = s.assessment
  const order = { decline: 0, refer: 1, unknown: 2, pass: 3 }
  const checks = [...s.checks].sort((x, y) => order[x.status] - order[y.status])
  const raised = checks.filter(c => c.status !== 'pass'), fits = checks.filter(c => c.status === 'pass')
  return (
    <>
      {a && <section className="brief">
        <h2>Agents suggest</h2>
        <p className={`suggest ${a.recommendation}`}>{OUTCOME[a.recommendation]}</p>
        <p className="lead">{a.summary}</p>
        {a.forced_by.length > 0 && <p className="notice">The analyst agent suggested {a.agent_recommendation}. A fixed appetite rule changed it. {a.forced_by.join('. ')}.</p>}
        <div className="pair"><Reasons title="In favour" items={a.reasons_for} s={s} show={show} /><Reasons title="Concerns" items={a.concerns} s={s} show={show} /></div>
        {a.questions.length > 0 && <><h3>Worth asking</h3><ul className="reasons">{a.questions.map((q, i) => <li key={i}>{q}</li>)}</ul></>}
      </section>}
      {checks.length > 0 && <section><h2>Appetite checks</h2>
        {raised.length > 0 && <table className="plain checks"><tbody>{raised.map((c: Check) => <tr key={c.id}><td><span className={`verdict ${c.status}`}>{CHECK[c.status]}</span></td><th>{c.label}</th><td>{c.detail}</td><td className="hint nowrap">Guide {c.section}</td></tr>)}</tbody></table>}
        {fits.length > 0 && <ul className="fits" aria-label="Checks that fit">{fits.map(c => <li key={c.id}><Tick size={16} strokeWidth={1.5} aria-label="Fits" /><span>{c.label}<small>{c.detail}</small></span></li>)}</ul>}</section>}
    </>
  )
}

const docName = (s: Submission, e: Evidence) => s.documents.find(d => d.key === e.doc)?.filename.replace(/\.\w+$/, '') ?? e.doc

function Facts({ s, show, act, editing, edit }: { s: Submission; show: Show; act: Act; editing: Edit; edit: (e: Edit) => void }) {
  const [field, setField] = useState('')
  const [runs, setRuns] = useState(false)
  const can = s.can.edit
  const origin = (r: Evidence & { verified: boolean; by?: string; note?: string }) => r.by ? <span className="byperson" title={r.note}>{r.by}</span>
    : r.verified ? <Source e={r} docs={s.documents} show={show} /> : <span className="unproven">Not proven</span>
  const form = (kind: 'locations' | 'losses') => can && (editing?.kind === kind
    ? <RowForm key={kind + editing.index} s={s} edit={editing} act={act} close={() => edit(null)} />
    : <button className="add" onClick={() => edit({ kind, index: null })}>Add a {kind === 'locations' ? 'location' : 'claim'}</button>)
  const fix = (kind: 'locations' | 'losses', index: number, what: string) => can && <button className="quiet" aria-label={`Correct ${what}`} onClick={() => edit({ kind, index })}>Correct</button>
  if (!s.fields.length) return null
  const history = s.loss_history!, claims = !!history.by, sum = s.loss_summary!
  return (
    <>
      <section><h2>{s.by_hand ? 'Details entered by hand' : 'What the submission says'}</h2>
        <table className="plain facts"><tbody>{s.fields.map(f => field === f.field && can ? <tr key={f.field}><td colSpan={4}><FactForm s={s} field={field} act={act} close={() => setField('')} /></td></tr> : (
          <tr key={f.field}><th>{f.label}</th><td>{f.value ? (MONEY.has(f.field) ? amount(f.value) : f.field === 'effective_date' ? day(f.value) : f.value) : <span className="hint">Not found</span>}
            {f.correction && f.correction.value !== f.agent_value && <small>Set by {f.correction.by}{!s.by_hand && `. The agent read ${f.agent_value || 'nothing'}`}{f.correction.note && `. ${f.correction.note}`}</small>}</td>
            <td className="nowrap">{f.quote && f.agent_value && (f.verified ? <Source e={f} docs={s.documents} show={show}>{docName(s, f)}</Source> : <span className="unproven">{f.correction ? 'Confirmed by a person' : 'Not proven'}</span>)}</td>
            {can && <td><button className="quiet" aria-label={`${f.value ? 'Correct' : 'Enter'} ${f.label}`} onClick={() => setField(f.field)}>{f.value ? 'Correct' : 'Enter'}</button></td>}</tr>
        ))}</tbody></table></section>
      {(s.locations.length > 0 || can) && <section><h2>Locations <span>{s.locations.length || ''}</span></h2>
        {s.locations.length > 0 && <div className="scroll"><table className="plain rows"><thead><tr><th>Location</th><th>Construction</th><th>Built</th><th>Sprinklers</th><th className="num">Building</th><th className="num">Contents</th><th className="num">Income</th><th /></tr></thead>
          <tbody>{s.locations.map((l, i) => <tr key={i}><td>{[l.address, l.city, l.state].filter(Boolean).join(', ')}<small>{l.occupancy}</small></td><td>{l.construction}</td><td>{l.year_built || <span className="unproven">Missing</span>}</td><td>{l.sprinklered || <span className="unproven">Missing</span>}</td>
            <td className="num">{amount(l.building_value)}</td><td className="num">{amount(l.contents_value)}</td><td className="num">{amount(l.business_income_value)}</td>
            <td className="origin">{origin(l)}{fix('locations', i, l.address || l.city)}</td></tr>)}</tbody></table></div>}
        {form('locations')}</section>}
      <section><h2>Claims history</h2>
        {history.status === 'provided'
          ? <p>{sum.claims ? `${sum.claims} claim${sum.claims === 1 ? '' : 's'}, ${usd(sum.incurred)} incurred over ${sum.years_covered} years${sum.open_claims ? `, ${sum.open_claims} open` : ''}.` : `No claims in ${sum.years_covered} years.`}
            {sum.approx_loss_ratio != null && ` About ${Math.round(sum.approx_loss_ratio * 100)}% of premium, assuming the expiring premium applied each year.`} {history.verified && <Source e={history} docs={s.documents} show={show}>{docName(s, history)}</Source>}</p>
          : <p>{history.status === 'stated_none' ? 'The broker says there are no losses, but sent no loss runs.' : 'No loss runs were sent.'} {history.verified && <Source e={history} docs={s.documents} show={show}>{docName(s, history)}</Source>}</p>}
        {s.losses.length > 0 && <div className="scroll"><table className="plain rows"><thead><tr><th>Date</th><th>Line</th><th>Cause</th><th className="num">Paid</th><th className="num">Reserved</th><th>Status</th><th /></tr></thead>
          <tbody>{s.losses.map((l, i) => <tr key={i}><td className="nowrap">{l.date}</td><td>{l.line}</td><td>{l.cause}</td><td className="num">{amount(l.paid)}</td><td className="num">{amount(l.reserved)}</td><td>{l.status}</td>
            <td className="origin">{origin(l)}{fix('losses', i, `claim of ${l.date}`)}</td></tr>)}</tbody></table></div>}
        {claims && <p className="hint">{history.by} confirmed the loss runs.</p>}
        {can && (runs ? <LossRunsForm s={s} act={act} close={() => setRuns(false)} /> : <div className="actions">{form('losses')}{history.status !== 'provided' && <button className="add" onClick={() => setRuns(true)}>I have read the loss runs myself</button>}</div>)}
      </section>
      {s.assessment && <details className="lookups"><summary>What the analyst agent looked up ({s.assessment.looked_up.length})</summary>
        {s.assessment.looked_up.map((l, i) => <div key={i}><h3>{TOOL[l.tool] ?? l.tool} <span className="hint">{Object.values(l.args).join(', ')}</span></h3><Readable data={l.result} /></div>)}</details>}
    </>
  )
}

function DecisionBar({ s, act }: { s: Submission; act: Act }) {
  const [choice, setChoice] = useState<Outcome | 'ask' | 'return' | null>(null)
  const [reason, setReason, drop] = useKept(`reason:${s.id}`, '')
  const [asked, setAsked] = useState<string[]>([])
  const block = s.can.quote_block
  const suggested = s.assessment?.recommendation
  const waiting = s.flags.filter(f => f.state !== 'resolved')
  return (
    <div className="bar">
      <div className="choices">
        <button disabled={!!block} aria-pressed={choice === 'quote'} onClick={() => setChoice('quote')}>Quote</button>
        <button aria-pressed={choice === 'decline'} onClick={() => setChoice('decline')}>Decline</button>
        {s.can.refer && <button aria-pressed={choice === 'refer'} onClick={() => setChoice('refer')}>Refer</button>}
        {(s.can.ask || s.can.return) && <span className="gap" />}
        {s.can.ask && <button aria-pressed={choice === 'ask'} onClick={() => setChoice('ask')}>Ask the broker</button>}
        {s.can.return && <button aria-pressed={choice === 'return'} onClick={() => setChoice('return')}>Return to {s.decision?.by.split(' ')[0]}</button>}
        {block && <span className="hint">You cannot quote this. {block}.</span>}
      </div>
      {choice === 'return' && <Reasoned kept={`return:${s.id}`} min={15} label={`What should ${s.decision?.by} do?`} button={`Return to ${s.decision?.by}`} onCancel={() => setChoice(null)}
        onSave={reason => act(`/submissions/${s.id}/return`, { reason }, 'Returned.')} />}
      {choice === 'ask' && <form onSubmit={e => { e.preventDefault(); act(`/submissions/${s.id}/ask`, { questions: [...asked, reason].filter(q => q.trim().length >= 5) }, 'Sent to the assistants, with an email being drafted.').then(ok => ok && drop()) }}>
        <p className="hint">This goes back to the assistants, who check and send the email. No decision is recorded.</p>
        {s.assessment?.questions.map(q => <label key={q} className="tick"><input type="checkbox" checked={asked.includes(q)} onChange={() => setAsked(asked.includes(q) ? asked.filter(x => x !== q) : [...asked, q])} />{q}</label>)}
        <label>{s.assessment?.questions.length ? 'Something else' : 'Your question'}<textarea rows={2} value={reason} onChange={e => setReason(e.target.value)} /></label>
        <div className="actions"><button className="primary" disabled={!asked.length && reason.trim().length < 5}>Ask for this</button><button type="button" className="quiet" onClick={() => setChoice(null)}>Cancel</button></div>
      </form>}
      {choice && choice !== 'ask' && choice !== 'return' && <form onSubmit={e => { e.preventDefault(); act(`/submissions/${s.id}/decision`, { decision: choice, reason }, { quote: 'Decision to quote recorded. Now tell the broker.', decline: 'Decline recorded. Now tell the broker.', refer: 'Referred to a senior underwriter.' }[choice]).then(ok => ok && drop()) }}>
        <label>{suggested && suggested !== choice && s.status !== 'referred' ? `The agents suggested ${suggested}. Why ${choice}?` : `Why ${choice}?`}
          <textarea autoFocus rows={3} value={reason} onChange={e => setReason(e.target.value)} placeholder="Your reason goes on the permanent record" /></label>
        {waiting.length > 0 && <p className="hint">Not settled: {waiting.map(f => f.label).join(', ')}</p>}
        <div className="actions"><button className="primary" disabled={reason.trim().length < 15}>{{ quote: 'Record decision to quote', decline: 'Record decline', refer: 'Refer to a senior underwriter' }[choice]}</button>
          <button type="button" className="quiet" onClick={() => setChoice(null)}>Cancel</button></div>
      </form>}
    </div>
  )
}

const STEPS = [
  { stage: 'Reading the documents', name: 'Reader', does: 'Records each fact with the passage it came from' },
  { stage: 'Checking appetite and risk', name: 'Risk analyst', does: 'Looks up the appetite guide, policy system, hazards and claims' },
  { stage: 'Drafting questions for the broker', name: 'Broker correspondent', does: 'Drafts an email if anything is missing' },
]

function Progress({ s }: { s: Submission }) {
  const at = STEPS.findIndex(x => x.stage === s.stage)
  const read = s.fields.filter(f => f.agent_value), proven = read.filter(f => f.verified).length
  return (
    <section className="progress" role="status">
      <h2>{at < 0 ? 'Waiting for an agent' : 'Agents are preparing this'}</h2>
      <ol>{STEPS.map((x, i) => (
        <li key={x.name} className={i < at ? 'done' : i === at ? 'now' : ''}>
          {i < at ? <Tick size={18} strokeWidth={1.5} aria-label="Done" /> : i === at ? <LoaderCircle className="spin" size={18} strokeWidth={1.5} aria-label="Working" /> : <Circle size={18} strokeWidth={1.5} aria-label="Not started" />}
          <div><strong>{x.name}</strong><p>{i === 0 && at > 0 && read.length > 0 ? <><mark>{proven} of {read.length} values</mark> matched to their place in the documents</> : x.does}</p></div>
        </li>))}</ol>
      <p className="hint">This usually takes about a minute. You can leave this page and come back.</p>
    </section>
  )
}

export function SubmissionPage({ id, me, queue, onChange }: { id: number; me: Persona; queue: Queue | null; onChange: () => void }) {
  const [s, setS] = useState<Submission | null>(null)
  const [error, setError] = useState('')
  const [target, setTarget] = useState<Evidence | null>(null)
  const [saving, setSaving] = useState(false)
  const [done, setDone] = useState('')
  const [editing, setEditing] = useState<Edit>(null)
  const [reopening, setReopening] = useState(false)
  const load = useCallback(() => api<Submission>(`/submissions/${id}`).then(setS, e => setError(e.message)), [id])
  useEffect(() => { load() }, [load])
  const busy = s?.status === 'processing' || !!s?.stage
  useEffect(() => { if (!busy) onChange() }, [busy, onChange])
  useEffect(() => { if (busy) { const t = setInterval(load, 2000); return () => clearInterval(t) } }, [busy, load])
  // A colleague's change shows up in the queue first, so follow it.
  const row = queue?.items.find(r => r.id === id), mark = row && `${row.why}|${row.owner?.id}|${row.status}`
  const seen = useRef(mark)
  useEffect(() => { if (seen.current && mark && mark !== seen.current && !busy && !saving) load(); seen.current = mark }, [mark, busy, saving, load])
  if (!s) return <main className="page">{error ? <><h1>This submission could not be opened</h1><p className="error">{error}</p><Link to="/">Go to your queue</Link></> : <p className="loading" role="status">Loading the submission</p>}</main>

  const act: Act = async (path, body = {}, message = '') => {
    setError(''); setDone(''); setSaving(true)
    try { await api(path, body); await load(); onChange(); setDone(message); return true } catch (e) { await load(); setError((e as Error).message); return false } finally { setSaving(false) }
  }
  const show: Show = e => setTarget({ doc: e.doc, loc: e.loc, quote: e.quote })
  const open = s.flags.filter(f => f.state === 'open').length
  const next = queue?.items.find(r => r.yours && r.id !== id && (!r.owner || r.owner.id === me.id))
  const facts = <Facts s={s} show={show} act={act} editing={editing} edit={setEditing} />, brief = <Brief s={s} show={show} />
  return (
    <main className="split">
      <fieldset className={saving ? 'file saving' : 'file'} disabled={saving} aria-busy={saving}>
        <header className="filehead">
          <div className="crumbs"><Link className="quiet" to="/"><ArrowLeft size={16} strokeWidth={1.5} aria-hidden />Back to queue</Link>
            <Link className="quiet" to={`/record/${s.id}`}>Full record</Link></div>
          <h1>{s.insured || s.subject}</h1>
          <dl>
            <div><dt>Insured value</dt><dd>{usd(s.tiv) || 'Not known yet'}</dd></div>
            <div><dt>Cover starts</dt><dd>{day(s.effective_date) || 'Not known yet'}</dd></div>
            <div><dt>Broker</dt><dd>{s.broker || s.sender}</dd></div>
            {s.policy_ref && <div><dt>Policy system</dt><dd className="mono">{s.policy_ref}</dd></div>}
          </dl>
          {(s.owner || s.can.take) && <div className={`holder ${s.owner && s.owner.id !== me.id ? 'other' : ''}`}>
            <UserRound size={16} strokeWidth={1.5} aria-hidden />
            <span>{!s.owner ? 'Nobody is working on this' : s.owner.id === me.id ? 'You are working on this' : `${s.owner.name} has been working on this since ${when(s.owner.at)}`}</span>
            {s.can.take && <button onClick={() => act(`/submissions/${s.id}/${s.owner?.id === me.id ? 'release' : 'take'}`)}>{!s.owner ? 'Start work' : s.owner.id === me.id ? 'Put back' : 'Take over'}</button>}
          </div>}
        </header>

        {s.status === 'processing' ? <Progress s={s} /> : <>
          {s.problem && <section className="problem"><h2>{s.status === 'manual' ? 'The agents could not prepare this' : 'The agents have no suggestion'}</h2><p>{s.problem}</p>{s.can.enter && <div className="actions">
            <button className="primary" onClick={() => act(`/submissions/${s.id}/enter`)}>{s.fields.length ? 'Continue without the agents' : 'Enter the details by hand'}</button><button onClick={() => act(`/submissions/${s.id}/retry`)}>Try the agents again</button></div>}</section>}
          {s.sent_back && s.status !== 'decided' && <section className="decided"><h2>{s.sent_back.kind === 'returned' ? 'Returned' : 'Reopened'} by {s.sent_back.by}</h2><p>{s.sent_back.note}</p><p className="hint">{when(s.sent_back.at)}</p></section>}
          {s.decision && <section className="decided"><h2>{{ quote: 'Quote', decline: 'Declined', refer: 'Referred' }[s.decision.decision]}, {s.decision.by}</h2><p>{s.decision.reason}</p><p className="hint">{when(s.decision.at)}</p>
            {s.decision.referred_from && <p className="hint">Referred by {s.decision.referred_from.by}: {s.decision.referred_from.reason}</p>}
            {s.can.reopen && (reopening ? <Reasoned kept={`reopen:${s.id}`} min={15} label="Why reopen this?" button="Reopen" onCancel={() => setReopening(false)} onSave={reason => act(`/submissions/${s.id}/reopen`, { reason }, 'Reopened. The earlier decision stays on the record.')} />
              : <button className="quiet" onClick={() => setReopening(true)}>Reopen this submission</button>)}</section>}
          {s.can.send && s.status === 'decided' && <EmailBox key={s.email!.body} s={s} act={act} />}
          {s.can.remind && <section><h2>Waiting on the broker</h2><p className="hint">{s.sent.length ? `Last email sent ${age(s.sent[s.sent.length - 1].sent_at!)} ago.` : ''}</p><button onClick={() => act(`/submissions/${s.id}/email/reminder`)}>Write a reminder</button></section>}
          {me.role !== 'assistant' && brief}
          {s.flags.length > 0 && <section><h2>{me.role === 'assistant' ? 'Settle these' : 'Open and settled items'}</h2><ul className="items">{s.flags.map(f => <Item key={f.id} flag={f} s={s} act={act} edit={setEditing} />)}</ul></section>}
          {s.stage && <p className="notice" role="status">{s.stage}</p>}
          {s.can.send && s.status !== 'decided' && <EmailBox key={s.email!.body} s={s} act={act} />}
          {s.can.add_documents && s.status !== 'ready' && s.status !== 'referred' && (s.sent.length > 0 || s.status !== 'needs_check') && <Files s={s} act={act} />}
          {s.sent.length > 0 && <Sent s={s} />}
          {me.role === 'assistant' && brief}
          {facts}
          {s.can.add_documents && (s.status === 'ready' || s.status === 'referred' || (s.status === 'needs_check' && !s.sent.length)) && <Files s={s} act={act} />}
        </>}
        <div className="foot">
          {error && <p className="error" role="alert">{error}</p>}
          {saving && <p className="working" role="status"><LoaderCircle className="spin" size={16} strokeWidth={1.5} aria-hidden />Working</p>}
          {!saving && done && <p className="success" role="status"><Tick size={16} strokeWidth={1.5} aria-hidden /><span>{done}</span>{next && !s.yours && <Link to={`/submission/${next.id}`}>Next in your queue: {next.insured || next.subject}</Link>}</p>}
          {s.can.decide && <DecisionBar s={s} act={act} />}
          {s.can.work && s.status === 'needs_check' && <div className="bar"><div className="choices">
            <button className="primary" disabled={open > 0 || !!s.stage} onClick={() => act(`/submissions/${s.id}/handoff`, {}, 'Entered in the policy system and passed on.')}>Enter in policy system and pass to underwriting</button>
            <span className="hint">{open ? `${open} item${open === 1 ? '' : 's'} left to settle or ask about` : 'Creates the policy system entry from the values below, so nothing is keyed again'}</span></div></div>}
        </div>
      </fieldset>
      <EvidencePane docs={s.documents} target={target} onClear={() => setTarget(null)} />
    </main>
  )
}
