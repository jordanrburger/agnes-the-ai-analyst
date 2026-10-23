import { Button, Checkbox, FormGroup, Label, RadioGroup, Select, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import {
  AppLink,
  CodeBlock,
  ListRow,
  Note,
  SidePanelSection,
  StateView,
  relativeAgo,
} from '../../../patterns'
import { toast } from '../../../patterns/toast'
import type { DataMode, Draft, SettingsContext } from './model'

type DataResponse = components['schemas']['ArtifactDataResponse']
type Review = components['schemas']['ArtifactCodeReview']

const HINT = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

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
  draft,
  set,
  ctx,
  isAdmin,
  savedMode,
}: {
  api: ApiClient
  id: string
  draft: Draft
  set: (patch: Partial<Draft>) => void
  ctx: SettingsContext
  isAdmin: boolean
  savedMode: DataMode
}) {
  const ids = { identity: useId(), cadence: useId() }
  const queryClient = useQueryClient()
  const path = { artifact_id: id }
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
      window.setTimeout(
        () => void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id, 'data'] }),
        2000,
      )
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : 'Could not start the refresh'),
  })
  const account = ctx.backing_accounts.find((a) => a.id === draft.identity)
  const authors = ctx.viewer_authors
  const viewerLocked = !!authors && !authors.approved && !isAdmin && savedMode !== 'viewer'
  const cadenceItems = ctx.cadence_choices.some((c) => c.value === draft.cadence)
    ? ctx.cadence_choices
    : [
        { value: draft.cadence, label: `Every ${draft.cadence} seconds (current)` },
        ...ctx.cadence_choices,
      ]
  const d = data.data
  return (
    <SidePanelSection
      title="Data"
      description="An artifact can show live numbers from the catalog. Choose whose access the numbers are fetched with."
    >
      <RadioGroup<DataMode>
        variant="radio-block"
        aria-label="Live data"
        value={draft.data_mode}
        onValueChange={(data_mode) => set({ data_mode })}
      >
        <RadioGroup.Item value="none" description="The artifact shows only what is written in it.">
          No live data
        </RadioGroup.Item>
        <RadioGroup.Item
          value="shared"
          description="Runs under a technical account an admin set up. Everyone who can open the artifact sees the same numbers."
        >
          Same data for everyone
        </RadioGroup.Item>
        <RadioGroup.Item
          value="viewer"
          disabled={viewerLocked}
          description="Runs as the person reading, with their own access. Two readers may see different numbers. Only authors an Admin approved may choose this, and each version's code is security-checked before readers' data appears."
        >
          Each reader sees their own
        </RadioGroup.Item>
      </RadioGroup>
      {authors && (
        <p className={HINT}>
          {isAdmin
            ? `You're an Admin, so you can always choose “Each reader sees their own”. Other authors need to be in the “${authors.group}” group.`
            : authors.approved
              ? `You can choose “Each reader sees their own” — you're in the “${authors.group}” group.`
              : `Only members of the “${authors.group}” group and Admins can choose “Each reader sees their own”. Ask an admin to add you.`}{' '}
          {isAdmin && authors.group_id && (
            <AppLink href={`/admin/access?group=${encodeURIComponent(authors.group_id)}`}>
              Manage group
            </AppLink>
          )}
        </p>
      )}
      {draft.data_mode === 'shared' &&
        (ctx.backing_accounts.length > 0 ? (
          <FormGroup>
            <Label htmlFor={ids.identity}>Technical account</Label>
            <Select
              id={ids.identity}
              placeholder="Choose an account…"
              items={ctx.backing_accounts.map((a) => ({
                value: a.id,
                label: a.unreadable_tables?.length
                  ? `${a.label} (cannot read ${a.unreadable_tables.join(', ')})`
                  : a.label,
              }))}
              value={draft.identity}
              onValueChange={(identity) => set({ identity })}
            />
            <FormGroup.Help>
              {account
                ? account.audience_names.length
                  ? `May serve readers in: ${account.audience_names.join(', ')}.`
                  : 'This account may not serve any group yet.'
                : 'Pick the account the numbers are fetched with.'}{' '}
              The numbers are fetched with this account's access, not yours or the reader's.
            </FormGroup.Help>
            {account?.unreadable_tables?.length ? (
              <Note tone="warn">
                This account cannot read {account.unreadable_tables.join(', ')}, which your queries
                use. An admin has to give it access.
              </Note>
            ) : null}
            {isAdmin && account && (
              <AppLink
                href={`/admin/users/${encodeURIComponent(account.id)}`}
                target="_blank"
                rel="noopener noreferrer"
              >
                Open account ↗
              </AppLink>
            )}
          </FormGroup>
        ) : (
          <Note tone="neutral">
            No technical account is available for artifacts yet. Ask an admin to allow a technical
            account for artifacts — they choose which groups it may serve.
          </Note>
        ))}
      {draft.data_mode === 'shared' && isAdmin && ctx.other_service_accounts > 0 && (
        <p className={HINT}>
          {ctx.other_service_accounts} other service account
          {ctx.other_service_accounts === 1 ? ' is' : 's are'} not enabled — enable one in Admin →
          Users → Service accounts.
        </p>
      )}
      {draft.data_mode !== 'none' && (
        <FormGroup>
          <Label htmlFor={ids.cadence}>Refresh at most</Label>
          <Select
            id={ids.cadence}
            items={cadenceItems}
            value={draft.cadence}
            onValueChange={(cadence) => set({ cadence })}
          />
          <FormGroup.Help>The shortest gap between two data refreshes.</FormGroup.Help>
        </FormGroup>
      )}
      {ctx.remote_tables_available && draft.data_mode !== 'none' && (
        <Checkbox checked={draft.remote} onCheckedChange={(v) => set({ remote: v === true })}>
          Allow queries on warehouse tables that are queried live (slower, may incur warehouse cost)
        </Checkbox>
      )}
      <DataStatus
        data={d}
        loading={data.isPending}
        failed={data.isError}
        savedMode={savedMode}
        refreshing={refresh.isPending}
        onRefresh={() => refresh.mutate()}
      />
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
  savedMode,
  refreshing,
  onRefresh,
}: {
  data: DataResponse | undefined
  loading: boolean
  failed: boolean
  savedMode: DataMode
  refreshing: boolean
  onRefresh: () => void
}) {
  if (loading) return <StateView state="loading" message="Loading data…" />
  if (failed || !data) return <StateView state="failed" message="Could not load data." />
  const latest = data.queries
    .map((q) => q.refreshed_at)
    .filter((t): t is string => !!t)
    .sort()
    .pop()
  const summary =
    savedMode === 'none'
      ? 'Live data is off for this artifact.'
      : savedMode === 'viewer'
        ? "Each reader's numbers are fetched when they open the artifact."
        : `${latest ? `Data as of ${relativeAgo(latest)}` : 'Not refreshed yet — press Refresh now to fetch the first numbers.'}${data.queries.some((q) => q.last_error) ? ' · the last refresh of a query failed' : ''}`
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <p className={`${HINT} tw:flex-1`}>{summary}</p>
        {savedMode === 'shared' && (
          <Button
            variant="secondary"
            size="small"
            disabled={refreshing || !data.can_refresh}
            onClick={onRefresh}
          >
            {refreshing ? 'Refreshing…' : 'Refresh now'}
          </Button>
        )}
      </div>
      {data.queries.length === 0 ? (
        <p className={HINT}>
          {savedMode === 'none'
            ? 'Turn live data on to see the queries this artifact asks for.'
            : 'The current version asks for no data.'}
        </p>
      ) : (
        data.queries.map((q) => <QueryRow key={q.name} q={q} />)
      )}
    </div>
  )
}

