import { Button, RadioGroup, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import { KEYS as DETAIL_KEYS } from '../../artifact-detail/api'
import {
  AppLink,
  CodeBlock,
  ListRow,
  Note,
  SidePanelSection,
  StateView,
  formatTimestamp,
  relativeAgo,
} from '../../../patterns'
import { SettingGroup, SettingRow } from '../../../patterns/SettingRow'
import { toast } from '../../../patterns/toast'
import { SelectRow, SwitchRow, errorText } from './autosave'
import {
  VersionLock,
  VersionLocks,
  lockLabel,
  type SaveVersionLock,
} from '../../artifact-detail/VersionLock'
import {
  dataDraft,
  dataPut,
  dataSummary,
  type DataDraft,
  type DataMode,
  type DataSettings,
  type SettingsContext,
} from './model'
import { humanError } from '../../../api/errorMessages'
import { pluralize, pluralWord } from '../../../patterns/pluralize'

type DataResponse = components['schemas']['ArtifactDataResponse']
type Review = components['schemas']['ArtifactCodeReview']

function detailText(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string') return d
  if (d && typeof d === 'object' && 'message' in d)
    return String((d as { message: unknown }).message)
  return fallback
}

export function DataSection({
  api,
  id,
  settings,
  ctx,
  isAdmin,
}: {
  api: ApiClient
  id: string
  settings: DataSettings | undefined
  ctx: SettingsContext
  isAdmin: boolean
}) {
  const queryClient = useQueryClient()
  const path = { artifact_id: id }
  const server = useMemo(() => dataDraft(settings), [settings])
  const savedMode = server.data_mode
  const [draft, setDraft] = useState<DataDraft>(server)
  const [problem, setProblem] = useState<{ kind: 'missing' | 'failed'; message: string } | null>(
    null,
  )
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    setDraft(server)
    setProblem(null)
  }, [server])
  const apply = async (next: DataDraft) => {
    setDraft(next)
    setProblem(null)
    const put = dataPut(next, {
      hasAccounts: ctx.backing_accounts.length > 0,
      remoteShown: ctx.remote_tables_available && next.data_mode !== 'none',
    })
    if (put.problem || !put.body) {
      setProblem({ kind: 'missing', message: put.problem ?? '' })
      return
    }
    setSaving(true)
    try {
      const { error, response } = await api.PUT('/api/artifacts/{artifact_id}/data-settings', {
        params: { path },
        body: put.body,
      } as never)
      if (error || !response.ok)
        throw new Error(errorText(error, 'The data settings couldn’t be saved.'))
      toast.success('Saved')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
        queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(id) }),
      ])
    } catch (e) {
      setDraft(server)
      throw e
    } finally {
      setSaving(false)
    }
  }
  const reloadDataAfter = (ms: number) =>
    window.setTimeout(
      () => void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id, 'data'] }),
      ms,
    )
  const saveLock: SaveVersionLock = async (name, lock) => {
    const { error, response } = await api.PUT('/api/artifacts/{artifact_id}/data-settings', {
      params: { path },
      body: { certified_locks: { [name]: lock } },
    } as never)
    if (error || !response.ok)
      throw new Error(errorText(error, 'The version lock couldn’t be saved.'))
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
      queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(id) }),
    ])
    if (!lock && savedMode === 'shared') [2000, 6000, 15000, 35000, 70000].forEach(reloadDataAfter)
  }
  const data = useQuery({
    queryKey: ['artifact-viewer', id, 'data'],
    queryFn: async () => {
      const {
        data: body,
        error,
        response,
      } = await api.GET('/api/artifacts/{artifact_id}/data', {
        params: { path },
      } as never)
      if (error || !response.ok) throw new Error('Could not load data')
      return body as unknown as DataResponse
    },
  })
  const review = useQuery({
    queryKey: ['artifact-viewer', id, 'code-review'],
    queryFn: async () => {
      const {
        data: body,
        error,
        response,
      } = await api.GET('/api/artifacts/{artifact_id}/code-review', { params: { path } } as never)
      if (error || !response.ok) throw new Error('Could not load the security check')
      return body as unknown as Review
    },
    enabled: savedMode === 'viewer',
  })
  const refresh = useMutation({
    mutationFn: async () => {
      const { error, response } = await api.POST('/api/artifacts/{artifact_id}/data/refresh', {
        params: { path },
        body: {},
      } as never)
      if (error || !response.ok) throw new Error(detailText(error, 'Could not start the refresh'))
    },
    onSuccess: () => {
      toast.success('Refresh requested')
      reloadDataAfter(2000)
    },
    onError: (e) => toast.error(humanError(e)),
  })
  const account = ctx.backing_accounts.find((a) => a.id === draft.identity)
  const authors = ctx.viewer_authors
  const viewerLocked = !!authors && !authors.approved && !isAdmin && savedMode !== 'viewer'
  const cadenceItems = (
    ctx.cadence_choices.some((c) => c.value === draft.cadence)
      ? ctx.cadence_choices
      : [
          { value: draft.cadence, label: `Every ${draft.cadence} seconds (current)` },
          ...ctx.cadence_choices,
        ]
  ).map((c) => ({ value: c.value, label: c.label }))
  const authorsText = authors
    ? isAdmin
      ? `You’re an Admin, so you can always choose “Each reader sees their own”. Other authors need to be in the “${authors.group}” group.`
      : authors.approved
        ? `You can choose “Each reader sees their own”: you’re in the “${authors.group}” group.`
        : `Only members of the “${authors.group}” group and Admins can choose “Each reader sees their own”. Ask an admin to add you.`
    : null
  const d = data.data
  const accountsLink = isAdmin ? (
    <AppLink href="/admin/users#sa-table" external>
      {ctx.other_service_accounts > 0
        ? `${pluralize(ctx.other_service_accounts, 'other service account')} ${pluralWord(ctx.other_service_accounts, 'is', 'are')} not enabled. Enable one in Service accounts ↗`
        : 'Manage service accounts ↗'}
    </AppLink>
  ) : null
  const identityMissing = problem?.kind === 'missing' && draft.data_mode === 'shared'
  return (
    <SidePanelSection
      title="Data"
      description="An artifact can show live numbers from the catalog."
    >
      {problem?.kind === 'failed' && <Note tone="danger">{problem.message}</Note>}
      <SettingGroup>
        <SettingRow
          layout="stacked"
          label="Live data"
          description={
            <>
              Whose access the numbers are fetched with. {authorsText}{' '}
              {isAdmin && authors?.group_id && (
                <AppLink href={`/admin/access?group=${encodeURIComponent(authors.group_id)}`}>
                  Manage group
                </AppLink>
              )}
            </>
          }
          control={({ controlId, descriptionId }) => (
            <RadioGroup<DataMode>
              id={controlId}
              aria-describedby={descriptionId}
              variant="radio"
              orientation="vertical"
              value={draft.data_mode}
              disabled={saving}
              onValueChange={(data_mode) =>
                void apply({ ...draft, data_mode }).catch((e) =>
                  setProblem({
                    kind: 'failed',
                    message: humanError(e),
                  }),
                )
              }
            >
              <RadioGroup.Item
                value="none"
                description="The artifact shows only what is written in it."
              >
                No live data
              </RadioGroup.Item>
              <RadioGroup.Item
                value="shared"
                description="Runs under a shared account an admin set up. Everyone who can open the artifact sees the same numbers."
              >
                Same data for everyone
              </RadioGroup.Item>
              <RadioGroup.Item
                value="viewer"
                disabled={viewerLocked}
                description="Runs as the person reading, with their own access. Two readers may see different numbers. Each version's code is security-checked before readers' data appears."
              >
                Each reader sees their own
              </RadioGroup.Item>
            </RadioGroup>
          )}
        />
        {draft.data_mode === 'shared' &&
          (ctx.backing_accounts.length > 0 ? (
            <SelectRow
              layout="stacked"
              label="Shared account"
              description={
                <>
                  {account
                    ? account.audience_names.length
                      ? `May serve readers in: ${account.audience_names.join(', ')}.`
                      : 'This account may not serve any group yet.'
                    : 'Pick the account the numbers are fetched with.'}{' '}
                  Its access is used, not yours or the reader’s.{' '}
                  {isAdmin && account && (
                    <AppLink href={`/admin/users/${encodeURIComponent(account.id)}`} external>
                      Open account ↗
                    </AppLink>
                  )}{' '}
                  {accountsLink}
                </>
              }
              placeholder="Choose an account…"
              disabled={saving}
              value={draft.identity}
              items={ctx.backing_accounts.map((a) => ({
                value: a.id,
                label: a.unreadable_tables?.length
                  ? `${a.label} (cannot read ${a.unreadable_tables.join(', ')})`
                  : a.label,
              }))}
              save={(identity) => apply({ ...draft, identity })}
            />
          ) : (
            <SettingRow
              label="Shared account"
              description={
                <>
                  No shared account is available for artifacts yet. Ask an admin to allow one; they
                  choose which groups it may serve. {accountsLink}
                </>
              }
              control={() => null}
            />
          ))}
      </SettingGroup>
      {identityMissing && <Note tone="warn">{problem.message}</Note>}
      {draft.data_mode === 'shared' && account?.unreadable_tables?.length ? (
        <Note tone="warn">
          This account cannot read {account.unreadable_tables.join(', ')}, which your queries use.
          An admin has to give it access.
        </Note>
      ) : null}
      {draft.data_mode !== 'none' && (
        <SettingGroup>
          <SelectRow
            label="Refresh at most"
            description="The shortest gap between two data refreshes."
            disabled={saving}
            value={draft.cadence}
            items={cadenceItems}
            save={(cadence) => apply({ ...draft, cadence })}
          />
          {ctx.remote_tables_available && (
            <SwitchRow
              label="Live warehouse tables"
              description="Allow queries on tables queried live. Slower, and may incur warehouse cost."
              disabled={saving}
              checked={draft.remote}
              save={(remote) => apply({ ...draft, remote })}
            />
          )}
        </SettingGroup>
      )}
      <DataStatus
        data={d}
        loading={data.isPending}
        failed={data.isError}
        onRetry={() => void data.refetch()}
        savedMode={savedMode}
        refreshing={refresh.isPending}
        onRefresh={() => refresh.mutate()}
        saveLock={saveLock}
      />
      <VersionLocks locks={settings?.certified_locks ?? []} save={saveLock} />
      {savedMode === 'viewer' && review.data?.applies && (
        <SecurityCheck api={api} id={id} review={review.data} isAdmin={isAdmin} />
      )}
    </SidePanelSection>
  )
}

