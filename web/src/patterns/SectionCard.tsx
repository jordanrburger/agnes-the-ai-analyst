import { Card, Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { type ReactNode, useState } from 'react'

export interface SectionCardProps {
  id: string
  title: string
  badges?: ReactNode
  meta?: ReactNode
  description?: ReactNode
  actions?: ReactNode
  tone?: 'danger'
  collapsible?: 'open' | 'closed'
  icon?: ReactNode
  leading?: ReactNode
  open?: boolean
  onOpenChange?: (open: boolean) => void
  divider?: boolean
  titleAs?: 'h2' | 'h3'
  density?: 'compact'
  children: ReactNode
}

export function SectionCard({
  id,
  title,
  badges,
  meta,
  description,
  actions,
  tone,
  collapsible,
  icon,
  leading,
  open: controlledOpen,
  onOpenChange,
  divider = true,
  titleAs = 'h3',
  density,
  children,
}: SectionCardProps) {
  const [ownOpen, setOwnOpen] = useState(collapsible === 'open')
  const [initial, setInitial] = useState(collapsible)
  if (collapsible !== initial) {
    setInitial(collapsible)
    setOwnOpen(collapsible === 'open')
  }
  const open = controlledOpen ?? ownOpen
  const setOpen = (next: boolean) => {
    setOwnOpen(next)
    onOpenChange?.(next)
  }
  const mark = icon ? (
    <span
      aria-hidden
      style={{ display: 'inline-flex', marginRight: 6, color: 'var(--ds-text-muted)' }}
    >
      {icon}
    </span>
  ) : null
  const heading = collapsible ? (
    <Card.Title as={titleAs} className="section-card__title">
      <Collapsible.Trigger className="pattern-section__toggle">
        {mark}
        {title}
        <ChevronRight className="pattern-section__chevron" aria-hidden />
      </Collapsible.Trigger>
    </Card.Title>
  ) : (
    <Card.Title as={titleAs} className="section-card__title">
      {mark}
      {title}
    </Card.Title>
  )
  const header = (
    <Card.Header
      divider={divider}
      className="pattern-section__header"
      style={icon ? { paddingLeft: 10 } : undefined}
    >
      {leading && <span className="pattern-section__leading">{leading}</span>}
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
        {description && <p className="pattern-section__description">{description}</p>}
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
      data-density={density}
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
