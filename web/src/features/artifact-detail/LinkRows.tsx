import { Badge, Button } from '@keboola/design'
import { AppLink, ListSearch, QUICK_FILTER_THRESHOLD, matchesAllTerms } from '../../patterns'
import type { LinkItem } from './api'
import { artifactStatusWord } from './settings'
import { useUrlSearchTerm } from '../../patterns/listState'

export function LinkRows({
  title,
  empty,
  rows,
  onRemove,
  param,
}: {
  title: string
  empty: string
  rows: LinkItem[]
  onRemove?: (row: LinkItem) => void
  param: string
}) {
  const { term, setTerm } = useUrlSearchTerm(param, { count: rows.length })
  const searchable = rows.length > QUICK_FILTER_THRESHOLD || (term !== '' && rows.length > 0)
  const shown = searchable ? rows.filter((row) => matchesAllTerms([row.title], term)) : rows
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <p className="tw:m-0 tw:font-semibold">
        {title} · {rows.length}
      </p>
      {searchable && (
        <ListSearch
          count={rows.length}
          noun={{ one: 'link', other: 'links' }}
          value={term}
          onChange={setTerm}
        />
      )}
      {rows.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">{empty}</p>
      ) : shown.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">No link matches.</p>
      ) : (
        shown.map((row) => (
          <div key={`${row.kind}-${row.id}`} className="tw:flex tw:items-center tw:gap-2">
            <AppLink href={`/artifacts/${encodeURIComponent(row.id)}`}>{row.title}</AppLink>
            {artifactStatusWord(row.status) && (
              <Badge variant="pill" color="gray-inverse">
                {artifactStatusWord(row.status)}
              </Badge>
            )}
            {row.source_version ? (
              <span className="tw:text-muted-foreground">v{row.source_version}</span>
            ) : null}
            {onRemove && (
              <Button
                variant="invisible"
                size="small"
                aria-label={`Remove link to ${row.title}`}
                onClick={() => onRemove(row)}
              >
                Remove
              </Button>
            )}
          </div>
        ))
      )}
    </div>
  )
}
