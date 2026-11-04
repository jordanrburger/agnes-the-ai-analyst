import { useLayoutEffect, type ReactNode } from 'react'
import type { Bootstrap } from '../bootstrap'
import { serverRouteFor } from '../routePattern'
import { AdminTopbarSplit } from './AdminTopbarSplit'

export function ShellLayout({
  bootstrap,
  pathname,
  children,
}: {
  bootstrap: Bootstrap
  pathname: string
  children: ReactNode
}) {
  const entry = serverRouteFor(bootstrap.routes, pathname)
  const admin = entry?.chrome === 'admin'
  useLayoutEffect(() => {
    if (!entry) return
    const title =
      bootstrap.switches?.knowledge === true && entry.path === '/library'
        ? 'Knowledge'
        : entry.title || entry.path
    document.title = `${title} — ${bootstrap.instance.name}`
    document.body.classList.toggle('page-sheet', entry.sheet === true)
    const container = document.getElementById('agnes-spa')?.closest('.container')
    container?.classList.toggle(
      'container--full',
      admin ||
        entry.full_width === true ||
        (bootstrap.switches?.knowledge === true && entry.path.startsWith('/semantic-layer/{slug}')),
    )
    container?.classList.toggle('container--app-screen', entry.app_screen === true)
    for (const href of entry.stylesheets ?? []) {
      if (document.querySelector(`link[rel="stylesheet"][href="${CSS.escape(href)}"]`)) continue
      const link = document.createElement('link')
      link.rel = 'stylesheet'
      link.href = href
      document.head.appendChild(link)
    }
  }, [entry, admin, bootstrap.instance.name, bootstrap.switches?.knowledge])
  if (!admin) return children
  const nav = bootstrap.nav
  if (nav?.style === 'topbar' && nav.admin)
    return (
      <AdminTopbarSplit admin={nav.admin} instance={nav.brand.instance} pathname={pathname}>
        {children}
      </AdminTopbarSplit>
    )
  return (
    <div className="admin-split admin-split--single">
      <div className="admin-main">{children}</div>
    </div>
  )
}
