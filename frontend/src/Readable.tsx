/** Shows stored data in words. The exact data is one step further in, for anyone who needs it. */
const NAMES: Record<string, string> = {
  tiv: 'Insured value', doc: 'Document', loc: 'Place', by: 'Person', at: 'When', differs_from_recommendation: 'Differs from the agents',
  differs: 'Differs from the agents', gl_occurrence_limit: 'GL limit per occurrence', approx_loss_ratio: 'Approximate loss ratio',
  basis_ok: 'Source is valid', forced_by: 'Changed by a rule', covers: 'Items covered', tool_calls: 'Lookups', args: 'Looked for',
  snapshot: 'What was on screen', sent_at: 'Sent', sent_by: 'Sent by', agent_value: 'The agent read', id: 'Item',
}
const SKIP = new Set(['run_id', 'session_id', 'lyzr_agent_id', 'definition_sha256', 'input_sha256', 'sha256', 'agent', 'attempt', 'verified', 'options', 'field', 'saw',
  'sent_at', 'kind', 'covers', 'basis_ok', 'looked_up', 'based_on', 'quote'])
const TOOLS: Record<string, string> = {
  search_appetite_guide: 'Appetite guide', check_policy_system: 'Policy system', get_location_hazards: 'Location hazards', get_loss_summary: 'Loss summary',
}
const name = (k: string) => NAMES[k] ?? (k[0].toUpperCase() + k.slice(1)).replace(/_/g, ' ')
const place = (loc: string) => loc.split('!').pop()!.replace(/^p(?=\d)/, 'page ').replace(/^R(?=\d)/, 'row ').replace(/^L(?=\d)/, 'line ')
const empty = (v: unknown) => v == null || v === '' || (Array.isArray(v) ? !v.length : typeof v === 'object' && !Object.keys(v!).length)
const simple = (v: unknown) => typeof v !== 'object' || v === null
const words = (v: unknown) => typeof v === 'boolean' ? v ? 'Yes' : 'No' : typeof v === 'number' ? v.toLocaleString('en-US') : TOOLS[v as string]
  ?? (/^\d{4}-\d\d-\d\dT[\d:.]+Z$/.test(v as string) ? new Date(v as string).toLocaleString('en-US', { timeZone: 'UTC', dateStyle: 'medium', timeStyle: 'short' }) + ' UTC' : String(v))

function Value({ v }: { v: any }) {
  if (simple(v)) return <span className="text">{words(v)}</span>
  if (Array.isArray(v)) {
    if (v.every(simple)) return v.length > 1 ? <ul className="reasons">{v.map((x, i) => <li key={i}>{words(x)}</li>)}</ul> : <span>{words(v[0])}</span>
    const keys = [...new Set(v.flatMap(x => Object.keys(x)))].filter(k => !SKIP.has(k) && v.some(x => !empty(x[k])))
    if (keys.length <= 14 && v.every(x => keys.every(k => simple(x[k])))) return (
      <div className="scroll"><table className="plain rows"><thead><tr>{keys.map(k => <th key={k}>{name(k)}</th>)}</tr></thead>
        <tbody>{v.map((x, i) => <tr key={i}>{keys.map(k => <td key={k}>{empty(x[k]) ? '' : words(x[k])}</td>)}</tr>)}</tbody></table></div>)
    return <ol className="records">{v.map((x, i) => <li key={i}><Value v={x} /></li>)}</ol>
  }
  if ('value' in v && 'quote' in v) return <span>{v.value || 'Not found'}{v.loc && <small>{v.doc}, {place(v.loc)}</small>}</span>
  return <dl className="readable">{Object.entries(v).filter(([k, x]) => !SKIP.has(k) && !empty(x)).map(([k, x]) =>
    <div key={k} className={simple(x) || typeof x === 'object' && x && 'quote' in x && 'value' in x ? '' : 'block'}><dt>{name(k)}</dt><dd><Value v={x} /></dd></div>)}</dl>
}

export function Readable({ data }: { data: unknown }) {
  return <div className="data"><Value v={data} /><details><summary>Exact data as stored</summary><pre>{JSON.stringify(data, null, 2)}</pre></details></div>
}
