import { useRouter, useRouterState } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FacetSelection } from './facets'
import { stringifySearch } from '../searchParams'

export const SERVER_SEARCH_MAX = 200

export const serverSearchTerm = (q: string | undefined): string | undefined =>
  q?.trim().slice(0, SERVER_SEARCH_MAX).trim() || undefined

export const withSearch = (q: string | undefined): { q?: string } => {
  const term = serverSearchTerm(q)
  return term ? { q: term } : {}
}

export interface ListSearch {
  q?: string
  f?: Record<string, string[]>
}

export function listSearch(raw: Record<string, unknown>): ListSearch {
  const out: ListSearch = {}
  if (typeof raw.q === 'string' && raw.q.trim() !== '') out.q = raw.q
  if (raw.f && typeof raw.f === 'object' && !Array.isArray(raw.f)) {
    const entries = Object.entries(raw.f as Record<string, unknown>).flatMap(([key, values]) =>
      Array.isArray(values) && values.length > 0 && values.every((v) => typeof v === 'string')
        ? [[key, values as string[]] as const]
        : [],
    )
    if (entries.length > 0) out.f = Object.fromEntries(entries)
  }
  return out
}

export function useListState(
  search: ListSearch,
  update: (patch: ListSearch) => void,
  enabled = true,
) {
  const [term, setTerm] = useState(search.q ?? '')
  useEffect(() => {
    setTerm((typed) => (typed.trim() === (search.q ?? '') ? typed : (search.q ?? '')))
  }, [search.q])
  useEffect(() => {
    if (!enabled) return
    const wanted = term.trim()
    if (wanted === (search.q ?? '')) return
    const timer = window.setTimeout(() => update({ q: wanted === '' ? undefined : wanted }), 250)
    return () => window.clearTimeout(timer)
  }, [term, search.q, update, enabled])
  const selection: FacetSelection = search.f ?? {}
  const setSelection = (next: FacetSelection) => {
    const kept = Object.entries(next).filter(([, values]) => values.length > 0)
    update({
      f: kept.length > 0 ? Object.fromEntries(kept.map(([k, v]) => [k, [...v]])) : undefined,
    })
  }
  return { term, setTerm, selection, setSelection }
}

export function useUrlSearchTerm(param = 'q', enabled = true) {
  const router = useRouter()
  const routed = useRouterState({
    select: (state) => (state.location.search as Record<string, unknown>)[param],
  })
  const search = useMemo<ListSearch>(
    () =>
      routed === undefined || routed === null || String(routed).trim() === ''
        ? {}
        : { q: String(routed) },
    [routed],
  )
  const update = useCallback(
    (patch: ListSearch) => {
      if (!('q' in patch)) return
      const { pathname, search: current, hash } = router.state.location
      const next: Record<string, unknown> = { ...current }
      if (patch.q === undefined) delete next[param]
      else next[param] = patch.q
      void router.navigate({
        href: `${pathname}${stringifySearch(next)}${hash ? `#${hash}` : ''}`,
        replace: true,
        resetScroll: false,
      })
    },
    [router, param],
  )
  const { term, setTerm } = useListState(search, update, enabled)
  return { term, setTerm }
}

export function viewHref(path: string, search: ListSearch, view: string | undefined): string {
  return path + stringifySearch({ ...search, view })
}

export const openHref = <S extends ListSearch>(path: string, search: S, id: string): string =>
  path + stringifySearch({ ...search, open: id })
