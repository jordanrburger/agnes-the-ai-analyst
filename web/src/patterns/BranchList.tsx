import type { ReactNode } from 'react'

export function BranchList({
  label,
  className,
  children,
}: {
  label: string
  className?: string
  children: ReactNode
}) {
  return (
    <div
      className={className ? `branch-list ${className}` : 'branch-list'}
      role="group"
      aria-label={label}
    >
      {children}
    </div>
  )
}

export function BranchItem({
  current = false,
  through = false,
  children,
}: {
  current?: boolean
  through?: boolean
  children: ReactNode
}) {
  return (
    <div
      className="branch-list__item"
      data-current={current || undefined}
      data-through={through || undefined}
    >
      {children}
    </div>
  )
}
