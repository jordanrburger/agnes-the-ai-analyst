import { Button } from '@keboola/design'
import { AppLink, CollapsibleList, ListRow, Note } from '../../patterns'
import {
  PARTIAL,
  coverageText,
  explain,
  explanationText,
  headingLabel,
  type NearbyPair,
  type NearbyResult,
  type Place,
} from './nearby'

export interface NearbyAdd {
  onAdd: (item: NearbyResult) => void
  adding: string | null
  busy: boolean
}

export interface NearbyResultsProps {
  label: string
  items: NearbyResult[]
  placeOf: (item: NearbyResult, pair?: NearbyPair) => Place
  partial?: boolean
  add?: NearbyAdd
}

export function NearbyResults({ label, items, placeOf, partial, add }: NearbyResultsProps) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <ul aria-label={label} className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
        {items.map((item) => (
          <NearbyRow
            key={`${item.artifact_id}-${item.page_id ?? ''}`}
            item={item}
            placeOf={placeOf}
            add={add}
          />
        ))}
      </ul>
      {partial && <Note tone="neutral">{PARTIAL}</Note>}
    </div>
  )
}

function NearbyRow({
  item,
  placeOf,
  add,
}: {
  item: NearbyResult
  placeOf: (item: NearbyResult, pair?: NearbyPair) => Place
  add?: NearbyAdd
}) {
  const title = item.page_title?.trim() || item.title.trim() || 'Untitled artifact'
  const explained = explain(item)
  const place = placeOf(item, item.pairs[0])
  const context = item.page_title?.trim()
    ? `Page of ${item.title.trim() || 'Untitled artifact'}`
    : ''
  const addable = add !== undefined && !item.already_linked
  const coverage = coverageText(explained)
  const sub = [context, addable ? coverage : '', explanationText(explained)]
    .filter(Boolean)
    .join(' · ')
  const adding = add?.adding === item.artifact_id
  return (
    <li className="tw:flex tw:flex-col tw:gap-1">
      <ListRow
        href={place.href}
        newTab={place.external}
        aria-label={place.external ? `${title}, opens in a new tab` : undefined}
        title={title}
        sub={sub || undefined}
        note={item.already_linked ? 'Related' : undefined}
        meta={addable ? undefined : coverage}
        action={
          add && addable ? (
            <Button
              variant="invisible"
              size="small"
              disabled={add.busy}
              onClick={() => add.onAdd(item)}
            >
              {adding ? 'Adding…' : 'Add to related'}
            </Button>
          ) : undefined
        }
      />
      {item.pairs.length > 0 && (
        <CollapsibleList
          search={{ bounded: 'One disclosure that explains the match.' }}
          label={`Why ${title} matches`}
          items={[
            {
              id: 'why',
              summary: 'Why it matches',
              detail: <PairList item={item} placeOf={placeOf} />,
            },
          ]}
        />
      )}
    </li>
  )
}

function PairList({
  item,
  placeOf,
}: {
  item: NearbyResult
  placeOf: (item: NearbyResult, pair?: NearbyPair) => Place
}) {
  return (
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0 tw:text-sm">
      {item.pairs.map((pair, at) => {
        const place = placeOf(item, pair)
        return (
          <li key={at} className="tw:flex tw:flex-col tw:gap-0.5">
            <span>
              <span title={pair.source_heading || undefined}>
                {headingLabel(pair.source_heading)}
              </span>
              {' → '}
              <AppLink
                href={place.href}
                external={place.external}
                title={pair.heading || undefined}
              >
                {headingLabel(pair.heading)}
              </AppLink>
            </span>
            {pair.snippet && <span className="tw:text-muted-foreground">{pair.snippet}</span>}
          </li>
        )
      })}
    </ul>
  )
}
