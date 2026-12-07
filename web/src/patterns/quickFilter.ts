import { useState } from 'react'

export const QUICK_FILTER_THRESHOLD = 6

export function foldText(text: string): string {
  return text
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
}

export function matchesAllTerms(haystack: string | string[], term: string): boolean {
  const terms = foldText(term).split(/\s+/).filter(Boolean)
  if (terms.length === 0) return true
  const folded = foldText(Array.isArray(haystack) ? haystack.join(' ') : haystack)
  return terms.every((t) => folded.includes(t))
}

export interface QuickFilterNoun {
  one: string
  other: string
}

export type QuickFilter<I> =
  | { text: (item: I) => string | string[]; noun: QuickFilterNoun }
  | { onSearch: (term: string) => void; noun: QuickFilterNoun }
  | { bounded: string }
  | { elsewhere: string }
  | { debt: string }

export interface QuickFilterState<I> {
  term: string
  searching: boolean
  offered: boolean
  found: readonly I[]
  total: number
  server: boolean
  noun: QuickFilterNoun
  onChange: (term: string) => void
}

const NO_NOUN: QuickFilterNoun = { one: 'item', other: 'items' }

export function useQuickFilter<I>(
  items: readonly I[],
  search: QuickFilter<I>,
): QuickFilterState<I> {
  const [term, setTerm] = useState('')
  const searching = term.trim() !== ''
  const searchable = 'text' in search || 'onSearch' in search
  const found =
    'text' in search && searching
      ? items.filter((item) => matchesAllTerms(search.text(item), term))
      : items
  return {
    term,
    searching: searchable && searching,
    offered: searchable && (items.length > QUICK_FILTER_THRESHOLD || searching),
    found: searchable ? found : items,
    total: items.length,
    server: 'onSearch' in search,
    noun: 'noun' in search ? search.noun : NO_NOUN,
    onChange: (next) => {
      setTerm(next)
      if ('onSearch' in search) search.onSearch(next)
    },
  }
}
