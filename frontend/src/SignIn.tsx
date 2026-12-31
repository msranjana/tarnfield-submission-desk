import { Archive, ArrowRight, ChevronDown, ClipboardList, Eye, EyeOff, FileCheck, LucideIcon, Play, Scale, ScrollText, ShieldCheck, UserRound, UserRoundCheck, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { api, Me, Role, usd } from './api'
import { go } from './nav'

const PORTALS: { role: Role; name: string; about: string; icon: LucideIcon }[] = [
  { role: 'assistant', name: 'Assistant', about: 'Settle open items and write to brokers', icon: ClipboardList },
  { role: 'underwriter', name: 'Underwriter', about: 'Quote, decline or refer', icon: Scale },
  { role: 'senior', name: 'Senior underwriter', about: 'Decide referrals and large risks', icon: ShieldCheck },
  { role: 'compliance', name: 'Compliance', about: 'Read and export any record', icon: Archive },
]
const LINE = { size: 16, strokeWidth: 1.5, 'aria-hidden': true } as const

/** The video is fetched only when someone opens it. */
function Tour() {
  const box = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  return (
    <>
      <button className="watch" onClick={() => { setOpen(true); box.current?.showModal() }}><Play {...LINE} fill="currentColor" />Watch the demo<small>2 min</small></button>
      <dialog ref={box} className="tour" aria-label="Demo video" onClose={() => setOpen(false)} onClick={e => { if (e.target === box.current) box.current?.close() }}>
        {open && <video src="/demo.mp4" poster="/demo.jpg" controls autoPlay playsInline />}
        <button aria-label="Close the video" onClick={() => box.current?.close()}><X {...LINE} /></button>
      </dialog>
    </>
  )
}

export function SignIn({ me, onDone }: { me: Me; onDone: () => void }) {
  const [role, setRole] = useState(new URLSearchParams(location.search).get('portal'))
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [shown, setShown] = useState(false)
  const [remember, setRemember] = useState(false)
  const [demo, setDemo] = useState(false)
  const [others, setOthers] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const portal = PORTALS.find(p => p.role === role) ?? PORTALS[0]
  const signIn = async (email: string, password: string) => {
    setBusy(true); setError('')
    try {
      await api('/signin', { email, password, remember })
      if (location.search) go(location.pathname)
      onDone()
    } catch (e) { setError((e as Error).message); setBusy(false) }
  }
  const choose = (role: Role) => {
    setRole(role); setEmail(''); setPassword(''); setError(''); setOthers(false)
    history.replaceState(null, '', `${location.pathname}?portal=${role}`)
  }
  return (
    <main className="gate">
      <div className="hero">
        <div className="glass">
          <h2>Every broker submission, <strong>read before you open it</strong></h2>
          <p>Agents prepare the file. You make the decision.</p>
          <ul>
            <li><FileCheck {...LINE} />Sources shown</li>
            <li><UserRoundCheck {...LINE} />Decided by people</li>
            <li><ScrollText {...LINE} />Every step recorded</li>
          </ul>
          <Tour />
        </div>
      </div>
      <div className="signin">
        <div className="switch" role="group" aria-label="Portal">
          {PORTALS.slice(0, 2).map(({ role, name, icon: Icon }) => (
            <button key={role} aria-pressed={role === portal.role} onClick={() => choose(role)}><Icon {...LINE} />{name}</button>
          ))}
        </div>
        <h1>Welcome back</h1>
        <p>Sign in to the Tarnfield {portal.name.toLowerCase()} portal</p>
        <form onSubmit={e => { e.preventDefault(); signIn(email, password) }}>
          <label>Email<input type="email" required value={email} onChange={e => setEmail(e.target.value)} autoComplete="username" placeholder="name@tarnfield.example" /></label>
          <div className="secret">
            <label>Password<input type={shown ? 'text' : 'password'} required value={password} onChange={e => setPassword(e.target.value)} autoComplete="current-password" placeholder="Your password" /></label>
            <button type="button" aria-label={shown ? 'Hide password' : 'Show password'} onClick={() => setShown(!shown)}>{shown ? <EyeOff {...LINE} /> : <Eye {...LINE} />}</button>
          </div>
          <label className="keep"><input type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)} />Keep me signed in for 7 days</label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" disabled={busy}>{busy ? 'Signing in' : 'Sign in'}<i><ArrowRight {...LINE} /></i></button>
        </form>
        <div className="demo">
          <button aria-expanded={demo} onClick={() => setDemo(!demo)}>Use a demo account<ChevronDown {...LINE} className="turn" /></button>
          {demo && <div className="menu">
            <ul>{me.personas.filter(p => p.role === portal.role).map(p => (
              <li key={p.id}><button disabled={busy} onClick={() => signIn(p.email, me.demo_password)}>
                <UserRound {...LINE} /><span><strong>{p.name}</strong><small>{p.email}{p.authority > 0 && `, quotes to ${usd(p.authority / 1e6)}M`}</small></span><ArrowRight {...LINE} />
              </button></li>
            ))}</ul>
            <p className="hint">Password for every demo account: <span className="mono">{me.demo_password}</span></p>
          </div>}
        </div>
        <div className="portals">
          Different role? <button aria-expanded={others} onClick={() => setOthers(!others)}>Other portals<ChevronDown {...LINE} className="turn" /></button>
          {others && <ul className="menu">{PORTALS.filter(p => p !== portal).map(({ role, name, about, icon: Icon }) => (
            <li key={role}><button onClick={() => choose(role)}><Icon {...LINE} /><span><strong>{name}</strong><small>{about}</small></span><ArrowRight {...LINE} /></button></li>
          ))}</ul>}
        </div>
      </div>
    </main>
  )
}