function QueryRow({ q }: { q: components['schemas']['ArtifactDataQuery'] }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="tw:flex tw:flex-col">
      <ListRow
        title={q.name}
        sub={[
          q.description,
          q.row_count != null ? `${q.row_count} rows${q.truncated ? ' (capped)' : ''}` : null,
          q.refreshed_at ? `refreshed ${relativeAgo(q.refreshed_at)}` : 'never refreshed',
        ]
          .filter(Boolean)
          .join(' · ')}
        note={q.last_error ?? undefined}
        noteTone={q.last_error ? 'danger' : undefined}
        expanded={q.sql ? open : undefined}
        interactive={!!q.sql}
        onClick={q.sql ? () => setOpen((v) => !v) : undefined}
      />
      {open && q.sql && <CodeBlock label={`${q.name} SQL`} code={q.sql} />}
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
  const reasonId = useId()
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
    onError: (e) => toast.error(e instanceof Error ? e.message : 'Could not re-run the check'),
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
    onError: (e) => toast.error(e instanceof Error ? e.message : 'Could not save the decision'),
  })
  const state = review.state ?? ''
  const authorHeld = state === 'approved' && !review.author.approved
  const text = authorHeld
    ? 'Held — the author of this version is not approved for per-reader data.'
    : (REVIEW_TEXT[state] ?? 'Not checked yet — it starts when readers open this version.')
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <span className="tw:text-sm tw:font-medium">Security check for per-reader data</span>
      <Note tone={state === 'approved' && !authorHeld ? 'neutral' : 'warn'}>
        {text}
        {state === 'needs_admin' && !review.automatic
          ? ' This instance has no automatic check, so an Admin approves each version.'
          : ''}
      </Note>
      <p className={HINT}>
        {review.author.approved
          ? `Author of v${review.version ?? '—'}: approved for per-reader data.`
          : `Held: the author of v${review.version ?? '—'} is not approved — they need to be in the “${review.author.group}” group in Admin → Access.`}
      </p>
      {review.reviewer_display && review.reviewed_at && (
        <p className={HINT}>
          Checked by {review.reviewer_display} {relativeAgo(review.reviewed_at)}
          {review.note ? ` — ${review.note}` : ''}
        </p>
      )}
      {review.findings.map((f, i) => (
        <p key={i} className={HINT}>
          {[
            f.severity
              ? String(f.severity).charAt(0).toUpperCase() + String(f.severity).slice(1)
              : null,
            [f.where, f.why].filter(Boolean).map(String).join(': '),
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
      ))}
      {(isAdmin || !state || state === 'error') && (
        <div>
          <Button
            variant="secondary"
            size="small"
            disabled={rerun.isPending}
            onClick={() => rerun.mutate()}
          >
            Re-run check
          </Button>
        </div>
      )}
      {isAdmin && (
        <FormGroup>
          <Label htmlFor={reasonId}>
            Admin decision for this version — reason (required, stored on the version)
          </Label>
          <Textarea
            id={reasonId}
            minRows={2}
            maxLength={1000}
            value={reason}
            onValueChange={setReason}
          />
          <div className="tw:flex tw:gap-2">
            <Button
              variant="secondary"
              size="small"
              disabled={!reason.trim() || decide.isPending}
              onClick={() => decide.mutate('approve')}
            >
              Approve anyway
            </Button>
            <Button
              variant="danger"
              size="small"
              disabled={!reason.trim() || decide.isPending}
              onClick={() => decide.mutate('revoke')}
            >
              Revoke approval
            </Button>
          </div>
        </FormGroup>
      )}
    </div>
  )
}