function DataStatus({
  data,
  loading,
  failed,
  onRetry,
  savedMode,
  refreshing,
  onRefresh,
  saveLock,
}: {
  data: DataResponse | undefined
  loading: boolean
  failed: boolean
  onRetry: () => void
  savedMode: DataMode
  refreshing: boolean
  onRefresh: () => void
  saveLock: SaveVersionLock
}) {
  if (loading) return <StateView state="loading" message="Loading data…" />
  if (failed || !data)
    return (
      <StateView
        state="failed"
        message="Could not load data."
        action={
          <Button variant="secondary" size="small" onClick={onRetry}>
            Try again
          </Button>
        }
      />
    )
  const summary = dataSummary(data, savedMode)
  return (
    <>
      <SettingGroup>
        <SettingRow
          label="Latest data"
          description={summary}
          control={() =>
            savedMode === 'shared' ? (
              <Button
                variant="secondary"
                size="small"
                disabled={refreshing}
                disabledReason={
                  data.can_refresh ? undefined : 'It was refreshed recently. Try again later.'
                }
                onClick={onRefresh}
              >
                {refreshing ? 'Refreshing…' : 'Refresh now'}
              </Button>
            ) : null
          }
        />
      </SettingGroup>
      {data.queries.length === 0 ? (
        <StateView
          state="empty"
          message={
            savedMode === 'none'
              ? 'Turn live data on to see the queries this artifact asks for.'
              : 'The current version asks for no data.'
          }
        />
      ) : (
        data.queries.map((q) => <QueryRow key={q.name} q={q} saveLock={saveLock} />)
      )}
    </>
  )
}

