import { Archive, ArrowUpRight, ChartNoAxesColumn, CircleCheck, ClipboardList, FileSearch, Inbox, LucideIcon, Mail, Scale, Search } from 'lucide-react'
import { ReactNode } from 'react'
import { Persona, Queue, usd } from './api'
import { Link } from './Link'
import { go, MINE, mine, searchIn, STAGES } from './nav'

const ICON: Record<string, LucideIcon> = {
  agents: FileSearch, assistants: ClipboardList, broker: Mail, underwriters: Scale, senior: ArrowUpRight, decided: CircleCheck,
}

function Item({ to, icon: Icon, label, count, on }: { to: string; icon: LucideIcon; label: string; count: number; on: boolean }) {
  return (
    <Link to={to} aria-current={on ? 'page' : undefined}>
      <Icon size={16} strokeWidth={1.5} aria-hidden /><span>{label}</span><b>{count || ''}</b>
    </Link>
  )
}

export function Shell({ me, queue, path, onSignOut, children }: { me: Persona; queue: Queue | null; path: string; onSignOut: () => void; children: ReactNode }) {
  const rows = queue?.items ?? []
  return (
    <div className="shell">
      <a className="skip" href="#content" onClick={e => { e.preventDefault(); document.getElementById('content')?.focus() }}>Skip to content</a>
      <nav className="side" aria-label="Main">
        <Link className="brand" to="/"><span className="brandmark" aria-hidden>T</span><span className="brandtext"><strong>Tarnfield</strong><small>Submission desk</small></span></Link>
        <form className="find" role="search" onSubmit={e => e.preventDefault()}>
          <Search size={16} strokeWidth={1.5} aria-hidden />
          <input type="search" aria-label="Search all submissions" placeholder="Search" value={searchIn(path)}
            onChange={e => go(e.target.value.trim() ? '/search/' + encodeURIComponent(e.target.value) : '/', path.startsWith('/search/'))} />
        </form>
        <div className="navs">
          <Item to="/" icon={me.role === 'compliance' ? Archive : Inbox} label={MINE[me.role]} count={mine(rows, me).length} on={path === '/'} />
          {(me.role === 'senior' || me.role === 'compliance') && <Item to="/overview" icon={ChartNoAxesColumn} label="Overview" count={0} on={path === '/overview'} />}
          <h2>All submissions</h2>
          {STAGES.map(s => <Item key={s.key} to={`/stage/${s.key}`} icon={ICON[s.key]} label={s.label} on={path === `/stage/${s.key}`}
            count={rows.filter(r => s.statuses.includes(r.status)).length} />)}
        </div>
        <div className="me">
          <div><strong>{me.name}</strong><span>{me.title}{me.authority > 0 && `, to ${usd(me.authority / 1e6)}M`}</span></div>
          <button onClick={onSignOut}>Sign out</button>
        </div>
      </nav>
      <div className="main" id="content" tabIndex={-1}>{children}</div>
    </div>
  )
}
