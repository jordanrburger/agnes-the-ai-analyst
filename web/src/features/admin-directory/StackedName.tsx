import type { CSSProperties, ReactNode } from 'react'

const WRAP: CSSProperties = { overflowWrap: 'anywhere' }

export function StackedName({ title, children }: { title: string; children: ReactNode }) {
  return (
    <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
      <span className="tw:text-sm tw:font-medium tw:text-foreground" style={WRAP}>
        {title}
      </span>
      <span className="tw:text-xs tw:text-muted-foreground" style={WRAP}>
        {children}
      </span>
    </span>
  )
}
