import { useQueries, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IDENTITY_COLORS, type IdentityColor } from '../../patterns/identityColors'
import { GROUP_MEMBERS_PAGE, PEOPLE_KEY, groupsKey, peopleApi, personKey } from './api'
import type { GroupOrigin, PeopleGroupMember } from './model'
import { MAX_COLOURED_GROUPS, groupIds, groupsParam, type PeopleSearch } from './peopleView'

export const GROUP_PALETTE: readonly IdentityColor[] = IDENTITY_COLORS.slice(0, MAX_COLOURED_GROUPS)

export const MEMBERS_BOUND = 1000

const LARGEST_POOL = 50

const KEY_SEPARATOR = '\u0000'

export interface LayerGroup {
  id: string
  label: string
  origin: GroupOrigin | undefined
  memberCount: number | undefined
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
  groups: LayerGroup[]
  coloured: string[]
  membership: ReadonlyMap<string, readonly LayerGroup[]>
  overlaps: GroupOverlap[]
  rows: PeopleGroupMember[]
  loading: boolean
  full: boolean
  toggle: (id: string, on: boolean) => void
  add: (id: string) => void
}

export interface LoadedGroup {
  id: string
  label: string
  origin: GroupOrigin
  memberCount: number
  members: PeopleGroupMember[]
}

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
    members: members.slice(0, MEMBERS_BOUND),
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
          first: first.label,
          second: second.label,
          count,
        })
    })
  })
  return pairs.sort((a, b) => b.count - a.count || a.key.localeCompare(b.key))
}

export function useGroupsLayer({
  enabled,
  search,
  email,
  onChange,
}: {
  enabled: boolean
  search: PeopleSearch
  email: string | null | undefined
  onChange: (groups: string) => void
}): GroupsLayer {
  const named = groupIds(search.groups)
  const own = useQuery({
    queryKey: personKey(email ?? ''),
    queryFn: () => peopleApi.person(email ?? ''),
    enabled: enabled && !named && Boolean(email),
  })
  const ownIds = (own.data?.groups ?? []).map((group) => group.id)
  const needLargest = enabled && !named && !own.isPending && ownIds.length === 0
  const largest = useQuery({
    queryKey: groupsKey({ limit: LARGEST_POOL }),
    queryFn: () => peopleApi.groups({ limit: LARGEST_POOL }),
    enabled: needLargest,
  })
  const largestIds = [...(largest.data?.data ?? [])]
    .sort((a, b) => b.member_count - a.member_count)
    .map((group) => group.id)
  const defaults = (ownIds.length > 0 ? ownIds : largestIds).slice(0, MAX_COLOURED_GROUPS)
  const colouredKey = (named ?? defaults).join(KEY_SEPARATOR)
  const coloured = useMemo(
    () => (colouredKey === '' ? [] : colouredKey.split(KEY_SEPARATOR)),
    [colouredKey],
  )
  const [extra, setExtra] = useState<readonly string[]>([])
  const listed = useMemo(() => [...new Set([...coloured, ...extra])], [coloured, extra])
  const loaded = useQueries({
    queries: listed.map((id) => ({
      queryKey: layerGroupKey(id),
      queryFn: () => loadGroupMembers(id),
      enabled,
      staleTime: 60_000,
    })),
  })
  const groups: LayerGroup[] = listed.map((id, index) => {
    const query = loaded[index]
    const slot = coloured.indexOf(id)
    return {
      id,
      label: query?.data?.label ?? id,
      origin: query?.data?.origin,
      memberCount: query?.data?.memberCount,
      colour: slot >= 0 ? GROUP_PALETTE[slot] : undefined,
      members: new Set((query?.data?.members ?? []).map((member) => member.email.toLowerCase())),
      loading: Boolean(query?.isPending),
      failed: Boolean(query?.isError),
      retry: () => void query?.refetch(),
    }
  })
  const lit = groups.filter((group) => group.colour)
  const membership = new Map<string, LayerGroup[]>()
  lit.forEach((group) =>
    group.members.forEach((member) =>
      membership.set(member, [...(membership.get(member) ?? []), group]),
    ),
  )
  const seen = new Map<string, PeopleGroupMember>()
  loaded.forEach((query, index) => {
    if (!coloured.includes(listed[index] ?? '')) return
    query.data?.members.forEach((member) => {
      const key = member.email.toLowerCase()
      if (!seen.has(key)) seen.set(key, member)
    })
  })
  const rows = [...seen.values()]
  const toggle = (id: string, on: boolean) => {
    const rest = coloured.filter((value) => value !== id)
    if (!on) return onChange(groupsParam(rest))
    if (coloured.includes(id) || coloured.length >= MAX_COLOURED_GROUPS) return
    onChange(groupsParam([...coloured, id]))
  }
  const add = (id: string) => {
    setExtra((prev) => (prev.includes(id) ? prev : [...prev, id]))
    toggle(id, true)
  }
  return {
    active: enabled,
    groups,
    coloured,
    membership,
    overlaps: overlapsOf(lit),
    rows,
    loading: lit.some((group) => group.loading),
    full: coloured.length >= MAX_COLOURED_GROUPS,
    toggle,
    add,
  }
}
