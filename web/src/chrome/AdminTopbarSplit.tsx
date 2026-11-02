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
    const footer = document.querySelector('footer.site-footer:not(.rail-help-foot)')
    const slot = footerSlot.current
    if (!footer || !slot || slot.parentElement?.contains(footer)) return
    const home = footer.parentNode
    const next = footer.nextSibling
    slot.appendChild(footer)
    return () => {
      if (home?.isConnected) home.insertBefore(footer, next?.parentNode === home ? next : null)
    }
  }, [pathname])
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
