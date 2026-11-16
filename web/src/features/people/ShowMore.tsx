import { useState } from 'react'
import { ListRow } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'

export function useShowMore<T>(items: readonly T[], limit: number) {
  const [open, setOpen] = useState(false)
  const hidden = Math.max(items.length - limit, 0)
  return {
    shown: open ? items : items.slice(0, limit),
    hidden,
    open,
    toggle: () => setOpen((value) => !value),
  }
}

export function ShowMoreRow({
  hidden,
  open,
  toggle,
  singular,
  plural,
}: {
  hidden: number
  open: boolean
  toggle: () => void
  singular: string
  plural?: string
}) {
  if (hidden <= 0) return null
  return (
    <ListRow
      muted
      expanded={open}
      title={open ? 'Show fewer' : `Show ${pluralize(hidden, singular, plural)}`}
      onClick={toggle}
    />
  )
}
