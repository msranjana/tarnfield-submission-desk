import { AnchorHTMLAttributes } from 'react'
import { go } from './nav'

/** A real link: a plain click stays in the page, and Ctrl, Shift or middle click behave as people expect. */
export function Link({ to, onClick, ...rest }: { to: string } & AnchorHTMLAttributes<HTMLAnchorElement>) {
  return <a {...rest} href={to} onClick={e => {
    e.stopPropagation(); onClick?.(e)
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return
    e.preventDefault(); go(to)
  }} />
}
