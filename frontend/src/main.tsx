import '@fontsource/ibm-plex-sans/latin-300.css'
import '@fontsource/ibm-plex-sans/latin-400.css'
import '@fontsource/ibm-plex-sans/latin-500.css'
import '@fontsource/ibm-plex-sans/latin-600.css'
import '@fontsource/ibm-plex-mono/latin-400.css'
import { Component, ReactNode, StrictMode, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, Me, Queue } from './api'
import { Link } from './Link'
import { go, MINE, mine, searchIn, STAGES } from './nav'
import { OverviewPage } from './Overview'
import { QueuePage } from './Queue'
import { RecordPage } from './Record'
import { Shell } from './Shell'
import { SignIn } from './SignIn'
import { SubmissionPage } from './Submission'
import './styles.css'

/** One broken screen must not leave a blank window. */
class Guard extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false }
  static getDerivedStateFromError() { return { broken: true } }
  render() {
    return this.state.broken ? <main className="people"><h1>Something went wrong on this page</h1><p>Nothing you saved is lost.</p>
      <div className="actions"><button className="primary" onClick={() => location.reload()}>Load the page again</button><a className="button" href="/">Go to your queue</a></div></main> : this.props.children
  }
}

function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [failed, setFailed] = useState('')
  const [path, setPath] = useState(location.pathname)
  const [queue, setQueue] = useState<Queue | null>(null)
  const [queueError, setQueueError] = useState('')
  const refresh = useCallback(() => { api<Me>('/me').then(setMe, e => setFailed(e.message)) }, [])
  const loadQueue = useCallback(() => api<Queue>('/queue').then(q => { setQueue(q); setQueueError('') }, e => setQueueError(e.message)), [])
  useEffect(() => {
    refresh()
    const move = () => setPath(location.pathname)
    window.addEventListener('popstate', move)
    window.addEventListener('signed-out', refresh)
    return () => { window.removeEventListener('popstate', move); window.removeEventListener('signed-out', refresh) }
  }, [refresh])
  const who = me?.persona?.id
  useEffect(() => {
    if (!who) return
    setQueue(null)
    loadQueue()
    const tick = () => { if (!document.hidden) loadQueue() }
    const t = setInterval(tick, 4000)
    document.addEventListener('visibilitychange', tick)
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', tick) }
  }, [who, loadQueue])

  const [, page, id] = path.split('/')
  const waiting = me?.persona && queue ? mine(queue.items, me.persona).length : 0
  const row = queue?.items.find(r => String(r.id) === id)
  const search = searchIn(path).trim()
  useEffect(() => {
    const place = !me?.persona ? 'Sign in' : page === 'submission' || page === 'record' ? `${page === 'record' ? 'Record: ' : ''}${row?.insured || row?.subject || 'Submission'}`
      : page === 'stage' ? STAGES.find(s => s.key === id)?.label ?? 'Not found' : page === 'overview' ? 'Overview' : page === 'search' ? `Search: ${search}` : MINE[me.persona.role]
    document.title = `${me?.persona && me.persona.role !== 'compliance' && waiting ? `(${waiting}) ` : ''}${place} - Tarnfield`
  }, [me, page, id, row, search, waiting])
  // Screen readers and keyboards start at the new page, except while someone is typing a search.
  const last = useRef(path)
  useEffect(() => {
    if (last.current !== path && !path.startsWith('/search/') && !last.current.startsWith('/search/')) document.getElementById('content')?.focus({ preventScroll: true })
    last.current = path
  }, [path])

  if (failed) return <main className="people"><h1>Tarnfield submission desk</h1><p className="error">{failed}</p><button onClick={() => location.reload()}>Try again</button></main>
  if (!me) return <main className="people"><p className="loading" role="status">Opening the desk. The first visit after a quiet spell can take a minute.</p></main>
  if (!me.persona) return <SignIn me={me} onDone={refresh} />

  const number = /^\d+$/.test(id ?? '') ? Number(id) : 0
  const known = page === '' || page === 'search' || page === 'overview' && me.persona.role in { senior: 1, compliance: 1 } || page === 'stage' && STAGES.some(s => s.key === id)
  return (
    <Shell me={me.persona} queue={queue} path={path} onSignOut={() => api('/signout', {}).then(() => { go('/'); refresh() }, e => setQueueError(e.message))}>
      {page === 'submission' && number ? <SubmissionPage key={id + me.persona.id} id={number} me={me.persona} queue={queue} onChange={loadQueue} />
        : page === 'record' && number ? <RecordPage key={id} id={number} />
        : !known ? <main className="page"><h1>There is nothing at this address</h1><p className="empty">The link may be incomplete. <Link to="/">Go to your queue</Link></p></main>
        : page === 'overview' ? <OverviewPage queue={queue} />
          : <QueuePage key={me.persona.id + path} me={me.persona} data={queue} loadError={queueError} reload={loadQueue} stage={page === 'stage' ? id : undefined} search={search} />}
    </Shell>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><Guard><App /></Guard></StrictMode>)