function QueryRow({
  q,
  saveLock,
}: {
  q: components['schemas']['ArtifactDataQuery']
  saveLock: SaveVersionLock
}) {
  const [open, setOpen] = useState(false)
  const expandable = !!q.sql || !!q.certified_query
  return (
    <div className="tw:flex tw:flex-col">
      <ListRow
        title={q.name}
        sub={[
          q.description,
          q.row_count != null ? `${q.row_count} rows${q.truncated ? ' (capped)' : ''}` : null,
          q.locked ? lockLabel(q) : null,
          q.refreshed_at ? `refreshed ${relativeAgo(q.refreshed_at)}` : 'never refreshed',
        ]
          .filter(Boolean)
          .join(' · ')}
        note={
          q.last_error
            ? `${q.last_error}${q.last_attempt_at ? ` · Tried at ${formatTimestamp(q.last_attempt_at, { mode: 'absolute' })}` : ''}`
            : undefined
        }
        noteTone={q.last_error ? 'danger' : undefined}
        expanded={expandable ? open : undefined}
        interactive={expandable}
        onClick={expandable ? () => setOpen((v) => !v) : undefined}
      />
      {open && q.sql && <CodeBlock label={`${q.name} SQL`} code={q.sql} />}
      {open && q.certified_query && <VersionLock query={q} save={saveLock} />}
    </div>
  )
}

