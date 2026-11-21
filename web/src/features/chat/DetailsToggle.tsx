import { Button } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'

export const DetailsToggle = ({ label, children }: { label: string; children: ReactNode }) => {
  const [open, setOpen] = useState(false)
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
      <Button
        variant="invisible"
        size="small"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {open ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />}
        {label}
      </Button>
      {open && <div className="tw:flex tw:w-full tw:flex-col tw:gap-2">{children}</div>}
    </div>
  )
}
