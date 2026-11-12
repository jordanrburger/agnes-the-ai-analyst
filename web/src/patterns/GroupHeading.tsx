import type { ReactNode } from 'react'

export interface GroupHeadingProps {
  label: ReactNode
  count?: number
  hint?: ReactNode
  id?: string
  level?: 'h2' | 'h3'
}

export function GroupHeading({ label, count, hint, id, level = 'h2' }: GroupHeadingProps) {
  const Heading = level
  return (
    <Heading className="group-heading" id={id}>
      <span className="fbar-group__title">{label}</span>
      {count !== undefined && (
        <>
          <span className="tw:sr-only">, </span>
          <span className="fbar-group__n">{count}</span>
        </>
      )}
      {hint && <span className="fbar-group__hint">{hint}</span>}
    </Heading>
  )
}
