import { ButtonInline, SearchInput } from '@keboola/design'
import { useRef, useState, type ReactNode } from 'react'
import { pluralWord } from './pluralize'
import { formatNumber } from './numberFormat'
import { NothingFound } from './NothingFound'
import type { QuickFilterNoun, QuickFilterState } from './quickFilter'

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
      placeholder={placeholder ?? `Search ${formatNumber(count)} ${plural}`}
      aria-label={`Search ${plural}`}
      autoComplete="off"
      value={value}
      disableDebounce
      allowClear
      onValueChange={onChange}
    />
  )
}

export interface QuickFilterBarProps {
  total: number
  noun: QuickFilterNoun
  value: string
  onChange: (value: string) => void
  count: string
}

export function QuickFilterBar({ total, noun, value, onChange, count }: QuickFilterBarProps) {
  const plural = pluralWord(total, noun.one, noun.other)
  return (
    <div className="long-list__toolbar">
      <SearchInput
        type="search"
        className="long-list__search"
        placeholder={`Search ${formatNumber(total)} ${plural}`}
        aria-label={`Search ${plural}`}
        autoComplete="off"
        value={value}
        disableDebounce
        allowClear
        onValueChange={onChange}
      />
      <span className="long-list__count" role="status">
        {count}
      </span>
    </div>
  )
}

export function QuickFiltered<I>({
  filter,
  keepMounted = false,
  children,
}: {
  filter: QuickFilterState<I>
  keepMounted?: boolean
  children: ReactNode
}) {
  if (!filter.offered) return children
  const nothingFound = filter.searching && filter.found.length === 0
  const count =
    filter.searching && !filter.server
      ? `${formatNumber(filter.found.length)} of ${formatNumber(filter.total)}`
      : ''
  return (
    <>
      <QuickFilterBar
        total={filter.total}
        noun={filter.noun}
        value={filter.term}
        onChange={filter.onChange}
        count={count}
      />
      {nothingFound && (
        <NothingFound term={filter.term} filtered={false} onClear={() => filter.onChange('')} />
      )}
      {(keepMounted || !nothingFound) && children}
    </>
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
          {formatNumber(found.length)} of {formatNumber(rows.length)}
        </span>
      )}
      {!controlled && (rows.length > searchFrom || searching) && (
        <QuickFilterBar
          total={rows.length}
          noun={noun}
          value={term}
          onChange={setTerm}
          count={searching ? `${formatNumber(found.length)} of ${formatNumber(rows.length)}` : ''}
        />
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
              ? `Show all ${formatNumber(rows.length)} ${plural}`
              : `Show the first ${initialCount}`}
          </ButtonInline>
        </div>
      )}
    </div>
  )
}
