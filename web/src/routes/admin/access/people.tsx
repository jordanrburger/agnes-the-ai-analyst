import { createFileRoute } from '@tanstack/react-router'
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { sectionTabsFor } from '../../../bootstrap'
import { humanError } from '../../../api/errorMessages'
import { IndexPage, SectionTabs, StateView, type Column } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { OVERVIEW_KEY, accessApi } from '../../../features/admin-access/api'
import { ACCESS_HEADER } from '../../../features/admin-access/header'
import {
  GroupChips,
  PersonAccess,
  PersonAvatar,
  PersonCell,
  PersonStatus,
  ViewAsButton,
  personName,
} from '../../../features/admin-access/PersonAccess'
import { adminUserDetailApi } from '../../../features/admin-user-detail/api'
import { adminUsersApi } from '../../../features/admin-users/api'
import type { AdminUser } from '../../../features/admin-users/types'

const SEARCH_DEBOUNCE_MS = 250

type PeopleSearch = { q?: string; person?: string }

function validateSearch(raw: Record<string, unknown>): PeopleSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  return { q: text(raw.q), person: text(raw.person) }
}

export const Route = createFileRoute('/admin/access/people')({
  validateSearch,
  component: AccessPeopleRoute,
})

const COLUMNS: Column<AdminUser>[] = [
  {
    id: 'person',
    header: 'Person',
    col: { width: '45%' },
    cell: (user) => (
      <span className="tw:flex tw:items-center tw:gap-2">
        <PersonCell user={user} />
        <PersonStatus user={user} />
      </span>
    ),
  },
  {
    id: 'groups',
    header: 'Groups',
    col: { width: '55%' },
    compact: 'hide',
    cell: (user) => <GroupChips user={user} limit={3} inList />,
  },
]

function AccessPeopleRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const users = useMemo(() => adminUsersApi(api), [api])
  const detail = useMemo(() => adminUserDetailApi(api), [api])
  const access = useMemo(() => accessApi(api), [api])
  const navigate = Route.useNavigate()
  const search = Route.useSearch()
  const setSearch = (next: PeopleSearch) =>
    void navigate({ resetScroll: false, search: (prev) => ({ ...prev, ...next }), replace: true })

  const [typed, setTyped] = useState(search.q ?? '')
  const term = (search.q ?? '').trim()
  // Back/forward or a tab click changes `q` under the box: follow it.
  useEffect(() => {
    setTyped((now) => (now.trim() === term ? now : term))
  }, [term])
  useEffect(() => {
    const handle = window.setTimeout(() => {
      const next = typed.trim()
      if (next !== term) setSearch({ q: next || undefined })
    }, SEARCH_DEBOUNCE_MS)
    return () => window.clearTimeout(handle)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [typed])

  const people = useQuery({
    queryKey: ['admin-access-people-list', term],
    queryFn: () => users.list({ search: term, group_id: '' }),
    placeholderData: keepPreviousData,
  })
  const overview = useQuery({ queryKey: OVERVIEW_KEY, queryFn: access.overview })
  const listed = people.data?.find((u) => u.id === search.person)
  const single = useQuery({
    queryKey: ['admin-access-person', search.person],
    queryFn: () => detail.get(search.person!),
    enabled: Boolean(search.person) && !people.isPending && !listed,
    retry: false,
  })
  const selected = listed ?? single.data
  const reach = useQuery({
    queryKey: ['admin-users', 'detail', search.person, 'effective-access'],
    queryFn: () => detail.effectiveAccess(search.person!),
    enabled: Boolean(selected),
  })
  const isSelf = selected?.id === bootstrap.user.id
  const here = selected ? `/admin/access/people?person=${encodeURIComponent(selected.id)}` : ''
  const viewAs = useMutation({
    mutationFn: (user: AdminUser) => detail.viewAs(user.id, here),
    onSuccess: ({ redirect }) => {
      try {
        new BroadcastChannel('agnes-identity').postMessage({ type: 'changed' })
      } catch {
        void 0
      }
      window.location.assign(redirect)
    },
    onError: (e: Error) => toast.error(`Could not open Agnes as them: ${humanError(e)}`),
  })

  const viewAsReason = !selected
    ? undefined
    : isSelf
      ? 'That is you. Pick someone else to see Agnes as them.'
      : selected.active === false
        ? 'Deactivated accounts cannot be viewed as.'
        : undefined

  return (
    <IndexPage<AdminUser>
      header={ACCESS_HEADER}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/access/people')} />}
      query={{
        data: people.data,
        isPending: people.isPending,
        isError: people.isError,
        error: people.error,
      }}
      search={{
        label: 'Search people',
        placeholder: 'Search people by name or email…',
        value: typed,
        onChange: setTyped,
        server: true,
      }}
      body={{
        columns: COLUMNS,
        rowKey: (user) => user.id,
        selectedKey: selected?.id,
        onRowActivate: (user) => setSearch({ person: user.id }),
        tableExtraClassName: 'data-table--stack',
        messages: {
          loading: 'Loading people…',
          empty: 'No people on this instance yet.',
          nothingFound: term ? `No one matches “${term}”.` : 'No matches.',
          failed: people.error ? `Could not load people: ${people.error.message}` : undefined,
        },
      }}
      aside={{
        open: selected !== undefined || single.isError,
        label: 'What this person can use',
        onClose: () => setSearch({ person: undefined }),
        title: selected ? personName(selected) : 'Person not found',
        subtitle: selected && personName(selected) !== selected.email ? selected.email : undefined,
        lead: selected ? <PersonAvatar user={selected} /> : undefined,
        focusKey: selected?.id,
        bar: selected
          ? {
              buttons: (
                <ViewAsButton
                  busy={viewAs.isPending}
                  blockedReason={viewAsReason}
                  onClick={() => viewAs.mutate(selected)}
                />
              ),
              fullPage: {
                href: `/admin/users/${encodeURIComponent(selected.id)}`,
                label: 'Open their profile',
              },
            }
          : undefined,
        content: selected ? (
          <PersonAccess user={selected} access={reach} overview={overview.data} />
        ) : single.isError ? (
          <StateView
            state="not_found"
            message="This person has no account here any more. Pick someone from the list."
          />
        ) : null,
      }}
    />
  )
}
