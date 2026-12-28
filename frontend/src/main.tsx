import '@fontsource-variable/public-sans'
import { StrictMode, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, Me, usd } from './api'
import { QueuePage } from './Queue'
import { RecordPage } from './Record'
import { SubmissionPage } from './Submission'
import './styles.css'

export function go(path: string) {
  history.pushState(null, '', path)
  window.dispatchEvent(new PopStateEvent('popstate'))
  window.scrollTo(0, 0)
}

function Gate({ onEnter }: { onEnter: () => void }) {
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  return (
    <main className="gate">
      <h1>Tarnfield submission desk</h1>
      <p>Broker submissions, read and checked before you open them.</p>
      <form onSubmit={async e => {
        e.preventDefault()
        try { await api('/enter', { code }); onEnter() } catch (e) { setError((e as Error).message) }
      }}>
        <label htmlFor="code">Access code</label>
        <input id="code" type="password" value={code} onChange={e => setCode(e.target.value)} autoFocus autoComplete="off" />
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary">Enter</button>
      </form>
    </main>
  )
}

function People({ me, onChoose }: { me: Me; onChoose: () => void }) {
  const about = {
    assistant: 'Settles open items, writes to brokers, passes files on', underwriter: 'Quotes, declines or refers', senior: 'Decides referrals and large risks', compliance: 'Reads and exports the record',
  }
  return (
    <main className="gate wide">
      <h1>Who are you today?</h1>
      <p>Each person sees their own queue and has their own authority. You can switch at any time.</p>
      <ul className="people">
        {me.personas.map(p => (
          <li key={p.id}><button onClick={async () => { await api('/persona', { id: p.id }); go('/'); onChoose() }}>
            <strong>{p.name}</strong><span>{p.title}</span><small>{about[p.role]}{p.authority > 0 && `, up to ${usd(p.authority)} insured value`}</small>
          </button></li>
        ))}
      </ul>
    </main>
  )
}

function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [failed, setFailed] = useState('')
  const [path, setPath] = useState(location.pathname)
  const [choosing, setChoosing] = useState(false)
  const refresh = useCallback(() => { api<Me>('/me').then(setMe, e => setFailed(e.message)) }, [])
  useEffect(() => {
    refresh()
    const move = () => setPath(location.pathname)
    window.addEventListener('popstate', move)
    window.addEventListener('signed-out', refresh)
    return () => { window.removeEventListener('popstate', move); window.removeEventListener('signed-out', refresh) }
  }, [refresh])

  if (failed) return <main className="gate"><h1>Tarnfield submission desk</h1><p className="error">{failed}</p></main>
  if (!me) return null
  if (!me.entered) return <Gate onEnter={refresh} />
  if (!me.persona || choosing) return <People me={me} onChoose={() => { setChoosing(false); refresh() }} />

  const [, page, id] = path.split('/')
  return (
    <>
      <header className="top">
        <a href="/" onClick={e => { e.preventDefault(); go('/') }}>Tarnfield <span>submission desk</span></a>
        <button className="who" onClick={() => setChoosing(true)}><strong>{me.persona.name}</strong> {me.persona.title}<em>Switch</em></button>
      </header>
      {page === 'submission' && id ? <SubmissionPage key={id + me.persona.id} id={Number(id)} me={me.persona} />
        : page === 'record' && id ? <RecordPage key={id} id={Number(id)} />
          : <QueuePage key={me.persona.id} me={me.persona} />}
    </>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
