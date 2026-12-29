import { useEffect, useState } from 'react'
import { api, OverviewData, Queue } from './api'
import { Link } from './Link'
import { STAGES } from './nav'

const span = (hours: number) => hours < 1 ? `${Math.round(hours * 60)} min` : hours < 48 ? `${hours} hr` : `${Math.round(hours / 2.4) / 10} days`
const share = (n: number, of: number) => of ? `${n} of ${of}` : 'None yet'

export function OverviewPage({ queue }: { queue: Queue | null }) {
  const [o, setO] = useState<OverviewData | null>(null)
  const [error, setError] = useState('')
  const changed = queue?.items.map(r => r.why).join()
  useEffect(() => { api<OverviewData>('/overview').then(setO, e => setError(e.message)) }, [changed])
  if (!o) return <main className="page">{error ? <p className="error">{error}</p> : <p className="loading" role="status">Loading</p>}</main>
  return (
    <main className="page">
      <div className="title"><h1>Overview</h1></div>
      <dl className="totals">
        <div><dt>Median first response</dt><dd>{o.median_response_hours == null ? 'None yet' : span(o.median_response_hours)}</dd><dd className="hint">Tarnfield’s average was three working days</dd></div>
        <div><dt>Answered within three days</dt><dd>{share(o.within_target, o.responded)}</dd></div>
        <div><dt>Brokers still waiting</dt><dd>{o.waiting}</dd><dd className={o.waiting_over_a_day ? 'hint soon' : 'hint'}>{o.waiting_over_a_day} for more than a day</dd></div>
      </dl>
      <p className="hint wide">Measured from arrival to the first email a person sends the broker, on sample submissions in this demonstration. These are not results from Tarnfield’s real work.</p>
      <div className="pair cards">
        <section><h2>Where the work is</h2><table className="plain"><tbody>{STAGES.map(s => (
          <tr key={s.key}><td><Link to={`/stage/${s.key}`}>{s.label}</Link></td><td className="num">{queue?.items.filter(r => s.statuses.includes(r.status)).length ?? ''}</td></tr>))}</tbody></table></section>
        <section><h2>Decisions and agents</h2><table className="plain"><tbody>
          <tr><td>Decided to quote</td><td className="num">{o.outcomes.quote}</td></tr>
          <tr><td>Declined</td><td className="num">{o.outcomes.decline}</td></tr>
          <tr><td>Decided differently from the agents’ suggestion</td><td className="num">{share(o.differed, o.compared)}</td></tr>
          <tr><td>Values the agents proved in the documents</td><td className="num">{share(o.values_matched, o.values_found)}</td></tr>
          <tr><td>Values a person changed</td><td className="num">{o.values_corrected}</td></tr>
        </tbody></table></section>
      </div>
    </main>
  )
}
