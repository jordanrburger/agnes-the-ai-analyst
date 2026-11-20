import { useQueries, useQuery, type UseQueryResult } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { IDENTITY_COLORS, type IdentityColor } from '../../patterns/identityColors'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { GROUP_MEMBERS_PAGE, PEOPLE_KEY, peopleApi, personKey } from './api'
import type { GroupOrigin, PeopleGroupMember } from './model'
import { effectiveHighlight } from './peopleScope'
import {
  MAX_COLOURED_GROUPS,
  groupIds,
  groupsParam,
  peopleHref,
  type PeopleSearch,
  type PeopleViewId,
} from './peopleView'

export const GROUP_PALETTE: readonly IdentityColor[] = IDENTITY_COLORS.slice(0, MAX_COLOURED_GROUPS)

export const MEMBERS_BOUND = 1000

const KEY_SEPARATOR = '\u0000'

export interface LayerGroup {
  id: string
  label: string | undefined
  origin: GroupOrigin | undefined
  memberCount: number | undefined
  listed: number | undefined
  loadedCount: number
  truncated: boolean
  on: boolean
  slot: number | undefined
  colour: IdentityColor | undefined
  members: ReadonlySet<string>
  loading: boolean
  failed: boolean
  retry: () => void
}

export interface GroupOverlap {
  key: string
  first: string
  second: string
  count: number
}

export interface GroupsLayer {
  active: boolean
  own: boolean
  deciding: boolean
  groups: LayerGroup[]
  coloured: string[]
  membership: ReadonlyMap<string, readonly LayerGroup[]>
  overlaps: GroupOverlap[]
  rows: PeopleGroupMember[]
  loading: boolean
  failed: boolean
  error: unknown
  truncated: boolean
  full: boolean
  toggle: (id: string, on: boolean) => void
  add: (id: string, label?: string, extra?: LayerChange) => void
  retry: () => void
}

export type LayerChange = Pick<PeopleSearch, 'hl' | 'groups' | 'q'>

export interface LoadedGroup {
  id: string
  label: string
  origin: GroupOrigin
  memberCount: number
  listed: number
  members: PeopleGroupMember[]
}

export interface LayerVisit {
  key: string
  seen: readonly string[]
  slots: ReadonlyMap<string, number>
  memory: ReadonlyMap<string, number>
}

export const EMPTY_VISIT: LayerVisit = { key: '', seen: [], slots: new Map(), memory: new Map() }

export const layerGroupKey = (id: string) => [...PEOPLE_KEY, 'group-layer', id] as const

export async function loadGroupMembers(id: string): Promise<LoadedGroup> {
  const members: PeopleGroupMember[] = []
  let cursor: string | null = null
  let head: Awaited<ReturnType<typeof peopleApi.group>> | undefined
  do {
    const page = await peopleApi.group(id, { limit: GROUP_MEMBERS_PAGE, cursor })
    head ??= page
    members.push(...page.members.data)
    cursor = page.members.has_more ? (page.members.next_cursor ?? null) : null
  } while (cursor && members.length < MEMBERS_BOUND)
  return {
    id,
    label: head.label,
    origin: head.origin,
    memberCount: head.member_count,
    listed: head.members.total,
    members: members.slice(0, MEMBERS_BOUND),
  }
}

export function nextVisit(
  visit: LayerVisit,
  coloured: readonly string[],
  extra: readonly string[] = [],
): LayerVisit {
  const slots = new Map<string, number>()
  const taken = new Set<number>()
  const place = (id: string, slot: number) => {
    slots.set(id, slot)
    taken.add(slot)
  }
  coloured.forEach((id) => {
    const held = visit.slots.get(id)
    if (held !== undefined && !taken.has(held)) place(id, held)
  })
  coloured.forEach((id) => {
    const old = visit.memory.get(id)
    if (!slots.has(id) && old !== undefined && !taken.has(old)) place(id, old)
  })
  coloured.forEach((id) => {
    if (slots.has(id)) return
    const free = GROUP_PALETTE.findIndex((_, slot) => !taken.has(slot))
    if (free >= 0) place(id, free)
  })
  return {
    key: coloured.join(KEY_SEPARATOR),
    seen: [...new Set([...visit.seen, ...coloured, ...extra])],
    slots,
    memory: new Map([...visit.memory, ...slots]),
  }
}

export function overlapsOf(groups: readonly LayerGroup[]): GroupOverlap[] {
  const pairs: GroupOverlap[] = []
  groups.forEach((first, index) => {
    groups.slice(index + 1).forEach((second) => {
      const [small, large] =
        first.members.size <= second.members.size ? [first, second] : [second, first]
      let count = 0
      small.members.forEach((email) => {
        if (large.members.has(email)) count += 1
      })
      if (count > 0)
        pairs.push({
          key: `${first.id}|${second.id}`,
          first: first.label ?? '',
          second: second.label ?? '',
          count,
        })
    })
  })
  return pairs.sort((a, b) => b.count - a.count || a.key.localeCompare(b.key))
}

interface Loaded {
  data: LoadedGroup | undefined
  pending: boolean
  failed: boolean
  error: unknown
  refetch: () => unknown
}

function pickLoaded(results: UseQueryResult<LoadedGroup>[]): Loaded[] {
  return results.map((result) => ({
    data: result.data,
    pending: result.isPending,
    failed: result.isError,
    error: result.error,
    refetch: result.refetch,
  }))
}

const bySlot = (a: LayerGroup, b: LayerGroup) => (a.slot ?? 0) - (b.slot ?? 0)

