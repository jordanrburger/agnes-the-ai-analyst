import { useState, type ReactNode } from 'react'
import { SectionCard } from '../../patterns/SectionCard'
import { cardOpen, rememberCard, type CardKey } from './model'

export function PanelCard({
  card,
  title,
  meta,
  actions,
  summary,
  children,
}: {
  card: CardKey
  title: string
  meta?: ReactNode
  actions?: ReactNode
  summary?: ReactNode
  children: ReactNode
}) {
  const [open, setOpen] = useState(() => cardOpen(card))
  return (
    <SectionCard
      id={`agent-panel-${card}`}
      title={title}
      meta={
        meta ??
        (open ? undefined : typeof summary === 'string' ? (
          <span title={summary}>{summary}</span>
        ) : (
          summary
        ))
      }
      actions={actions}
      density="compact"
      collapsible={open ? 'open' : 'closed'}
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        rememberCard(card, next)
      }}
    >
      {children}
    </SectionCard>
  )
}
