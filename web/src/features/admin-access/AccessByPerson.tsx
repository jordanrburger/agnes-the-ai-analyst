import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  DetailPage,
  ListRow,
  Note,
  PageHeader,
  PrimaryActionButton,
  StateView,
} from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { SplitView } from '../../patterns/SplitView'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'
import { adminUserDetailApi } from '../admin-user-detail/api'
import { PAGE_SIZE, adminUsersApi } from '../admin-users/api'
import type { AdminUser } from '../admin-users/types'
import { OVERVIEW_KEY, accessApi } from './api'
import { ACCESS_HEADER } from './header'
import { GroupChips, PersonStatus, ReachList, personGroups, personName } from './PersonAccess'

const SEARCH_DEBOUNCE_MS = 250

export interface AccessByPersonProps {
  api: ApiClient
  selfId: string
  tabs: React.ReactNode
  open: string | undefined
  term: string
  onSearch: (next: { person?: string; q?: string }, push?: boolean) => void
}

function ownGroups(user: AdminUser): number {
  return user.groups.filter((g) => g.name !== 'Everyone').length
}

function groupsLine(user: AdminUser): string {
  const own = personGroups(user).filter((g) => g.name !== 'Everyone')
  return own.length ? own.map((g) => g.display_name || g.name).join(' · ') : 'Only Everyone'
}

