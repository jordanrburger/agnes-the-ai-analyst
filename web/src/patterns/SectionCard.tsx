import { Card } from '@keboola/design'
import type { ReactNode } from 'react'

export interface SectionCardProps {
  id: string
  title: string
  badges?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  tone?: 'danger'
  children: ReactNode
}

export function SectionCard({
  id,
  title,
  badges,
  meta,
  actions,
  tone,
  children,
}: SectionCardProps) {
  return (
    <Card bordered padding="none" id={id} className="pattern-section" data-tone={tone}>
      <Card.Header divider>
        <div className="pattern-section__heading">
          {badges ? (
            <div className="pattern-section__title-row">
              <Card.Title>{title}</Card.Title>
              <span className="pattern-section__badges">{badges}</span>
            </div>
          ) : (
            <Card.Title>{title}</Card.Title>
          )}
          {meta && <div className="pattern-section__meta">{meta}</div>}
        </div>
        {actions && <div className="pattern-section__actions">{actions}</div>}
      </Card.Header>
      <Card.Content padded className="pattern-section__body">
        {children}
      </Card.Content>
    </Card>
  )
}
