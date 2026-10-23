import { SearchInput } from '@keboola/design'
import { Fragment, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from './quickFilter'

export interface ChoiceListItem<T extends string> {
  value: T
  title: ReactNode
  description?: ReactNode
  leading?: ReactNode
  detail?: ReactNode
  searchText?: string
  group?: string
}

export interface ChoiceListProps<T extends string> {
  label: string
  items: readonly ChoiceListItem<T>[]
  value: T
  onChange: (value: T) => void
  describe?: 'chosen' | 'always'
  followHover?: boolean
}

const HOVER_INTENT_MS = 90

export function ChoiceList<T extends string>({
  label,
  items,
  value,
  onChange,
  describe = 'chosen',
  followHover = false,
}: ChoiceListProps<T>) {
  const refs = useRef<(HTMLButtonElement | null)[]>([])
  const hover = useRef<number | undefined>(undefined)
  const [query, setQuery] = useState('')
  const searchable = items.length > QUICK_FILTER_THRESHOLD
  const shown = searchable ? items.filter((item) => matchesAllTerms(itemText(item), query)) : items
  const focusIndex = Math.max(
    0,
    shown.findIndex((item) => item.value === value),
  )
  const move = (event: KeyboardEvent, index: number) => {
    const last = shown.length - 1
    const target: Record<string, number> = {
      ArrowDown: index === last ? 0 : index + 1,
      ArrowRight: index === last ? 0 : index + 1,
      ArrowUp: index === 0 ? last : index - 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    }
    const next = target[event.key]
    const item = next === undefined ? undefined : shown[next]
    if (next === undefined || !item) return
    event.preventDefault()
    onChange(item.value)
    refs.current[next]?.focus()
  }
  const group = (
    <div role="radiogroup" aria-label={label} className="choice-list">
      {shown.map((item, index) => {
        const chosen = item.value === value
        const tabStop = index === focusIndex
        const opensGroup = item.group !== undefined && item.group !== shown[index - 1]?.group
        return (
          <Fragment key={item.value}>
            {opensGroup && <p className="choice-list__group">{item.group}</p>}
            <button
              ref={(el) => {
                refs.current[index] = el
              }}
              type="button"
              role="radio"
              aria-checked={chosen}
              tabIndex={tabStop ? 0 : -1}
              className={chosen ? 'choice-list__item is-chosen' : 'choice-list__item'}
              onClick={() => onChange(item.value)}
              onKeyDown={(event) => move(event, index)}
              onMouseEnter={
                followHover
                  ? () => {
                      window.clearTimeout(hover.current)
                      hover.current = window.setTimeout(() => onChange(item.value), HOVER_INTENT_MS)
                    }
                  : undefined
              }
              onMouseLeave={followHover ? () => window.clearTimeout(hover.current) : undefined}
            >
              {item.leading && <span className="choice-list__leading">{item.leading}</span>}
              <span className="choice-list__text">
                <span className="choice-list__title">{item.title}</span>
                {(chosen || describe === 'always') && item.description && (
                  <span className="choice-list__description">{item.description}</span>
                )}
              </span>
            </button>
            {chosen && item.detail && <div className="choice-list__detail">{item.detail}</div>}
          </Fragment>
        )
      })}
    </div>
  )
  if (!searchable) return group
  return (
    <div className="choice-list__filtered">
      <SearchInput
        type="search"
        sizing="small"
        placeholder="Search…"
        aria-label={`Search ${label}`}
        autoComplete="off"
        value={query}
        disableDebounce
        allowClear
        onValueChange={setQuery}
      />
      {shown.length === 0 ? <p className="choice-list__empty">No matches</p> : group}
    </div>
  )
}

function itemText<T extends string>(item: ChoiceListItem<T>): string[] {
  if (item.searchText !== undefined) return [item.searchText]
  return [item.title, item.description].filter((part): part is string => typeof part === 'string')
}
