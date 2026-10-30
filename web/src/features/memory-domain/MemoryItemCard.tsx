import type { ReactNode } from 'react'
import { StatusMark } from '../../patterns'
import type { MemoryItem } from './types'

export interface MemoryItemCardProps {
  item: MemoryItem
  marks?: ReactNode
  footer?: ReactNode
}

export const MemoryItemCard = ({ item, marks, footer }: MemoryItemCardProps) => (
  <article
    data-item-id={item.id}
    className="tw:flex tw:flex-col tw:gap-2 tw:border tw:border-border tw:p-4"
    style={{ borderRadius: 'var(--ds-radius-card)' }}
  >
    <header className="tw:flex tw:items-start tw:gap-3">
      <h3 className="tw:m-0 tw:flex-1 tw:text-base tw:font-semibold">{item.title || 'Untitled'}</h3>
      {item.disputed && <StatusMark tone="needs-you" label="Disputed" />}
      {marks}
    </header>
    <p className="tw:m-0 tw:whitespace-pre-wrap tw:text-sm">{item.content}</p>
    {(item.revision || footer) && (
      <footer className="tw:text-xs tw:text-muted-foreground">
        {item.revision ? `Revision ${item.revision}` : null}
        {footer}
      </footer>
    )}
  </article>
)
