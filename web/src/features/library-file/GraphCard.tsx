import { Button } from '@keboola/design'
import { useState } from 'react'
import { GraphRow } from './GraphRow'
import { NodeList } from './NodeList'
import type { FileGraphCard } from './types'

export const GraphCard = ({ card }: { card: FileGraphCard }) => {
  const [shown, setShown] = useState<Record<string, boolean>>({})
  if (card.status.state !== 'extracted') {
    return (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <p className="tw:m-0">
          {card.status.message}
          {card.status.at ? ` ${card.status.at}` : ''}
        </p>
        {card.status.detail && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            Reason recorded: {card.status.detail}
          </p>
        )}
      </div>
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {card.status.at && (
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Read from this file on {card.status.at}
        </p>
      )}
      {card.groups.map((group) => (
        <section key={group.type} aria-label={group.label} className="tw:flex tw:flex-col tw:gap-1">
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">
            {group.label} <span className="tw:text-muted-foreground">{group.count}</span>
          </h3>
          <NodeList nodes={group.rows} />
          {group.more.length > 0 &&
            (shown[group.type] ? (
              <NodeList nodes={group.more} />
            ) : (
              <Button
                type="button"
                variant="invisible"
                size="small"
                onClick={() => setShown({ ...shown, [group.type]: true })}
              >
                Show {group.more.length} more {group.more_label}
              </Button>
            ))}
        </section>
      ))}
      {card.edges.length > 0 && (
        <section aria-label="Relationships" className="tw:flex tw:flex-col tw:gap-1">
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">
            Relationships <span className="tw:text-muted-foreground">{card.total_edges}</span>
          </h3>
          <ul className="tw:m-0 tw:list-none tw:p-0">
            {card.edges.map((e) => (
              <GraphRow key={e.id} title={`${e.src} ${e.label} ${e.dst}`} quotes={e.quotes} />
            ))}
          </ul>
        </section>
      )}
      {card.limit_applied && (
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Showing the first {card.shown_nodes} of {card.total_nodes} items
          {card.total_edges > card.shown_edges
            ? ` and ${card.shown_edges} of ${card.total_edges} relationships`
            : ''}
          .
        </p>
      )}
    </div>
  )
}
