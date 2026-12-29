import { ArrowLeft, Check as Tick, Circle, LoaderCircle, UserRound } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { amount, api, Check, day, Doc, Evidence, Flag, Outcome, OUTCOME, Persona, Reason, Submission, usd, when } from './api'
import { EvidencePane } from './Evidence'
import { go } from './nav'

type Act = (path: string, body?: unknown) => Promise<boolean>
type Show = (e: Evidence) => void

const KIND = { missing: 'Missing', conflict: 'Conflict', unverified: 'Not proven', unreadable: 'Cannot be read', warning: 'Look at this' }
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

function Item({ flag, s, act }: { flag: Flag; s: Submission; act: Act }) {
  const [value, setValue] = useState('')
  const [note, setNote] = useState('')
  const [accepting, setAccepting] = useState(false)
  const url = `/submissions/${s.id}/flags/${encodeURIComponent(flag.id)}`
  const isFact = s.fields.some(f => f.field === flag.field)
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
          {isFact && <form onSubmit={e => { e.preventDefault(); act(url, { action: 'set', value, note }) }}>
            <input aria-label={`Value for ${flag.label}`} placeholder="Enter a value" value={value} onChange={e => setValue(e.target.value)} /><button disabled={!value.trim()}>Save</button></form>}
          {!isFact && (accepting
            ? <form onSubmit={e => { e.preventDefault(); act(url, { action: 'accept', note }) }}>
              <input autoFocus aria-label="Why this can go ahead" placeholder="Why this can go ahead as it is" value={note} onChange={e => setNote(e.target.value)} /><button disabled={note.trim().length < 5}>Save</button></form>
            : <button onClick={() => setAccepting(true)}>Settle with a note</button>)}
          {inEmail && !s.email!.sent_at && <span className="hint">or ask in the email below</span>}
        </div>)}
    </li>
  )
}

function EmailBox({ s, act }: { s: Submission; act: Act }) {
  const email = s.email!
  const [subject, setSubject] = useState(email.subject)
  const [body, setBody] = useState(email.body)
  useEffect(() => { setSubject(email.subject); setBody(email.body) }, [email.subject, email.body])
  if (email.sent_at) return <section><h2>Email to the broker</h2><p className="hint">Sent to {email.to} by {email.sent_by}, {when(email.sent_at)}</p><pre className="mail">{email.body}</pre></section>
  if (!s.can.work) return null
  const settled = s.flags.filter(f => email.covers.includes(f.id) && f.state === 'resolved')
  const left = email.covers.length === 0 || settled.length < email.covers.length
  if (!left) return null
  return (
    <section>
      <h2>Email to the broker</h2>
      <p className="hint">{email.not_drafted ? 'A plain list, because the email agent was unavailable.' : email.covers.length ? 'Drafted by an agent.' : 'Standard wording.'} Nothing is sent until you send it. To {email.to}</p>
      {s.stage ? <p className="notice">{s.stage}</p> : <>
        {settled.length > 0 && <p className="notice">You have settled {settled.map(f => f.label.toLowerCase()).join(', ')} since this was drafted.{' '}
          <button className="quiet" onClick={() => act(`/submissions/${s.id}/email/redraft`, {})}>Draft again without it</button></p>}
        <label>Subject<input value={subject} onChange={e => setSubject(e.target.value)} /></label>
        <label>Message<textarea rows={11} value={body} onChange={e => setBody(e.target.value)} /></label>
        <button onClick={() => act(`/submissions/${s.id}/email/send`, { subject, body })}>Send to broker</button>
      </>}
    </section>
  )
}

