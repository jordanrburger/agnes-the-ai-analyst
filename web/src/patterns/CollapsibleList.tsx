import { ButtonInline, Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { QuickFiltered } from './LongList'
import { useQuickFilter, type QuickFilter } from './quickFilter'

export interface CollapsibleListItem {
  id: string
  summary: ReactNode
  detail?: ReactNode
  defaultOpen?: boolean
  group?: ReactNode
  groupKey?: string
}

export interface CollapsibleListProps<I extends CollapsibleListItem = CollapsibleListItem> {
  label: string
  items: I[]
  search: QuickFilter<I>
  initialCount?: number
  wrap?: boolean
}

function hasDetail(item: CollapsibleListItem) {
  return item.detail != null && item.detail !== false && item.detail !== true && item.detail !== ''
}

function groupOf(item: CollapsibleListItem): unknown {
  if (item.group == null || item.group === false || item.group === true || item.group === '') {
    return null
  }
  if (item.groupKey != null) return item.groupKey
  return item.group
}

function startsGroup(items: readonly CollapsibleListItem[], index: number) {
  const item = items[index]
  if (!item) return false
  const group = groupOf(item)
  if (group === null) return false
  const previous = items[index - 1]
  return !previous || groupOf(previous) !== group
}

export function CollapsibleList<I extends CollapsibleListItem>({
  label,
  items: all,
  search,
  initialCount = 5,
  wrap = false,
}: CollapsibleListProps<I>) {
  const filter = useQuickFilter(all, search)
  const items = filter.found
  const listId = useId()
  const [showAll, setShowAll] = useState(false)
  const [focusIndex, setFocusIndex] = useState<number | null>(null)
  const itemRefs = useRef<(HTMLLIElement | null)[]>([])
  const shownCount = Math.max(Math.trunc(initialCount) || 0, 0)
  const hidden = filter.searching ? 0 : Math.max(items.length - shownCount, 0)
  const matched = new Set<CollapsibleListItem>(items)
  const visible = filter.searching
    ? [...items, ...all.filter((item) => !matched.has(item))]
    : showAll
      ? items
      : items.slice(0, shownCount)
  const shown = visible.filter((item) => matched.has(item))
  const groupStarts = new Set(shown.filter((_, index) => startsGroup(shown, index)))
  const expandable = items.some(hasDetail)

  useEffect(() => {
    if (focusIndex === null) return
    itemRefs.current[focusIndex]?.focus()
    setFocusIndex(null)
  }, [focusIndex])

  function toggle() {
    if (!showAll) setFocusIndex(shownCount)
    setShowAll(!showAll)
  }

  return (
    <QuickFiltered filter={filter} keepMounted>
      <div
        className={[
          'collapsible-list',
          expandable && 'collapsible-list--expandable',
          wrap && 'collapsible-list--wrap',
        ]
          .filter(Boolean)
          .join(' ')}
      >
        <ul className="collapsible-list__items" id={listId} aria-label={label}>
          {visible.map((item, index) => (
            <li
              key={item.id}
              className="collapsible-list__item"
              hidden={!matched.has(item) || undefined}
              tabIndex={-1}
              ref={(node) => {
                itemRefs.current[index] = node
              }}
            >
              {groupStarts.has(item) && <h3 className="collapsible-list__group">{item.group}</h3>}
              {hasDetail(item) ? (
                <Collapsible defaultOpen={item.defaultOpen}>
                  <Collapsible.Trigger className="collapsible-list__summary collapsible-list__toggle">
                    <ChevronRight className="collapsible-list__chevron" aria-hidden />
                    <span className="collapsible-list__summary-text">{item.summary}</span>
                  </Collapsible.Trigger>
                  <Collapsible.Content className="collapsible-list__detail">
                    {item.detail}
                  </Collapsible.Content>
                </Collapsible>
              ) : (
                <div className="collapsible-list__summary">
                  <span className="collapsible-list__summary-text">{item.summary}</span>
                </div>
              )}
            </li>
          ))}
        </ul>
        {hidden > 0 && (
          <ButtonInline
            className="collapsible-list__more"
            color="link"
            aria-expanded={showAll}
            aria-controls={listId}
            onClick={toggle}
          >
            {showAll ? 'Show fewer' : `Show ${hidden} more`}
          </ButtonInline>
        )}
      </div>
    </QuickFiltered>
  )
}