export function useGroupsLayer({
  enabled,
  search,
  email,
  onChange,
}: {
  enabled: boolean
  search: PeopleSearch
  email: string | null | undefined
  onChange: (next: LayerChange) => void
}): GroupsLayer {
  const named = groupIds(search.groups)
  const asksOwn = enabled && named === undefined && Boolean(email)
  const own = useQuery({
    queryKey: personKey(email ?? ''),
    queryFn: () => peopleApi.person(email ?? ''),
    enabled: asksOwn,
  })
  const deciding = asksOwn && own.isPending
  const ownGroups = own.data?.groups
  const ownLabels = useMemo(
    () => new Map((ownGroups ?? []).map((group) => [group.id, group.label])),
    [ownGroups],
  )
  const defaults = (ownGroups ?? []).slice(0, MAX_COLOURED_GROUPS).map((group) => group.id)
  const colouredKey = (enabled && !deciding ? (named ?? defaults) : []).join(KEY_SEPARATOR)
  const coloured = useMemo(
    () => (colouredKey === '' ? [] : colouredKey.split(KEY_SEPARATOR)),
    [colouredKey],
  )
  const [stored, setStored] = useState<LayerVisit>(EMPTY_VISIT)
  const visit = stored.key === colouredKey ? stored : nextVisit(stored, coloured)
  if (visit !== stored) setStored(visit)
  const [picked, setPicked] = useState<ReadonlyMap<string, string>>(new Map())
  const listed = useMemo(
    () => (enabled ? [...new Set([...visit.seen, ...coloured])] : []),
    [enabled, visit.seen, coloured],
  )
  const slots = visit.slots
  const loaded = useQueries({
    queries: listed.map((id) => ({
      queryKey: layerGroupKey(id),
      queryFn: () => loadGroupMembers(id),
      enabled: slots.has(id),
      staleTime: 60_000,
    })),
    combine: pickLoaded,
  })
  const groups = useMemo<LayerGroup[]>(
    () =>
      listed.map((id, index) => {
        const query = loaded[index]
        const data = query?.data
        const slot = slots.get(id)
        const on = slot !== undefined
        const loadedCount = data?.members.length ?? 0
        return {
          id,
          label: data?.label ?? picked.get(id) ?? ownLabels.get(id),
          origin: data?.origin,
          memberCount: data?.memberCount,
          listed: data?.listed,
          loadedCount,
          truncated: data !== undefined && loadedCount < data.listed,
          on,
          slot,
          colour: slot !== undefined ? GROUP_PALETTE[slot] : undefined,
          members: new Set((data?.members ?? []).map((member) => member.email.toLowerCase())),
          loading: on && Boolean(query?.pending),
          failed: on && Boolean(query?.failed),
          retry: () => void query?.refetch(),
        }
      }),
    [listed, loaded, slots, picked, ownLabels],
  )
  const lit = useMemo(() => groups.filter((group) => group.on).sort(bySlot), [groups])
  const membership = useMemo(() => {
    const map = new Map<string, LayerGroup[]>()
    lit.forEach((group) =>
      group.members.forEach((member) => map.set(member, [...(map.get(member) ?? []), group])),
    )
    return map
  }, [lit])
  const rows = useMemo(() => {
    const seen = new Map<string, PeopleGroupMember>()
    lit.forEach((group) => {
      loaded[listed.indexOf(group.id)]?.data?.members.forEach((member) => {
        const key = member.email.toLowerCase()
        if (!seen.has(key)) seen.set(key, member)
      })
    })
    return [...seen.values()]
  }, [lit, loaded, listed])
  const overlaps = useMemo(
    () => overlapsOf(lit.filter((group) => !group.loading && !group.failed)),
    [lit],
  )
  const failing = lit.filter((group) => group.failed)
  const full = coloured.length >= MAX_COLOURED_GROUPS
  const toggle = (id: string, on: boolean) => {
    if (!on) return onChange({ groups: groupsParam(coloured.filter((value) => value !== id)) })
    if (coloured.includes(id) || full) return
    onChange({ groups: groupsParam([...coloured, id]) })
  }
  const add = (id: string, label?: string, extra: LayerChange = {}) => {
    if (label) setPicked((prev) => new Map([...prev, [id, label]]))
    if (!enabled) return onChange({ ...extra, hl: 'groups', groups: groupsParam([id]) })
    setStored((prev) => ({ ...prev, seen: [...new Set([...prev.seen, id])] }))
    if (coloured.includes(id)) return onChange(extra)
    if (full) {
      toast.info(
        `${pluralize(MAX_COLOURED_GROUPS, 'group is', 'groups are')} coloured already. Turn one off in the legend to colour ${label ?? groups.find((group) => group.id === id)?.label ?? 'this group'}.`,
      )
      return onChange(extra)
    }
    onChange({ ...extra, groups: groupsParam([...coloured, id]) })
  }
  return {
    active: enabled,
    own: named === undefined,
    deciding,
    groups,
    coloured,
    membership,
    overlaps,
    rows,
    loading: deciding || lit.some((group) => group.loading),
    failed: failing.length > 0,
    error: failing.length > 0 ? loaded[listed.indexOf(failing[0]?.id ?? '')]?.error : undefined,
    truncated: lit.some((group) => group.truncated),
    full,
    toggle,
    add,
    retry: () => failing.forEach((group) => group.retry()),
  }
}

export function usePeopleGroupsLayer({
  search,
  email,
  isAdmin,
  view,
}: {
  search: PeopleSearch
  email: string | null | undefined
  isAdmin: boolean
  view: PeopleViewId
}): GroupsLayer {
  const navigate = useNavigate()
  return useGroupsLayer({
    enabled: effectiveHighlight(search, isAdmin) === 'groups',
    search,
    email,
    onChange: (next) =>
      void navigate({
        href: peopleHref({ ...search, ...next }, view),
        replace: true,
        resetScroll: false,
      }),
  })
}
