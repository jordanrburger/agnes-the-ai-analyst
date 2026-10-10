import type { ReactNode } from 'react'

export function GroupToggle({
  label,
  count,
  countLabel,
  open,
  onToggle,
}: {
  label: ReactNode
  count: number
  countLabel?: ReactNode
  open: boolean
  onToggle: () => void
}) {
  return (
    <button type="button" className="fbar-grouptoggle" aria-expanded={open} onClick={onToggle}>
      <svg className="fbar-group__caret" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
          d="m6 9 6 6 6-6"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      <span className="fbar-group__title">{label}</span>
      <span className="fbar-group__n">{countLabel ?? count}</span>
    </button>
  )
}
