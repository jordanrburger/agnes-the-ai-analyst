import { Label } from '@keboola/design'
import type { ReactNode } from 'react'
import { FieldMark } from './FieldMark'

export function HintedField({
  label,
  required,
  note,
  hint,
  children,
}: {
  label: string
  required: boolean
  note?: string
  hint: ReactNode
  children: ReactNode
}) {
  return (
    <Label className="tw:flex tw:flex-col tw:gap-2">
      <span>
        {label} <FieldMark required={required} />
        {note && ` ${note}`}
      </span>
      {children}
      <span className="tw:text-xs tw:text-muted-foreground">{hint}</span>
    </Label>
  )
}