const REVIEW_TEXT: Record<string, string> = {
  pending: 'Checking this version — readers’ data appears once the check passes.',
  approved: 'Approved — readers see their own data.',
  flagged:
    'Held — the check found a way this version’s script could send readers’ data off the page.',
  needs_admin: 'Held until an Admin approves this version.',
  error: 'Held — the check could not finish. Re-run it.',
}

function SecurityCheck({
  api,
  id,
  review,
  isAdmin,
}: {
  api: ApiClient
  id: string
  review: Review
  isAdmin: boolean
}) {
  const [reason, setReason] = useState('')
  const queryClient = useQueryClient()
  const reload = () =>
    queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id, 'code-review'] })
  const rerun = useMutation({
    mutationFn: async () => {
      const { error, response } = await api.POST('/api/artifacts/{artifact_id}/code-review/rerun', {
        params: { path: { artifact_id: id } },
        body: {},
      } as never)
      if (error || !response.ok) throw new Error(detailText(error, 'Could not re-run the check'))
    },
    onSuccess: () => {
      toast.success('Check started')
      void reload()
    },
    onError: (e) => toast.error(humanError(e)),
  })
  const decide = useMutation({
    mutationFn: async (decision: 'approve' | 'revoke') => {
      const { error, response } = await api.POST('/api/admin/artifacts/{artifact_id}/code-review', {
        params: { path: { artifact_id: id } },
        body: { decision, reason },
      } as never)
      if (error || !response.ok) throw new Error(detailText(error, 'Could not save the decision'))
      return decision
    },
    onSuccess: (decision) => {
      toast.success(decision === 'approve' ? 'Approved for readers’ data' : 'Approval revoked')
      setReason('')
      void reload()
    },
    onError: (e) => toast.error(humanError(e)),
  })
  const state = review.state ?? ''
  const authorHeld = state === 'approved' && !review.author.approved
  const text = authorHeld
    ? 'Held — the author of this version is not approved for per-reader data.'
    : (REVIEW_TEXT[state] ?? 'Not checked yet — it starts when readers open this version.')
  const findings = review.findings.map((f) =>
    [
      f.severity ? String(f.severity).charAt(0).toUpperCase() + String(f.severity).slice(1) : null,
      [f.where, f.why].filter(Boolean).map(String).join(': '),
    ]
      .filter(Boolean)
      .join(' · '),
  )
  return (
    <SettingGroup title="Security check for per-reader data">
      <Note tone={state === 'approved' && !authorHeld ? 'neutral' : 'warn'}>
        {text}
        {state === 'needs_admin' && !review.automatic
          ? ' This instance has no automatic check, so an Admin approves each version.'
          : ''}
      </Note>
      <SettingRow
        label={`Author of v${review.version ?? '—'}`}
        description={
          review.author.approved
            ? 'Approved for per-reader data.'
            : `Held: not approved. They need to be in the “${review.author.group}” group in Admin → Access.`
        }
        control={() =>
          isAdmin || !state || state === 'error' ? (
            <Button
              variant="secondary"
              size="small"
              disabled={rerun.isPending}
              onClick={() => rerun.mutate()}
            >
              Re-run check
            </Button>
          ) : null
        }
      />
      {review.reviewer_display && review.reviewed_at && (
        <SettingRow
          label="Last check"
          description={`By ${review.reviewer_display} ${relativeAgo(review.reviewed_at)}${review.note ? `: ${review.note}` : ''}`}
          control={() => null}
        />
      )}
      {findings.map((finding, i) => (
        <SettingRow key={i} label="Finding" description={finding} control={() => null} />
      ))}
      {isAdmin && (
        <SettingRow
          layout="stacked"
          label="Admin decision for this version"
          description="A reason is required and stored on the version."
          control={({ controlId, descriptionId }) => (
            <div className="tw:flex tw:flex-col tw:gap-2">
              <Textarea
                id={controlId}
                aria-describedby={descriptionId}
                minRows={2}
                maxLength={1000}
                value={reason}
                onValueChange={setReason}
              />
              <div className="tw:flex tw:gap-2">
                <Button
                  variant="secondary"
                  size="small"
                  disabled={decide.isPending}
                  disabledReason={reason.trim() ? undefined : 'Write a reason first.'}
                  onClick={() => decide.mutate('approve')}
                >
                  Approve anyway
                </Button>
                <Button
                  variant="danger"
                  size="small"
                  disabled={decide.isPending}
                  disabledReason={reason.trim() ? undefined : 'Write a reason first.'}
                  onClick={() => decide.mutate('revoke')}
                >
                  Revoke approval
                </Button>
              </div>
            </div>
          )}
        />
      )}
    </SettingGroup>
  )
}
