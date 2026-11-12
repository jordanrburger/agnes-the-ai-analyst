import { useRef, type ReactNode } from 'react'
import type { Nav } from '../bootstrap'
import { useFooterSlot } from '../patterns/useFooterSlot'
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
  useFooterSlot(footerSlot)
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
