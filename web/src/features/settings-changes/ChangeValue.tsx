import { ButtonInline } from '@keboola/design'
import { useState } from 'react'

const PREVIEW_CHARS = 200

const textOf = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return '—'
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

export function ChangeValue({ value, struck = false }: { value: unknown; struck?: boolean }) {
  const [open, setOpen] = useState(false)
  const text = textOf(value)
  const long = text.length > PREVIEW_CHARS
  const shown = long && !open ? `${text.slice(0, PREVIEW_CHARS).trimEnd()}…` : text
  return (
    <span className={struck ? 'tw:text-muted-foreground tw:line-through' : undefined}>
      {shown}
      {long && (
        <>
          {' '}
          <ButtonInline onClick={() => setOpen((was) => !was)} aria-expanded={open}>
            {open ? 'Show less' : 'Show all'}
          </ButtonInline>
        </>
      )}
    </span>
  )
}
