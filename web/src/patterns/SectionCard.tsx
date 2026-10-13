import { Card, Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { type ReactNode, useState } from 'react'

export interface SectionCardProps {
  id: string
  title: string
  badges?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  tone?: 'danger'
  collapsible?: 'open' | 'closed'
  divider?: boolean
  children: ReactNode
}

export function SectionCard({
  id,
  title,
  badges,
  meta,
  actions,
  tone,
  collapsible,
  divider = true,
  children,
}: SectionCardProps) {
  const [open, setOpen] = useState(collapsible === 'open')
  const [initial, setInitial] = useState(collapsible)
  if (collapsible !== initial) {
    setInitial(collapsible)
    setOpen(collapsible === 'open')
  }
  const heading = collapsible ? (
    <Card.Title>
      <Collapsible.Trigger className="pattern-section__toggle">
        {title}
        <ChevronRight className="pattern-section__chevron" aria-hidden />
      </Collapsible.Trigger>
    </Card.Title>
  ) : (
    <Card.Title>{title}</Card.Title>
  )
  const header = (
    <Card.Header divider={divider} className="pattern-section__header">
      <div className="pattern-section__heading">
        {badges ? (
          <div className="pattern-section__title-row">
            {heading}
            <span className="pattern-section__badges">{badges}</span>
          </div>
        ) : (
          heading
        )}
        {meta && <div className="pattern-section__meta">{meta}</div>}
      </div>
      {actions && <div className="pattern-section__actions">{actions}</div>}
    </Card.Header>
  )
  const body = (
    <Card.Content padded className="pattern-section__body">
      {children}
    </Card.Content>
  )
  return (
    <Card
      bordered
      padding="none"
      id={id}
      className="pattern-section"
      data-tone={tone}
      data-divider={divider ? undefined : 'false'}
    >
      {collapsible ? (
        <Collapsible open={open} onOpenChange={setOpen} className="pattern-section__collapsible">
          {header}
          <Collapsible.Content forceMount hidden={!open}>
            {body}
          </Collapsible.Content>
        </Collapsible>
      ) : (
        <>
          {header}
          {body}
        </>
      )}
    </Card>
  )
}
