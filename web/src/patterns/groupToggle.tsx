import { useEffect, useRef, type ReactNode } from 'react'

export type GroupHeadingLevel = 2 | 3 | 4

let pendingFocus: string | null = null

export function GroupToggle({
  label,
  count,
  countLabel,
  open,
  onToggle,
  hint,
  end,
  level = 2,
}: GroupHeadProps) {
  const ref = useRef<HTMLButtonElement>(null)
  const key = typeof label === 'string' ? label : null
  const countText =
    countLabel === undefined || typeof countLabel === 'number'
      ? String(countLabel ?? count)
      : typeof countLabel === 'string'
        ? countLabel
        : null
  const name =
    key !== null && countText !== null ? (countText ? `${key}, ${countText}` : key) : undefined
  useEffect(() => {
    if (key !== null && pendingFocus === key) {
      pendingFocus = null
      ref.current?.focus()
    }
  })
  const heading = (
    <span role="heading" aria-level={level} className="fbar-group__heading">
      <button
        ref={ref}
        type="button"
        className="fbar-grouptoggle"
        aria-expanded={open}
        aria-label={name}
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
  if (!end && !hint) return heading
  return (
    <div className="fbar-grouphead">
      {heading}
      {hint && <span className="fbar-group__hint">{hint}</span>}
      {end && <span className="fbar-group__end">{end}</span>}
    </div>
  )
}

export interface GroupHeadProps {
  label: ReactNode
  count: number
  countLabel?: ReactNode
  open: boolean
  onToggle: () => void
  hint?: ReactNode
  end?: ReactNode
  level?: GroupHeadingLevel
  section?: boolean
}

export function GroupHeadRow({ colSpan, section, ...head }: GroupHeadProps & { colSpan: number }) {
  return (
    <tr className={section ? 'fbar-grouprow fbar-grouprow--section' : 'fbar-grouprow'}>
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
