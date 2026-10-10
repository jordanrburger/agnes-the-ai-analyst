import { useEffect, useRef, type ReactNode } from 'react'

// Folding a group can swap the element that holds its toggle (the table's
// head row while open, a stand-alone row while folded). The toggle that
// mounts for the same group takes focus back so the keyboard stays put.
let pendingFocus: string | null = null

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
  const ref = useRef<HTMLButtonElement>(null)
  const key = typeof label === 'string' ? label : null
  useEffect(() => {
    if (key !== null && pendingFocus === key) {
      pendingFocus = null
      ref.current?.focus()
    }
  })
  return (
    <span role="heading" aria-level={2} className="fbar-group__heading">
      <button
        ref={ref}
        type="button"
        className="fbar-grouptoggle"
        aria-expanded={open}
        onClick={() => {
          pendingFocus = key
          onToggle()
        }}
      >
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
        <span className="tw:sr-only">, </span>
        <span className="fbar-group__n">{countLabel ?? count}</span>
      </button>
    </span>
  )
}

export interface GroupHeadProps {
  label: ReactNode
  count: number
  countLabel?: ReactNode
  open: boolean
  onToggle: () => void
}

export function GroupHeadRow({ colSpan, ...head }: GroupHeadProps & { colSpan: number }) {
  return (
    <tr className="fbar-grouprow">
      <td colSpan={colSpan}>
        <GroupToggle {...head} />
      </td>
    </tr>
  )
}

export function GroupHeadTable(head: GroupHeadProps) {
  return (
    <div className="data-table-wrap">
      <table className="data-table">
        <tbody className="fbar-group">
          <GroupHeadRow colSpan={1} {...head} />
        </tbody>
      </table>
    </div>
  )
}
