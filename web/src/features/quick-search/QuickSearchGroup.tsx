import type { ReactNode } from 'react'
import { GroupHeading } from '../../patterns/GroupHeading'
import { groupLabel, type QuickKind } from './model'

interface QuickSearchGroupProps {
  listId: string
  kind: QuickKind
  count?: number
  children: ReactNode
}

export const QuickSearchGroup = ({ listId, kind, count, children }: QuickSearchGroupProps) => (
  <div role="group" aria-labelledby={`${listId}-${kind}`}>
    <GroupHeading id={`${listId}-${kind}`} level="h3" label={groupLabel(kind)} count={count} />
    {children}
  </div>
)
