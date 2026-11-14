import type { ReactNode } from 'react'

export function StackedName({ title, children }: { title: string; children: ReactNode }) {
  return (
    <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
      <span className="tw:text-sm tw:font-medium tw:text-foreground tw:[overflow-wrap:anywhere]">
        {title}
      </span>
      <span className="tw:text-xs tw:text-muted-foreground tw:[overflow-wrap:anywhere]">
        {children}
      </span>
    </span>
  )
}
