import { useLayoutEffect, useRef, type ReactNode } from 'react'
import type { Nav } from '../bootstrap'
import { AdminTopbarNav } from './AdminTopbarNav'

export function AdminTopbarSplit({
  admin,
  instance,
  pathname,
  children,
}: {
  admin: NonNullable<Nav['admin']>
  instance: string
  pathname: string
  children: ReactNode
}) {
  const footerSlot = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const slot = footerSlot.current
    const home = slot?.closest('.container')
    if (!slot || !home) return
    const claim = () => {
      const footer = home.querySelector(':scope > footer.site-footer')
      if (footer) slot.appendChild(footer)
    }
    claim()
    const watch = new MutationObserver(claim)
    watch.observe(home, { childList: true })
    return () => {
      watch.disconnect()
      const footer = slot.querySelector(':scope > footer.site-footer')
      const main = home.querySelector(':scope > main')
      if (footer && main) main.after(footer)
    }
  }, [])
  return (
    <div className="admin-split">
      <AdminTopbarNav admin={admin} instance={instance} path={pathname} />
      <div className="admin-main">
        {children}
        <div ref={footerSlot} />
      </div>
    </div>
  )
}