function Files({ s, act }: { s: Submission; act: Act }) {
  return (
    <section>
      <h2>Broker has replied</h2>
      <p className="hint">New files are read together with the earlier ones, and the checks run again.</p>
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

function Facts({ s, show }: { s: Submission; show: Show }) {
  if (!s.fields.length) return null
  const history = s.loss_history!, sum = s.loss_summary!
  return (
    <>
      <section><h2>What the submission says</h2>
        <table className="plain facts"><tbody>{s.fields.map(f => (
          <tr key={f.field}><th>{f.label}</th><td>{f.value ? (MONEY.has(f.field) ? amount(f.value) : f.field === 'effective_date' ? day(f.value) : f.value) : <span className="hint">Not found</span>}
            {f.correction && f.correction.value !== f.agent_value && <small>Set by {f.correction.by}. The agent read {f.agent_value || 'nothing'}</small>}</td>
            <td className="nowrap">{f.quote && f.agent_value && (f.verified ? <Source e={f} docs={s.documents} show={show}>{docName(s, f)}</Source> : <span className="unproven">{f.correction ? 'Confirmed by a person' : 'Not proven'}</span>)}</td></tr>
        ))}</tbody></table></section>
      {s.locations.length > 0 && <section><h2>Locations <span>{s.locations.length}</span></h2>
        <div className="scroll"><table className="plain rows"><thead><tr><th>Location</th><th>Construction</th><th>Built</th><th>Sprinklers</th><th className="num">Building</th><th className="num">Contents</th><th className="num">Income</th><th /></tr></thead>
          <tbody>{s.locations.map((l, i) => <tr key={i}><td>{[l.address, l.city, l.state].filter(Boolean).join(', ')}<small>{l.occupancy}</small></td><td>{l.construction}</td><td>{l.year_built || <span className="unproven">Missing</span>}</td><td>{l.sprinklered || <span className="unproven">Missing</span>}</td>
            <td className="num">{amount(l.building_value)}</td><td className="num">{amount(l.contents_value)}</td><td className="num">{amount(l.business_income_value)}</td>
            <td>{l.verified ? <Source e={l} docs={s.documents} show={show} /> : <span className="unproven">Not proven</span>}</td></tr>)}</tbody></table></div></section>}
      <section><h2>Claims history</h2>
        {history.status === 'provided'
          ? <p>{sum.claims ? `${sum.claims} claim${sum.claims === 1 ? '' : 's'}, ${usd(sum.incurred)} incurred over ${sum.years_covered} years${sum.open_claims ? `, ${sum.open_claims} open` : ''}.` : `No claims in ${sum.years_covered} years.`}
            {sum.approx_loss_ratio != null && ` About ${Math.round(sum.approx_loss_ratio * 100)}% of premium, assuming the expiring premium applied each year.`} {history.verified && <Source e={history} docs={s.documents} show={show}>{docName(s, history)}</Source>}</p>
          : <p>{history.status === 'stated_none' ? 'The broker says there are no losses, but sent no loss runs.' : 'No loss runs were sent.'} {history.verified && <Source e={history} docs={s.documents} show={show}>{docName(s, history)}</Source>}</p>}
        {s.losses.length > 0 && <div className="scroll"><table className="plain rows"><thead><tr><th>Date</th><th>Line</th><th>Cause</th><th className="num">Paid</th><th className="num">Reserved</th><th>Status</th><th /></tr></thead>
          <tbody>{s.losses.map((l, i) => <tr key={i}><td className="nowrap">{l.date}</td><td>{l.line}</td><td>{l.cause}</td><td className="num">{amount(l.paid)}</td><td className="num">{amount(l.reserved)}</td><td>{l.status}</td>
            <td>{l.verified ? <Source e={l} docs={s.documents} show={show} /> : <span className="unproven">Not proven</span>}</td></tr>)}</tbody></table></div>}
      </section>
      {s.assessment && <details className="lookups"><summary>What the analyst agent looked up ({s.assessment.looked_up.length})</summary>
        {s.assessment.looked_up.map((l, i) => <div key={i}><h3>{TOOL[l.tool] ?? l.tool} <span className="hint">{Object.values(l.args).join(', ')}</span></h3><pre>{JSON.stringify(l.result, null, 1)}</pre></div>)}</details>}
    </>
  )
}

function DecisionBar({ s, act }: { s: Submission; act: Act }) {
  const [choice, setChoice] = useState<Outcome | null>(null)
  const [reason, setReason] = useState('')
  const block = s.can.quote_block
  const suggested = s.assessment?.recommendation
  const waiting = s.flags.filter(f => f.state !== 'resolved')
  return (
    <div className="bar">
      <div className="choices">
        <button disabled={!!block} aria-pressed={choice === 'quote'} onClick={() => setChoice('quote')}>Quote</button>
        <button aria-pressed={choice === 'decline'} onClick={() => setChoice('decline')}>Decline</button>
        {s.can.refer && <button aria-pressed={choice === 'refer'} onClick={() => setChoice('refer')}>Refer</button>}
        {block && <span className="hint">You cannot quote this. {block}.</span>}
      </div>
      {choice && <form onSubmit={e => { e.preventDefault(); act(`/submissions/${s.id}/decision`, { decision: choice, reason }) }}>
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

export function SubmissionPage({ id, me, onChange }: { id: number; me: Persona; onChange: () => void }) {
  const [s, setS] = useState<Submission | null>(null)
  const [error, setError] = useState('')
  const [target, setTarget] = useState<Evidence | null>(null)
  const load = useCallback(() => api<Submission>(`/submissions/${id}`).then(setS, e => setError(e.message)), [id])
  useEffect(() => { load() }, [load])
  const busy = s?.status === 'processing' || !!s?.stage
  useEffect(() => { if (!busy) onChange() }, [busy, onChange])
  useEffect(() => { if (busy) { const t = setInterval(load, 2000); return () => clearInterval(t) } }, [busy, load])
  if (!s) return <main className="page">{error && <p className="error">{error}</p>}</main>

  const act: Act = async (path, body = {}) => {
    setError('')
    try { await api(path, body); await load(); onChange(); return true } catch (e) { await load(); setError((e as Error).message); return false }
  }
  const show: Show = e => setTarget({ doc: e.doc, loc: e.loc, quote: e.quote })
  const open = s.flags.filter(f => f.state === 'open').length
  const facts = <Facts s={s} show={show} />, brief = <Brief s={s} show={show} />
  return (
    <main className="split">
      <div className="file">
        <header className="filehead">
          <div className="crumbs"><button className="quiet" onClick={() => go('/')}><ArrowLeft size={16} strokeWidth={1.5} aria-hidden />Back to queue</button>
            <button className="quiet" onClick={() => go(`/record/${s.id}`)}>Full record</button></div>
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
          {s.problem && <section className="problem"><h2>The agents could not prepare this</h2><p>{s.problem}</p>{s.can.work && <button onClick={() => act(`/submissions/${s.id}/retry`)}>Try the agents again</button>}</section>}
          {s.decision && <section className="decided"><h2>{{ quote: 'Quote', decline: 'Declined', refer: 'Referred' }[s.decision.decision]}, {s.decision.by}</h2><p>{s.decision.reason}</p><p className="hint">{when(s.decision.at)}</p>
            {s.decision.referred_from && <p className="hint">Referred by {s.decision.referred_from.by}: {s.decision.referred_from.reason}</p>}</section>}
          {me.role !== 'assistant' && brief}
          {s.flags.length > 0 && <section><h2>{me.role === 'assistant' ? 'Settle these' : 'Open and settled items'}</h2><ul className="items">{s.flags.map(f => <Item key={f.id} flag={f} s={s} act={act} />)}</ul></section>}
          {s.email && <EmailBox s={s} act={act} />}
          {s.can.add_documents && (s.email?.sent_at || s.status !== 'needs_check') && <Files s={s} act={act} />}
          {me.role === 'assistant' && brief}
          {facts}
        </>}
        <div className="foot">
          {error && <p className="error" role="alert">{error}</p>}
          {s.can.decide && <DecisionBar s={s} act={act} />}
          {s.can.work && s.status === 'needs_check' && <div className="bar"><div className="choices">
            <button className="primary" disabled={open > 0 || !!s.stage} onClick={() => act(`/submissions/${s.id}/handoff`)}>Enter in policy system and pass to underwriting</button>
            <span className="hint">{open ? `${open} item${open === 1 ? '' : 's'} left to settle or ask about` : 'Creates the policy system entry from the values below, so nothing is keyed again'}</span></div></div>}
        </div>
      </div>
      <EvidencePane docs={s.documents} target={target} onClear={() => setTarget(null)} />
    </main>
  )
}
