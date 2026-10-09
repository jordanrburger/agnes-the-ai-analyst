import { Card, Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import type { ReactNode } from 'react'

export interface SectionCardProps {
  id: string
  title: string
  badges?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  tone?: 'danger'
  collapsible?: 'open' | 'closed'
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
  children,
}: SectionCardProps) {
  const heading = collapsible ? (
    <Card.Title>
      <Collapsible.Trigger className="pattern-section__toggle">
        <ChevronRight className="pattern-section__chevron" aria-hidden />
        {title}
      </Collapsible.Trigger>
    </Card.Title>
  ) : (
    <Card.Title>{title}</Card.Title>
  )
  const header = (
    <Card.Header divider>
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
    <Card bordered padding="none" id={id} className="pattern-section" data-tone={tone}>
      {collapsible ? (
        <Collapsible defaultOpen={collapsible === 'open'} className="pattern-section__collapsible">
          {header}
          <Collapsible.Content>{body}</Collapsible.Content>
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