export function AccessByPerson({ api, selfId, tabs, open, term, onSearch }: AccessByPersonProps) {
  const users = useMemo(() => adminUsersApi(api), [api])
  const detail = useMemo(() => adminUserDetailApi(api), [api])
  const access = useMemo(() => accessApi(api), [api])
  const narrow = useNarrow(SPLIT_QUERY)

  const [typed, setTyped] = useState(term)
  useEffect(() => {
    setTyped((now) => (now.trim() === term ? now : term))
  }, [term])
  const latest = useRef({ term, onSearch })
  useEffect(() => {
    latest.current = { term, onSearch }
  })
  useEffect(() => {
    const handle = window.setTimeout(() => {
      const next = typed.trim()
      if (next !== latest.current.term) latest.current.onSearch({ q: next || undefined })
    }, SEARCH_DEBOUNCE_MS)
    return () => window.clearTimeout(handle)
  }, [typed])

  const people = useQuery({
    queryKey: ['admin-access-people-list', term],
    queryFn: () => users.list({ search: term, group_id: '' }),
    placeholderData: keepPreviousData,
  })
  const overview = useQuery({ queryKey: OVERVIEW_KEY, queryFn: access.overview })
  const rows = people.data ?? []
  const listed = rows.find((u) => u.id === open)
  const single = useQuery({
    queryKey: ['admin-access-person', open],
    queryFn: () => detail.get(open!),
    enabled: Boolean(open) && !people.isPending && !listed,
    retry: false,
  })
  const selected: AdminUser | undefined =
    listed ?? single.data ?? (!narrow && !open && !term ? rows[0] : undefined)
  const reach = useQuery({
    queryKey: ['admin-users', 'detail', selected?.id, 'effective-access'],
    queryFn: () => detail.effectiveAccess(selected!.id),
    enabled: Boolean(selected),
  })

  const viewAs = useMutation({
    mutationFn: (user: AdminUser) =>
      detail.viewAs(user.id, `/admin/access/people?person=${encodeURIComponent(user.id)}`),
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

  const list = (
    <div className="split-view__list">
      <ListPaneHeader
        title="People"
        phone={narrow}
        search={{
          label: 'Search people',
          placeholder: 'Search by name or email…',
          value: typed,
          onChange: setTyped,
        }}
      />
      <div className="split-view__rows">
        {narrow && single.isError && (
          <Note tone="warn">That person has no account here any more.</Note>
        )}
        {rows.length >= PAGE_SIZE && (
          <p className="index-cell-muted tw:px-0 tw:pb-2">
            Showing the first {PAGE_SIZE}. Search to find anyone else.
          </p>
        )}
        {people.isPending ? (
          <StateView state="loading" message="Loading people" />
        ) : people.isError ? (
          <StateView state="failed" message={`Could not load people: ${people.error.message}`} />
        ) : rows.length === 0 ? (
          <StateView
            state={term ? 'nothing_found' : 'empty'}
            message={term ? `No one matches “${term}”.` : 'No people on this instance yet.'}
          />
        ) : (
          rows.map((user) => (
            <ListRow
              key={user.id}
              href={`/admin/access/people?person=${encodeURIComponent(user.id)}`}
              onClick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
                event.preventDefault()
                onSearch({ person: user.id }, true)
              }}
              selected={user.id === selected?.id}
              muted={user.active === false}
              title={personName(user)}
              sub={groupsLine(user)}
              trailing={<PersonStatus user={user} />}
            />
          ))
        )}
      </div>
    </div>
  )

  const openedId = narrow ? open : undefined
  useEffect(() => {
    if (openedId) window.scrollTo?.({ top: 0 })
  }, [openedId])

  const isSelf = selected?.id === selfId
  const canViewAs = selected !== undefined && !isSelf && selected.active !== false
  const items = reach.data?.items ?? []
  const live = items.filter((item) => !item.unresolved).length

  const pane = selected ? (
    <DetailPage<AdminUser>
      key={selected.id}
      query={{ data: selected, isPending: false, isError: false }}
      wide
      loading="Loading person"
      notFound="This person no longer exists."
      header={(user) => ({
        eyebrow: 'Person',
        title: personName(user),
        subtitle: personName(user) !== user.email ? user.email : undefined,
        back: narrow
          ? {
              href: term
                ? `/admin/access/people?q=${encodeURIComponent(term)}`
                : '/admin/access/people',
              label: 'People',
            }
          : undefined,
        badges: <PersonStatus user={user} />,
        facts: [
          { label: 'Groups', value: String(ownGroups(user)) },
          { label: 'Can use', value: reach.data ? String(live) : '…' },
        ],
        primaryAction: canViewAs ? (
          <PrimaryActionButton
            action={{
              label: viewAs.isPending ? 'Opening…' : 'View as them',
              hint: 'Opens Agnes read-only as this person. You cannot change anything until you exit.',
              onClick: () => {
                if (!viewAs.isPending) viewAs.mutate(user)
              },
            }}
          />
        ) : undefined,
        menu: [
          { label: 'Open their profile', href: `/admin/users/${encodeURIComponent(user.id)}` },
        ],
      })}
      notes={(user) => (
        <>
          {user.active === false && (
            <Note tone="neutral">
              Deactivated. They cannot sign in, so none of this reaches them until the account is
              reactivated.
            </Note>
          )}
          {isSelf && (
            <Note tone="neutral">This is you. Pick someone else to see Agnes as them.</Note>
          )}
          {reach.data?.is_admin && (
            <Note tone="neutral">
              In Admin, so they can reach everything while Admin mode is on. Below is what their
              groups grant on top of that.
            </Note>
          )}
        </>
      )}
      sections={(user) => [
        {
          id: 'groups',
          title: 'Groups',
          meta:
            ownGroups(user) > 0
              ? `${pluralize(ownGroups(user), 'group', 'groups')} besides Everyone. Everything below comes through one of them.`
              : 'Only Everyone, the group every account is in.',
          body: <GroupChips user={user} />,
        },
        {
          id: 'reach',
          title: 'What they can use',
          meta: reach.data
            ? `${pluralize(live, 'thing', 'things')} granted to their groups`
            : undefined,
          body: <ReachList access={reach} overview={overview.data} />,
        },
      ]}
    />
  ) : null

  const emptyPane = single.isError ? (
    <StateView
      state="not_found"
      message="This person has no account here any more. Pick someone from the list."
    />
  ) : people.isPending || single.isFetching ? (
    <StateView state="loading" message="Loading person" />
  ) : (
    <StateView state="empty" message="Pick a person to see their groups and what they can use." />
  )

  const paneOnly = narrow && selected !== undefined
  return (
    <div className="index-page">
      {paneOnly ? null : (
        <>
          <PageHeader {...ACCESS_HEADER} />
          {tabs}
        </>
      )}
      <SplitView
        framed={!narrow}
        paneKey={selected?.id}
        list={list}
        pane={open || !narrow ? pane : null}
        empty={emptyPane}
      />
    </div>
  )
}
