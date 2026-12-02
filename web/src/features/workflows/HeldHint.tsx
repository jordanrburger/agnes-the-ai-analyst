import type { ReactNode } from 'react'

export function HeldHint({ id, children }: { id: string; children: ReactNode }) {
  return (
    <p id={id} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      {children}
    </p>
  )
}
