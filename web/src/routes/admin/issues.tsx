import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { listSearch, useUrlSearchTerm } from '../../patterns/listState'
import {
  ExclusiveFacetFilter,
  IndexPage,
  Note,
  SidePanel,
  type ExclusiveFacet,
} from '../../patterns'
import { useCommentComposer } from '../../features/issues/useCommentComposer'
import {
  DETAIL_REFRESH_MS,
  issuesApi,
  LIST_REFRESH_MS,
  type MirrorGap,
} from '../../features/issues/api'
import { issueColumns } from '../../features/issues/columns'
import { IssueAdminPanel } from '../../features/issues/IssueAdminPanel'
import { useIssueResponderPanel } from '../../features/issues/useIssueResponderPanel'
import {
  IssueDetailSheetBody,
  issueDetailSubtitle,
  issueDetailTitle,
} from '../../features/issues/IssueDetailSheet'
import type { IssueQueueRow, IssueQueueStatus } from '../../features/issues/types'
import { useIssueParticipantsPanel } from '../../features/issues/IssueParticipantsPanel'
import { humanError } from '../../api/errorMessages'
import { brandNames } from '../../brand'
import { useValidatedSearch } from '../../useValidatedSearch'

const SUBJECT = 'Everything reported from inside the product, across every reporter.'

const STATUS_FACET: ExclusiveFacet = {
  key: 'status',
  label: 'Filter by status',
  options: [
    { value: 'active', label: 'Open' },
    { value: 'resolved', label: 'Resolved' },
    { value: 'all', label: 'All' },
  ],
  defaultValue: 'active',
}

const QUERY_BASE = ['admin-issues'] as const

type AdminIssuesSearch = { report?: string; q?: string }

function validateSearch(raw: Record<string, unknown>): AdminIssuesSearch {
  const { q } = listSearch(raw)
  return {
    ...(typeof raw.report === 'string' && raw.report !== '' ? { report: raw.report } : {}),
    ...(q ? { q } : {}),
  }
}

export const Route = createFileRoute('/admin/issues')({
  validateSearch,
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
  const [status, setStatus] = useState<IssueQueueStatus>('active')
  const { report: openId, q } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { term, setTerm } = useUrlSearchTerm()

  const openReport = (id: string | null) => {
    void navigate({
      resetScroll: false,
      search: { ...(q ? { q } : {}), ...(id ? { report: id } : {}) },
      replace: true,
    })
  }

  const issues = useQuery({
    queryKey: [...QUERY_BASE, status, q ?? ''],
    queryFn: () => client.list(status, q),
    refetchInterval: LIST_REFRESH_MS,
  })

  const detail = useQuery({
    queryKey: [...QUERY_BASE, 'detail', openId],
    queryFn: () => client.detail(openId!),
    enabled: openId !== undefined,
    refetchInterval: DETAIL_REFRESH_MS,
  })

  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: QUERY_BASE }),
    [queryClient],
  )

  const participantsPanel = useIssueParticipantsPanel(client, detail.data, refresh, () =>
    openReport(null),
  )
  const responderPanel = useIssueResponderPanel(client, detail.data, refresh, {
    trackedNotice: true,
  })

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

  const composer = useCommentComposer({
    issueId: openId,
    postComment: client.comment,
    onChanged: refresh,
    toast,
    repliesClosed: detail.data?.replies_open === false,
    maxUploadBytes: detail.data?.max_upload_bytes,
  })

  useEffect(() => {
    if (issues.error) toast('Failed to load: ' + humanError(issues.error), 'error')
  }, [issues.error])

  const rows = issues.data?.rows
  const showCategory =
    issues.data?.categorizes ?? (rows ?? []).some((r) => Boolean(r.external_category))

  return (
    <IndexPage
      header={{
        eyebrow: `${brandNames(bootstrap.instance).full} Content`,
        title: 'Issue reports',
        subtitle: SUBJECT,
        menu:
          bootstrap.issue_triage === true
            ? [{ label: 'Issue triage', href: '/admin/issues/triage' }]
            : undefined,
      }}
      notice={<MirrorGapNote gap={issues.data?.mirrorGap ?? []} />}
      search={{
        label: 'Search reports',
        placeholder: 'Title, message, reporter or #number…',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      filter={
        <ExclusiveFacetFilter
          facet={STATUS_FACET}
          value={status}
          onChange={(next) => setStatus(next as IssueQueueStatus)}
        />
      }
      query={{
        data: rows,
        isPending: issues.isPending,
        isError: issues.isError,
        error: issues.error,
      }}
      body={{
        columns: issueColumns(showCategory, {
          basePath: '/admin/issues',
          showTeam: (rows ?? []).some((r) => r.responder != null),
          showTicket:
            issues.data?.categorizes === true || (rows ?? []).some((r) => Boolean(r.external_key)),
          onOpen: (r) => openReport(r.id),
        }),
        rowKey: (r: IssueQueueRow) => r.id,
        onRowActivate: (r: IssueQueueRow) => openReport(r.id),
        tableExtraClassName: 'iss-table',
        messages: {
          loading: 'Loading reports…',
          empty: 'No reports.',
          failed: issues.error ? 'Failed to load: ' + issues.error.message : undefined,
        },
      }}
    >
      <SidePanel
        open={openId !== undefined}
        onOpenChange={(open) => !open && openReport(null)}
        title={issueDetailTitle(detail.data)}
        subtitle={issueDetailSubtitle(detail.data)}
      >
        <IssueDetailSheetBody
          detail={detail.data}
          loading={detail.isPending}
          failed={detail.isError ? detail : null}
          composer={composer}
          viewer="admin"
          participantsPanel={participantsPanel}
          onOpenReport={openReport}
          adminPanel={
            detail.data ? (
              <>
                {responderPanel}
                <IssueAdminPanel
                  detail={detail.data}
                  showResolve={!detail.data.triage}
                  onResolve={(note) => resolve.mutate(note)}
                  resolving={resolve.isPending}
                  onUnlink={(reason) => unlink.mutate(reason)}
                  unlinking={unlink.isPending}
                  onAwaitingReporter={(waiting) => awaiting.mutate(waiting)}
                  awaitingReporterPending={awaiting.isPending}
                />
              </>
            ) : null
          }
        />
      </SidePanel>
    </IndexPage>
  )
}
