import type { ReactNode } from 'react'
import { ListRow } from '../../patterns'
import { SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'

export interface AccessRowProps {
  title: ReactNode
  sub?: ReactNode
  note?: ReactNode
  mark?: ReactNode
  muted?: boolean
  actions: ReactNode
}

export function AccessRow({ actions, ...row }: AccessRowProps) {
  const stacked = useNarrow(SPLIT_QUERY)
  const text = (
    <ListRow interactive={false} clamp={99} {...row} action={stacked ? undefined : actions} />
  )
  return stacked ? (
    <div className="tw:flex tw:flex-col tw:gap-1">
      {text}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">{actions}</div>
    </div>
  ) : (
    text
  )
}
