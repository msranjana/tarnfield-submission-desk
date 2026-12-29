import '@fontsource/ibm-plex-sans/latin-300.css'
import '@fontsource/ibm-plex-sans/latin-400.css'
import '@fontsource/ibm-plex-sans/latin-500.css'
import '@fontsource/ibm-plex-sans/latin-600.css'
import '@fontsource/ibm-plex-mono/latin-400.css'
import { StrictMode, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, Me, Queue } from './api'
import { go, searchIn } from './nav'
import { QueuePage } from './Queue'
import { RecordPage } from './Record'
import { Shell } from './Shell'
import { SignIn } from './SignIn'
import { SubmissionPage } from './Submission'
import './styles.css'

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
    const t = setInterval(loadQueue, 4000)
    return () => clearInterval(t)
  }, [who, loadQueue])

  if (failed) return <main className="people"><h1>Tarnfield submission desk</h1><p className="error">{failed}</p></main>
  if (!me) return null
  if (!me.persona) return <SignIn me={me} onDone={refresh} />

  const [, page, id] = path.split('/')
  return (
    <Shell me={me.persona} queue={queue} path={path} onSignOut={() => api('/signout', {}).then(() => { go('/'); refresh() }, e => setQueueError(e.message))}>
      {page === 'submission' && id ? <SubmissionPage key={id + me.persona.id} id={Number(id)} me={me.persona} onChange={loadQueue} />
        : page === 'record' && id ? <RecordPage key={id} id={Number(id)} />
          : <QueuePage key={me.persona.id + path} me={me.persona} data={queue} loadError={queueError} reload={loadQueue} stage={page === 'stage' ? id : undefined} search={searchIn(path).trim()} />}
    </Shell>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
