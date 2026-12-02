import { useInfiniteQuery } from '@tanstack/react-query'
import { Badge } from '@keboola/design'
import { useMemo } from 'react'
import { ResourceName, type IndexPageBase, type IndexPageSingle } from '../../patterns'
import { useListState } from '../../patterns/listState'
import { pluralize } from '../../patterns/pluralize'
import { GROUPS_PAGE, groupsKey, peopleApi } from './api'
import { GROUP_ORIGIN_LABELS, groupHref, type PeopleGroupRow } from './model'

export function useGroupsPage({
  q,
  onSearch,
}: {
  q: string
  onSearch: (q: string) => void
}): IndexPageBase & IndexPageSingle<PeopleGroupRow> {
  const { term, setTerm } = useListState({ q: q || undefined }, (patch) => onSearch(patch.q ?? ''))
  const query = { q: q || undefined, limit: GROUPS_PAGE }
  const list = useInfiniteQuery({
    queryKey: groupsKey(query),
    queryFn: ({ pageParam }) => peopleApi.groups({ ...query, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more ? last.next_cursor : undefined),
  })
  const rows = useMemo(() => list.data?.pages.flatMap((page) => page.data), [list.data])

  const nothing = !q && !term.trim() && !list.isPending && !list.isError && rows?.length === 0

  return {
    header: {
      title: 'Groups',
      subtitle: 'Who is in which access group. Admins manage groups; this page only shows them.',
      count: 'auto',
      back: { href: '/people', label: 'People' },
    },
    chrome: nothing ? 'none' : undefined,
    search: {
      label: 'Search groups',
      placeholder: 'Search by group name',
      value: term,
      onChange: setTerm,
      server: true,
    },
    query: {
      data: rows,
      isPending: list.isPending,
      isError: list.isError,
      error: list.error,
      refetch: () => void list.refetch(),
      total: list.data?.pages[0]?.total,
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
          id: 'group',
          header: 'Group',
          cell: (row: PeopleGroupRow) => (
            <ResourceName
              title={row.label}
              href={groupHref(row.id)}
              meta={row.description ?? undefined}
              badge={
                row.unlisted ? (
                  <Badge variant="tag" color="gray-inverse">
                    Unlisted
                  </Badge>
                ) : undefined
              }
            />
          ),
        },
        {
          id: 'source',
          header: 'Source',
          cell: (row: PeopleGroupRow) => GROUP_ORIGIN_LABELS[row.origin],
          col: { width: '200px' },
          compact: 'hide' as const,
        },
        {
          id: 'people',
          header: 'People',
          cell: (row: PeopleGroupRow) => pluralize(row.member_count, 'person', 'people'),
          col: { width: '140px' },
        },
      ],
      rowKey: (row: PeopleGroupRow) => row.id,
      messages: {
        loading: 'Loading groups…',
        empty: 'No groups to show yet.',
        nothingFound: 'No group matches.',
        failed: 'Groups could not be loaded.',
      },
    },
  }
}
