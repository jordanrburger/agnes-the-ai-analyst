import { ButtonInline, Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'

export interface CollapsibleListItem {
  id: string
  summary: ReactNode
  detail?: ReactNode
  action?: ReactNode
  defaultOpen?: boolean
  group?: ReactNode
  groupKey?: string
}

export interface CollapsibleListProps {
  label: string
  items: CollapsibleListItem[]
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

function startsGroup(items: CollapsibleListItem[], index: number) {
  const item = items[index]
  if (!item) return false
  const group = groupOf(item)
  if (group === null) return false
  const previous = items[index - 1]
  return !previous || groupOf(previous) !== group
}

function SummaryRow({ action, children }: { action?: ReactNode; children: ReactNode }) {
  if (action == null || action === false) return children
  return (
    <div className="collapsible-list__row">
      {children}
      <span className="collapsible-list__action">{action}</span>
    </div>
  )
}

export function CollapsibleList({
  label,
  items,
  initialCount = 5,
  wrap = false,
}: CollapsibleListProps) {
  const listId = useId()
  const [showAll, setShowAll] = useState(false)
  const [focusIndex, setFocusIndex] = useState<number | null>(null)
  const itemRefs = useRef<(HTMLLIElement | null)[]>([])
  const shownCount = Math.max(Math.trunc(initialCount) || 0, 0)
  const hidden = Math.max(items.length - shownCount, 0)
  const visible = showAll ? items : items.slice(0, shownCount)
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
            tabIndex={-1}
            ref={(node) => {
              itemRefs.current[index] = node
            }}
          >
            {startsGroup(visible, index) && (
              <h3 className="collapsible-list__group">{item.group}</h3>
            )}
            {hasDetail(item) ? (
              <Collapsible defaultOpen={item.defaultOpen}>
                <SummaryRow action={item.action}>
                  <Collapsible.Trigger className="collapsible-list__summary collapsible-list__toggle">
                    <ChevronRight className="collapsible-list__chevron" aria-hidden />
                    <span className="collapsible-list__summary-text">{item.summary}</span>
                  </Collapsible.Trigger>
                </SummaryRow>
                <Collapsible.Content className="collapsible-list__detail">
                  {item.detail}
                </Collapsible.Content>
              </Collapsible>
            ) : (
              <SummaryRow action={item.action}>
                <div className="collapsible-list__summary">
                  <span className="collapsible-list__summary-text">{item.summary}</span>
                </div>
              </SummaryRow>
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
  )
}
