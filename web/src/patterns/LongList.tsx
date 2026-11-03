import { ButtonInline, SearchInput } from '@keboola/design'
import { useRef, useState, type ReactNode } from 'react'
import { pluralWord } from './pluralize'

export interface ListSearchProps {
  count: number
  noun: { one: string; other: string }
  value: string
  onChange: (value: string) => void
  placeholder?: string
  id?: string
}

export function ListSearch({ count, noun, value, onChange, placeholder, id }: ListSearchProps) {
  const plural = pluralWord(count, noun.one, noun.other)
  return (
    <SearchInput
      id={id}
      type="search"
      className="list-search"
      placeholder={placeholder ?? `Search ${count.toLocaleString('en-US')} ${plural}`}
      aria-label={`Search ${plural}`}
      autoComplete="off"
      value={value}
      disableDebounce
      allowClear
      onValueChange={onChange}
    />
  )
}

export interface LongListProps<T> {
  rows: T[]
  term?: string
  noun: { one: string; other: string }
  matches: (row: T, term: string) => boolean
  initialCount?: number
  searchFrom?: number
  expanded?: boolean
  onExpandedChange?: (expanded: boolean) => void
  children: (visible: T[], state: 'ready' | 'nothing_found') => ReactNode
}

export function LongList<T>({
  rows,
  term: controlledTerm,
  noun,
  matches,
  initialCount = 25,
  searchFrom = 10,
  expanded,
  onExpandedChange,
  children,
}: LongListProps<T>) {
  const [ownTerm, setTerm] = useState('')
  const controlled = controlledTerm !== undefined
  const term = controlled ? controlledTerm : ownTerm
  const [ownShowAll, setOwnShowAll] = useState(false)
  const showAll = expanded ?? ownShowAll
  const setShowAll = (next: boolean) => {
    setOwnShowAll(next)
    onExpandedChange?.(next)
  }
  const top = useRef<HTMLDivElement>(null)
  const searching = term.trim() !== ''
  const found = searching ? rows.filter((row) => matches(row, term.trim())) : rows
  const capped = !showAll && !searching && found.length > initialCount
  const visible = capped ? found.slice(0, initialCount) : found
  const plural = pluralWord(rows.length, noun.one, noun.other)
  return (
    <div className="long-list" ref={top}>
      {searching && controlled && (
        <span className="long-list__count long-list__count--inline" role="status">
          {found.length.toLocaleString('en-US')} of {rows.length.toLocaleString('en-US')}
        </span>
      )}
      {!controlled && (rows.length > searchFrom || searching) && (
        <div className="long-list__toolbar">
          <SearchInput
            type="search"
            className="long-list__search"
            placeholder={`Search ${rows.length.toLocaleString('en-US')} ${plural}`}
            aria-label={`Search ${plural}`}
            autoComplete="off"
            value={term}
            disableDebounce
            allowClear
            onValueChange={setTerm}
          />
          <span className="long-list__count" role="status">
            {searching
              ? `${found.length.toLocaleString('en-US')} of ${rows.length.toLocaleString('en-US')}`
              : ''}
          </span>
        </div>
      )}
      {children(visible, searching && found.length === 0 ? 'nothing_found' : 'ready')}
      {!searching && found.length > initialCount && (
        <div className="long-list__more">
          <ButtonInline
            color="muted"
            aria-expanded={!capped}
            onClick={() => {
              if (showAll) top.current?.scrollIntoView({ block: 'nearest' })
              setShowAll(!showAll)
            }}
          >
            {capped
              ? `Show all ${rows.length.toLocaleString('en-US')} ${plural}`
              : `Show the first ${initialCount}`}
          </ButtonInline>
        </div>
      )}
    </div>
  )
}
