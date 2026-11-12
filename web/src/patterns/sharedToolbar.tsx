import { createContext, useContext } from 'react'
import { applyFacets, appliedCount, type Facet, type FacetSelection } from './facets'
import { matchesAllTerms } from './quickFilter'

export interface SharedSection<T> {
  id: string
  name: string
  noun: string
  rows: T[] | undefined
  isPending?: boolean
  isError?: boolean
  refetch?: () => unknown
  toFlat?: (row: T) => unknown
  facets: Facet<T>[]
  searchText: (row: T) => string | string[]
}

export function sharedSection<T>(section: SharedSection<T>): SharedSection<unknown> {
  return section as unknown as SharedSection<unknown>
}

export interface SharedState {
  term: string
  selection: FacetSelection
  sections: SharedSection<unknown>[]
  compare?: (a: unknown, b: unknown) => number
}

export function filterSection(state: SharedState, section: SharedSection<unknown>, all: unknown[]) {
  const term = state.term.trim()
  const own = new Set(section.facets.map((f) => f.key))
  const selection = Object.fromEntries(Object.entries(state.selection).filter(([k]) => own.has(k)))
  const searched =
    term !== '' ? all.filter((r) => matchesAllTerms(section.searchText(r), term)) : all
  const rows = applyFacets(searched, section.facets, selection)
  return { rows, narrowed: term !== '' || appliedCount(selection) > 0 }
}

const SharedToolbarContext = createContext<SharedState | null>(null)

export const SharedToolbarProvider = SharedToolbarContext.Provider

export interface TaggedRow {
  section: string
  row: unknown
}

export function mergeFacets(sections: SharedSection<unknown>[]): {
  list: Facet<TaggedRow>[]
  rows: TaggedRow[]
} {
  const keys = [...new Set(sections.flatMap((s) => s.facets.map((f) => f.key)))]
  const list = keys.map((key) => {
    const members = sections.flatMap((s) => {
      const facet = s.facets.find((f) => f.key === key)
      return facet ? [{ section: s, facet }] : []
    })
    const first = members[0]!.facet
    const shared = members.length === sections.length
    const label = shared
      ? first.label
      : `${members.map((m) => m.section.name).join(' / ')} · ${first.label}`
    const counts = members.some((m) => m.facet.counts)
      ? Object.fromEntries(
          members.reduce((acc, m) => {
            for (const [value, n] of Object.entries(m.facet.counts ?? {}))
              acc.set(value, (acc.get(value) ?? 0) + n)
            return acc
          }, new Map<string, number>()),
        )
      : undefined
    return {
      ...first,
      label,
      counts,
      display: members.some((m) => m.facet.display)
        ? (value: string) => {
            for (const m of members) {
              const text = m.facet.display?.(value)
              if (text !== undefined && text !== value) return text
            }
            return value
          }
        : undefined,
      values: (tagged: TaggedRow) => {
        const member = members.find((m) => m.section.id === tagged.section)
        return member ? member.facet.values(tagged.row) : []
      },
    }
  })
  const rows = sections.flatMap((s) => (s.rows ?? []).map((row) => ({ section: s.id, row })))
  return { list, rows }
}

export function useSharedSection<T>(id: string | undefined) {
  const state = useContext(SharedToolbarContext)
  if (id === undefined) return null
  const section = state?.sections.find((s) => s.id === id) as SharedSection<T> | undefined
  if (!state || !section)
    throw new Error(
      `IndexSection "${id}" needs an IndexPage \`sharedToolbar\` section with that id`,
    )
  const own = filterSection(state, section as SharedSection<unknown>, [])
  const { compare } = state
  return {
    section,
    narrowed: own.narrowed,
    filter: (all: T[]) => {
      const { rows } = filterSection(state, section as SharedSection<unknown>, all)
      const toFlat = section.toFlat
      if (!compare || !toFlat) return rows as T[]
      return [...(rows as T[])].sort((a, b) => compare(toFlat(a), toFlat(b)))
    },
  }
}
