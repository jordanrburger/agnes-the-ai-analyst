import { useInfiniteQuery } from '@tanstack/react-query'
import { Badge } from '@keboola/design'
import { useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, ResourceName, type IndexPageBase, type IndexPageSingle } from '../../patterns'
import { useListState } from '../../patterns/listState'
import { GROUP_MEMBERS_PAGE, groupKey, peopleApi } from './api'
import {
  GROUPS_PATH,
  GROUP_ORIGIN_LABELS,
  personHref,
  personName,
  personStatusLabel,
  unitHref,
  unitLabel,
  unitScopeText,
  type PeopleGroupMember,
} from './model'
import { PersonFace } from './PeopleTable'
import { NOT_IN_DIRECTORY, chartGroupHref } from './peopleView'

export function useGroupPage({
  id,
  q,
  onSearch,
}: {
  id: string
  q: string
  onSearch: (q: string) => void
}): IndexPageBase & IndexPageSingle<PeopleGroupMember> {
  const { term, setTerm } = useListState({ q: q || undefined }, (patch) => onSearch(patch.q ?? ''))
  const query = { q: q || undefined, limit: GROUP_MEMBERS_PAGE }
  const list = useInfiniteQuery({
    queryKey: groupKey(id, query),
    queryFn: ({ pageParam }) => peopleApi.group(id, { ...query, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.members.has_more ? last.members.next_cursor : undefined),
  })
  const first = list.data?.pages[0]
  const rows = useMemo(() => list.data?.pages.flatMap((page) => page.members.data), [list.data])
  const gone = list.error instanceof ApiError && list.error.status === 404

  const nothing = !q && !term.trim() && !list.isPending && !list.isError && rows?.length === 0

  return {
    header: {
      title: first?.label ?? 'Group',
      subtitle: first?.description ?? undefined,
      back: { href: GROUPS_PATH, label: 'Groups' },
      count: first?.member_count,
      badges: first ? (
        <>
          <Badge variant="tag" color="gray-inverse">
            {GROUP_ORIGIN_LABELS[first.origin]}
          </Badge>
          {first.unlisted && (
            <Badge variant="tag" color="gray-inverse">
              Unlisted
            </Badge>
          )}
        </>
      ) : undefined,
    },
    intro:
      first?.origin === 'directory' && first.unit_path && first.unit_path.length > 0 ? (
        <>
          Members follow the directory:{' '}
          {unitScopeText(first.unit_path, first.include_below !== false)}.{' '}
          <AppLink href={unitHref(first.unit_path)}>
            Open {unitLabel(first.unit_path)} in People
          </AppLink>
        </>
      ) : undefined,
    secondaryAction: first
      ? { label: 'Show on the org chart', href: chartGroupHref(first.id) }
      : undefined,
    chrome: nothing ? 'none' : undefined,
    search: {
      label: 'Search members',
      placeholder: 'Search by name, email or unit',
      value: term,
      onChange: setTerm,
      server: true,
    },
    query: {
      data: rows,
      isPending: list.isPending,
      isError: list.isError,
      error: list.error,
      refetch: gone ? undefined : () => void list.refetch(),
      total: first?.members.total,
      truncated: list.hasNextPage,
      more: list.hasNextPage
        ? {
            busy: list.isFetchingNextPage,
            auto: false,
            error: list.isFetchNextPageError,
            onLoad: () => void list.fetchNextPage(),
          }
        : undefined,
    },
    body: {
      columns: [
        {
          id: 'person',
          header: 'Person',
          cell: (row: PeopleGroupMember) => (
            <ResourceName
              mark={<PersonFace person={row} />}
              title={personName(row)}
              href={personHref(row.email)}
              meta={[row.title, personStatusLabel(row)].filter(Boolean).join(' · ') || undefined}
            />
          ),
        },
        {
          id: 'unit',
          header: 'Unit',
          cell: (row: PeopleGroupMember) =>
            row.in_directory ? unitLabel(row.unit_path) || row.unit || '' : NOT_IN_DIRECTORY,
          col: { width: '240px' },
          compact: 'hide' as const,
        },
      ],
      rowKey: (row: PeopleGroupMember) => row.email,
      messages: {
        loading: 'Loading members…',
        empty: 'Nobody in this group is shown in People.',
        nothingFound: 'Nobody matches.',
        failed: gone ? (
          <>
            This group is not shown in People. <AppLink href={GROUPS_PATH}>All groups</AppLink>
          </>
        ) : (
          'The group could not be loaded.'
        ),
      },
    },
  }
}
