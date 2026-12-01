import { Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'

export function SettingsGroup({
  title,
  note,
  defaultOpen = false,
  children,
}: {
  title: string
  note: string
  defaultOpen?: boolean
  children: ReactNode
}) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <Collapsible
      open={open}
      onOpenChange={setOpen}
      className="builder-section builder-section--group"
    >
      <div className="builder-section__head">
        <Collapsible.Trigger className="builder-section__toggle">
          <h3>
            {title}
            <span className="builder-section__note"> {note}</span>
          </h3>
          <ChevronRight className="builder-section__chevron" aria-hidden />
        </Collapsible.Trigger>
      </div>
      <Collapsible.Content forceMount hidden={!open}>
        <div className="builder-section__body">{children}</div>
      </Collapsible.Content>
    </Collapsible>
  )
}
