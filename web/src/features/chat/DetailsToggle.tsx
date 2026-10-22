import { ButtonInline } from '@keboola/design'
import { useState, type ReactNode } from 'react'

export const DetailsToggle = ({ label, children }: { label: string; children: ReactNode }) => {
  const [open, setOpen] = useState(false)
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <ButtonInline color="link" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {label}
      </ButtonInline>
      {open && children}
    </div>
  )
}
