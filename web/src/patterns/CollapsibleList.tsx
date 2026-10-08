import { ButtonInline, Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'

export interface CollapsibleListItem {
  id: string
  summary: ReactNode
  detail?: ReactNode
}

export interface CollapsibleListProps {
  label: string
  items: CollapsibleListItem[]
  initialCount?: number
}

export function CollapsibleList({ label, items, initialCount = 5 }: CollapsibleListProps) {
  const listId = useId()
  const [showAll, setShowAll] = useState(false)
  const [focusIndex, setFocusIndex] = useState<number | null>(null)
  const itemRefs = useRef<(HTMLLIElement | null)[]>([])
  const hidden = Math.max(items.length - initialCount, 0)
  const visible = showAll ? items : items.slice(0, initialCount)
  const expandable = items.some((item) => item.detail)

  useEffect(() => {
    if (focusIndex === null) return
    itemRefs.current[focusIndex]?.focus()
    setFocusIndex(null)
  }, [focusIndex])

  function toggle() {
    if (!showAll) setFocusIndex(initialCount)
    setShowAll(!showAll)
  }

  return (
    <div
      className={expandable ? 'collapsible-list collapsible-list--expandable' : 'collapsible-list'}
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
            {item.detail ? (
              <Collapsible>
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
  )
}
