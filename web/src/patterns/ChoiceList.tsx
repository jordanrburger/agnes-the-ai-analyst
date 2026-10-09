import { Fragment, useRef, type KeyboardEvent, type ReactNode } from 'react'

export interface ChoiceListItem<T extends string> {
  value: T
  title: ReactNode
  /** Shown under the title of the chosen item only. */
  description?: ReactNode
  /** A small glyph or tile before the title, such as a `KindTile`. */
  leading?: ReactNode
  /** Content that opens under the chosen item, outside its button, so it can hold
      links and buttons: the detail itself on a narrow screen. */
  detail?: ReactNode
}

export interface ChoiceListProps<T extends string> {
  label: string
  items: readonly ChoiceListItem<T>[]
  value: T
  onChange: (value: T) => void
}

/** A vertical list that picks one item, for a list-and-detail layout: the chosen
    item is filled and opens its description, the rest show a title only. It is a
    radio group, so Tab enters it once and the arrow keys move the choice. */
export function ChoiceList<T extends string>({
  label,
  items,
  value,
  onChange,
}: ChoiceListProps<T>) {
  const refs = useRef<(HTMLButtonElement | null)[]>([])
  const move = (event: KeyboardEvent, index: number) => {
    const last = items.length - 1
    const target: Record<string, number> = {
      ArrowDown: index === last ? 0 : index + 1,
      ArrowRight: index === last ? 0 : index + 1,
      ArrowUp: index === 0 ? last : index - 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    }
    const next = target[event.key]
    const item = next === undefined ? undefined : items[next]
    if (next === undefined || !item) return
    event.preventDefault()
    onChange(item.value)
    refs.current[next]?.focus()
  }
  return (
    <div role="radiogroup" aria-label={label} className="choice-list">
      {items.map((item, index) => {
        const chosen = item.value === value
        return (
          <Fragment key={item.value}>
            <button
              ref={(el) => {
                refs.current[index] = el
              }}
              type="button"
              role="radio"
              aria-checked={chosen}
              tabIndex={chosen ? 0 : -1}
              className={chosen ? 'choice-list__item is-chosen' : 'choice-list__item'}
              onClick={() => onChange(item.value)}
              onKeyDown={(event) => move(event, index)}
            >
              {item.leading && <span className="choice-list__leading">{item.leading}</span>}
              <span className="choice-list__text">
                <span className="choice-list__title">{item.title}</span>
                {chosen && item.description && (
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
}
