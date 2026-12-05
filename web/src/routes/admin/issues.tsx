import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useMemo } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { IndexPage, Note } from '../../patterns'
import { issuesApi, type MirrorGap } from '../../features/issues/api'
import { IssueAdminPanel } from '../../features/issues/IssueAdminPanel'
import {
  listStateOf,
  useIssuesList,
  validateIssuesSearch,
  type IssuesSearch,
} from '../../features/issues/useIssuesList'
import type { IssueQueueRow } from '../../features/issues/types'
import type { IssueFilterKey } from '../../features/issues/issueFacets'
import { humanError } from '../../api/errorMessages'
import { brandNames } from '../../brand'
import { stringifySearch } from '../../searchParams'
import { useValidatedSearch } from '../../useValidatedSearch'

const SUBJECT = 'Everything reported from inside the product, across every reporter.'

const QUERY_BASE = ['admin-issues'] as const

const FILTERS: readonly IssueFilterKey[] = ['team', 'category', 'reporter', 'parked', 'created']

export const Route = createFileRoute('/admin/issues')({
  validateSearch: validateIssuesSearch,
  component: AdminIssuesRoute,
})

function MirrorGapNote({ gap }: { gap: MirrorGap[] }) {
  if (gap.length === 0) return null
  return (
    <Note tone="neutral" id="iss-mirror-gap">
      <strong>Some reports here are waiting for a tracker</strong>
      <p>
        Reports on this instance are waiting to reach an external support tracker and cannot, and
        their reporters are not told so. Rows already carrying a tracker key are unaffected. Leaving
        mirroring off is a valid choice; this only says which configuration is in force. Mirroring
        needs each of these, and every one below is currently unset or unusable:
      </p>
      <ul>
        {gap.map((g) => (
          <li key={g.name}>
            <code>{g.name}</code> &mdash; {g.why}
          </li>
        ))}
      </ul>
      <p>
        Each is read from this server&rsquo;s environment first.{' '}
        <code>AGNES_SUPPORT_INTAKE_URL</code> and <code>AGNES_SUPPORT_CUTOVER_AT</code> can instead
        be set in the <em>Support mirror</em> section of{' '}
        <AppLink href="/admin/server-config">Instance settings</AppLink>, and the secret in its{' '}
        <em>Support mirror secrets</em> card (stored in the vault, never shown again). A save there
        takes effect without a restart.
      </p>
    </Note>
  )
}

function AdminIssuesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => issuesApi(api), [api])
  const queryClient = useQueryClient()
  const search = useValidatedSearch(Route)
  const openId = search.report
  const navigate = Route.useNavigate()

  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: QUERY_BASE }),
    [queryClient],
  )

  const resolve = useMutation({
    mutationFn: (note: string) => client.resolve(openId!, note),
    onSuccess: (done) => {
      toast('Resolved #' + (done.number ?? '') + '.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast(humanError(e), 'error'),
  })

  const awaiting = useMutation({
    mutationFn: (waiting: boolean) => client.awaitingReporter(openId!, waiting),
    onSuccess: (done, waiting) => {
      toast(
        waiting
          ? 'Marked #' + (done.number ?? '') + ' waiting on its reporter.'
          : '#' + (done.number ?? '') + ' is back to open.',
        'success',
      )
      return refresh()
    },
    onError: (e: Error) => {
      toast(humanError(e), 'error')
      return refresh()
    },
  })

  const unlink = useMutation({
    mutationFn: (reason: string) => client.unlinkExternal(openId!, reason),
    onSuccess: (done) => {
      toast(
        done.cleared_external_key
          ? 'Released #' + done.number + ' from ' + done.cleared_external_key + '.'
          : 'Cleared the send failure on #' + done.number + '.',
        'success',
      )
      return refresh()
    },
    onError: (e: Error) => toast(humanError(e), 'error'),
  })

  const list = useIssuesList({
    client,
    queryBase: QUERY_BASE,
    search,
    update: (patch) =>
      void navigate({
        resetScroll: false,
        search: (prev: IssuesSearch) => ({ ...prev, ...patch }),
        replace: true,
      }),
    source: { key: 'all', load: client.list },
    filters: FILTERS,
    header: {
      eyebrow: `${brandNames(bootstrap.instance).full} Content`,
      title: 'Issue reports',
      subtitle: SUBJECT,
      menu:
        bootstrap.issue_triage === true
          ? [{ label: 'Issue triage', href: '/admin/issues/triage' }]
          : undefined,
    },
    notice: (page) => <MirrorGapNote gap={page?.mirrorGap ?? []} />,
    searchPlaceholder: 'Title, message, reporter or #number…',
    table: {
      basePath: '/admin/issues' + stringifySearch(listStateOf(search, FILTERS)),
    },
    messages: { loading: 'Loading reports…', empty: 'No reports.' },
    panel: {
      viewer: () => 'admin',
      responder: { trackedNotice: true },
      actions: (detail, responderPanel) =>
        detail ? (
          <>
            {responderPanel}
            <IssueAdminPanel
              detail={detail}
              showResolve={!detail.triage}
              onResolve={(note) => resolve.mutate(note)}
              resolving={resolve.isPending}
              onUnlink={(reason) => unlink.mutate(reason)}
              unlinking={unlink.isPending}
              onAwaitingReporter={(waiting) => awaiting.mutate(waiting)}
              awaitingReporterPending={awaiting.isPending}
            />
          </>
        ) : null,
    },
  })

  return (
    <IndexPage<IssueQueueRow> {...list.props} search={list.search}>
      {list.body}
    </IndexPage>
  )
}
