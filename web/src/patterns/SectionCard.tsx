import { Card } from '@keboola/design'
import type { ReactNode } from 'react'

export interface SectionCardProps {
  id: string
  title: string
  meta?: ReactNode
  actions?: ReactNode
  tone?: 'danger'
  children: ReactNode
}

export function SectionCard({ id, title, meta, actions, tone, children }: SectionCardProps) {
  return (
    <Card bordered padding="none" id={id} className="section-card" data-tone={tone}>
      <Card.Header divider>
        <div className="section-card__heading">
          <Card.Title>{title}</Card.Title>
          {meta && <div className="section-card__meta">{meta}</div>}
        </div>
        {actions && <div className="section-card__actions">{actions}</div>}
      </Card.Header>
      <Card.Content padded>{children}</Card.Content>
    </Card>
  )
}
