import { Archive, ArrowUpRight, CircleCheck, ClipboardList, FileSearch, Inbox, LucideIcon, Mail, Scale, Search } from 'lucide-react'
import { ReactNode } from 'react'
import { Persona, Queue, usd } from './api'
import { go, MINE, mine, searchIn, STAGES } from './nav'

const ICON: Record<string, LucideIcon> = {
  agents: FileSearch, assistants: ClipboardList, broker: Mail, underwriters: Scale, senior: ArrowUpRight, decided: CircleCheck,
}

function Item({ to, icon: Icon, label, count, on }: { to: string; icon: LucideIcon; label: string; count: number; on: boolean }) {
  return (
    <a href={to} aria-current={on ? 'page' : undefined} onClick={e => { e.preventDefault(); go(to) }}>
      <Icon size={16} strokeWidth={1.5} aria-hidden /><span>{label}</span><b>{count || ''}</b>
    </a>
  )
}

export function Shell({ me, queue, path, onSignOut, children }: { me: Persona; queue: Queue | null; path: string; onSignOut: () => void; children: ReactNode }) {
  const rows = queue?.items ?? []
  return (
    <div className="shell">
      <nav className="side" aria-label="Main">
        <a className="brand" href="/" onClick={e => { e.preventDefault(); go('/') }}><strong>Tarnfield</strong> Submission desk</a>
        <form className="find" role="search" onSubmit={e => e.preventDefault()}>
          <Search size={16} strokeWidth={1.5} aria-hidden />
          <input type="search" aria-label="Search all submissions" placeholder="Search" value={searchIn(path)}
            onChange={e => go(e.target.value.trim() ? '/search/' + encodeURIComponent(e.target.value) : '/', path.startsWith('/search/'))} />
        </form>
        <div className="navs">
          <Item to="/" icon={me.role === 'compliance' ? Archive : Inbox} label={MINE[me.role]} count={mine(rows, me).length} on={path === '/'} />
          <h2>All submissions</h2>
          {STAGES.map(s => <Item key={s.key} to={`/stage/${s.key}`} icon={ICON[s.key]} label={s.label} on={path === `/stage/${s.key}`}
            count={rows.filter(r => s.statuses.includes(r.status)).length} />)}
        </div>
        <div className="me">
          <div><strong>{me.name}</strong><span>{me.title}{me.authority > 0 && `, to ${usd(me.authority / 1e6)}M`}</span></div>
          <button onClick={onSignOut}>Sign out</button>
        </div>
      </nav>
      <div className="main">{children}</div>
    </div>
  )
}
