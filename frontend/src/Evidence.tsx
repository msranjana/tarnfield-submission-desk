import { useEffect, useRef, useState } from 'react'
import { Doc, Evidence } from './api'

type Box = { left: number; top: number; width: number; height: number }

function PdfPage({ doc, page, quote }: { doc: Doc; page: number; quote: string | null }) {
  const [boxes, setBoxes] = useState<Box[]>([])
  const [missed, setMissed] = useState(false)
  const mark = useRef<any>(null)
  useEffect(() => {
    setBoxes([]); setMissed(false)
    if (!quote) return
    let live = true
    fetch(`/api/documents/${doc.id}/highlight?page=${page}&quote=${encodeURIComponent(quote)}`)
      .then(r => r.ok ? r.json() : []).then(b => { if (live) { setBoxes(b); setMissed(!b.length) } }, () => live && setMissed(true))
    return () => { live = false }
  }, [doc.id, page, quote])
  useEffect(() => { mark.current?.scrollIntoView({ block: 'center', behavior: 'smooth' }) }, [boxes, missed])
  return (
    <div className="sheet" id={`page-${doc.id}-${page}`}>
      {missed && <p ref={mark} className="notice missed">The value is on this page, but its exact place could not be marked: “{quote}”</p>}
      <img loading="lazy" src={`/api/documents/${doc.id}/pages/${page}.png`} alt={`${doc.filename}, page ${page}`} />
      {boxes.map((b, i) => <div key={i} ref={i === 0 ? mark : undefined} className="mark"
        style={{ left: `${b.left - 0.4}%`, top: `${b.top - 0.3}%`, width: `${b.width + 0.8}%`, height: `${b.height + 0.6}%` }} />)}
    </div>
  )
}

export function EvidencePane({ docs, target, onClear }: { docs: Doc[]; target: Evidence | null; onClear: () => void }) {
  const [open, setOpen] = useState(docs[0]?.key)
  const hit = useRef<HTMLTableCellElement>(null)
  useEffect(() => { if (target && docs.some(d => d.key === target.doc)) setOpen(target.doc) }, [target])
  useEffect(() => { hit.current?.scrollIntoView({ block: 'center', behavior: 'smooth' }) }, [target, open])
  const doc = docs.find(d => d.key === open) ?? docs[0]
  if (!doc) return null
  const aimed = target?.doc === doc.key ? target : null
  const width = Math.max(1, ...doc.segments.map(s => s.cells?.length ?? 1))
  return (
    <aside className="evidence" aria-label="Source documents">
      <div className="tabs" role="tablist" onKeyDown={e => {
        const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]
        if (!step) return
        const next = (docs.indexOf(doc) + step + docs.length) % docs.length
        setOpen(docs[next].key); onClear(); (e.currentTarget.children[next] as HTMLElement).focus()
      }}>{docs.map(d => (
        <button key={d.key} role="tab" aria-selected={d.key === doc.key} tabIndex={d.key === doc.key ? 0 : -1} onClick={() => { setOpen(d.key); onClear() }}>{d.filename}{d.problem && <b title={d.problem}> !</b>}</button>
      ))}</div>
      <div className="viewer" role="tabpanel" aria-label={doc.filename}>
        {doc.problem && <p className="notice">{doc.problem}</p>}
        {doc.kind === 'pdf' ? doc.segments.map((s, i) => <PdfPage key={s.loc} doc={doc} page={i + 1} quote={aimed?.loc === s.loc ? aimed.quote : null} />)
          : <table className={`grid ${doc.kind}`}><tbody>{doc.segments.map((s, i) => {
            const sheet = s.loc.split('!')[0], first = s.loc.includes('!') && sheet !== doc.segments[i - 1]?.loc.split('!')[0]
            const on = aimed?.loc === s.loc
            return [
              first && <tr key={sheet}><th colSpan={width + 1} className="sheetname">{sheet}</th></tr>,
              <tr key={s.loc} className={on ? 'on' : ''}><th ref={on ? hit : undefined}>{s.loc.split('!').pop()!.slice(1)}</th>
                {(s.cells ?? [s.text]).map((c, n) => <td key={n} colSpan={n === (s.cells?.length ?? 1) - 1 ? width - n : 1}>{/^\d{5,}$/.test(c) ? Number(c).toLocaleString('en-US') : c}</td>)}</tr>,
            ]
          })}</tbody></table>}
        <a className="original" href={`/api/documents/${doc.id}/file`} target="_blank" rel="noreferrer">Open the original file</a>
      </div>
    </aside>
  )
}
