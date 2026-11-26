import type { ReactNode } from 'react'
import { ListRow } from '../../patterns'

const FULL_TEXT_LINES = 40

export interface TextRow {
  key: string
  title: ReactNode
  body?: ReactNode
  action?: ReactNode
}

export function TextRows({ label, rows }: { label: string; rows: TextRow[] }) {
  return (
    <div role="list" aria-label={label}>
      {rows.map((row) => (
        <div role="listitem" key={row.key}>
          <ListRow
            interactive={false}
            title={row.title}
            sub={row.body}
            action={row.action}
            clamp={FULL_TEXT_LINES}
          />
        </div>
      ))}
    </div>
  )
}
