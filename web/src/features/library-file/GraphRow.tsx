import { AlertTriangle } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import { AppLink, ListRow } from '../../patterns'
import type { FileGraphNode, FileGraphQuote } from './types'

const quoteLabel = (quotes: FileGraphQuote[]) =>
  quotes.length === 1 ? 'Quote' : `${quotes.length} quotes`

export interface GraphRowProps {
  title: ReactNode
  sub?: ReactNode
  quotes: FileGraphQuote[]
  node?: FileGraphNode
}

export const GraphRow = ({ title, sub, quotes, node }: GraphRowProps) => {
  const [open, setOpen] = useState(false)
  const row =
    quotes.length > 0 ? (
      <ListRow
        title={title}
        sub={sub}
        meta={quoteLabel(quotes)}
        expanded={open}
        onClick={() => setOpen(!open)}
      />
    ) : (
      <ListRow interactive={false} title={title} sub={sub} />
    )
  return (
    <li>
      {row}
      {open &&
        quotes.map((q, i) => (
          <blockquote key={i} className="tw:my-1 tw:ml-4 tw:text-sm tw:text-muted-foreground">
            {q.quote}
          </blockquote>
        ))}
      {node?.disagreements.map((a) => (
        <p key={a.label} className="tw:m-0 tw:flex tw:gap-1 tw:text-xs tw:text-muted-foreground">
          <AlertTriangle aria-hidden size={12} />
          <span>
            {a.label} differs elsewhere:{' '}
            {a.elsewhere.map((other, i) => (
              <span key={i}>
                <strong>{other.value}</strong> in{' '}
                {other.documents.map((d, j) => (
                  <span key={j}>
                    {d.url ? <AppLink href={d.url}>{d.name}</AppLink> : d.name}
                    {d.date ? ` (${d.date})` : ''}
                    {j < other.documents.length - 1 ? ', ' : ''}
                  </span>
                ))}
                {i < a.elsewhere.length - 1 ? '; ' : ''}
              </span>
            ))}
          </span>
        </p>
      ))}
    </li>
  )
}
