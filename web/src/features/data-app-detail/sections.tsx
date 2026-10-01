import { Button, ClipboardButton, Select, type SelectItem } from '@keboola/design'
import { useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { ConfirmAction, type DetailSection } from '../../patterns'
import { ToastStack, useToasts } from '../../components/Toaster'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import { handoffPrompt } from './handoff'
import './data-app-detail.css'
import type { DataAppDetail, DataAppPatchResult } from './types'

export const DETAIL_QUERY_KEY = (slug: string) => ['data-app', slug]
export const LOGS_QUERY_KEY = (slug: string) => ['data-app-logs', slug]

const VISIBILITY_LABEL: Record<DataAppDetail['visibility'], string> = {
  private: 'Private',
  shared: 'Specific groups',
  workspace: 'Everyone',
}

const IDENTITY_OPTIONS: SelectItem[] = [
  { value: 'owner', label: "Owner — runs under the app owner's grants" },
  { value: 'viewer', label: "Viewer — runs under each viewer's own grants" },
]

function identityNoteOwner(ownerEmail: string): string {
  return (
    "Viewers see data under the app owner's grants (" +
    ownerEmail +
    '). Sharing this app publishes what it fetches.'
  )
}
const IDENTITY_NOTE_VIEWER = 'Each viewer sees only what their own grants allow (admins included).'

function errMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

interface SectionsContext {
  api: ApiClient
  canManage: boolean
}

export function factsSection(app: DataAppDetail): DetailSection {
  const rows: { label: string; value: ReactNode }[] = [
    { label: 'Slug', value: <code>{app.slug}</code> },
    {
      label: 'State',
      value: (
        <span
          className={
            'dda-badge' +
            (app.kind !== 'linked' && app.state === 'running' ? ' dda-badge--running' : '')
          }
        >
          {app.kind === 'linked' ? 'linked' : app.state}
        </span>
      ),
    },
  ]
  if (app.state_detail) rows.push({ label: 'Error', value: app.state_detail })
  rows.push({
    label: app.kind === 'linked' ? 'Source' : 'Owner',
    value: app.kind === 'linked' ? 'Keboola' : app.owner_email,
  })
  rows.push({ label: 'Description', value: app.effective_description || '—' })
  if (app.kind !== 'linked') {
    rows.push({
      label: 'Deployed SHA',
      value: <code>{(app.deployed_sha || '—').slice(0, 12)}</code>,
    })
  }
  rows.push({
    label: 'URL',
    value: app.reachable ? (
      <a href={app.url} target="_blank" rel="noopener noreferrer">
        {app.url} ↗
      </a>
    ) : (
      <code>{app.url}</code>
    ),
  })
  rows.push({
    label: 'Sharing',
    value: (
      <span className={'dda-vis dda-vis--' + app.visibility}>
        {VISIBILITY_LABEL[app.visibility]}
      </span>
    ),
  })
  if (app.data_package_ids.length > 0) {
    rows.push({
      label: 'Data packages',
      value: app.data_package_ids.map((id, i) => (
        <span key={id}>
          <code>{id}</code>
          {i < app.data_package_ids.length - 1 ? ' ' : ''}
        </span>
      )),
    })
  }
  return {
    id: 'facts',
    title: 'Details',
    body: (
      <div className="dda-facts">
        {rows.map((row) => (
          <div className="dda-fact" key={row.label}>
            <span className="label">{row.label}</span>
            <span className="value">{row.value}</span>
          </div>
        ))}
      </div>
    ),
  }
}

function HandoffSection({ app }: { app: DataAppDetail }) {
  const prompt = handoffPrompt(app.slug, app.data_package_ids)
  return (
    <div className="dda-handoff">
      <ClipboardButton text={prompt} tooltip="Copied — paste into Claude Code" variant="secondary">
        Open in your local AI
      </ClipboardButton>
      <span className="dda-handoff-note">
        Copies a prompt to your clipboard — paste it into your own Claude Code session.
      </span>
    </div>
  )
}

function IdentitySection({
  api,
  app,
  canEdit,
}: {
  api: ApiClient
  app: DataAppDetail
  canEdit: boolean
}) {
  return (
    <div>
      <p className="dda-identity-note">
        {app.data_identity === 'viewer' ? IDENTITY_NOTE_VIEWER : identityNoteOwner(app.owner_email)}
      </p>
      {canEdit && <IdentityForm api={api} app={app} />}
    </div>
  )
}

function IdentityForm({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [value, setValue] = useState<'owner' | 'viewer'>(app.data_identity)
  const [serverValue, setServerValue] = useState(app.data_identity)
  if (serverValue !== app.data_identity) {
    setServerValue(app.data_identity)
    setValue(app.data_identity)
  }
  const [confirmHint, setConfirmHint] = useState<string | null>(null)
  const [result, setResult] = useState<{ message: string; error: boolean } | null>(null)

  const patch = useMutation({
    mutationFn: (confirmBroadShare: boolean) =>
      client.patch(app.slug, { data_identity: value, confirm_broad_share: confirmBroadShare }),
    onSuccess: (patched: DataAppPatchResult) => {
      setConfirmHint(null)
      const redeploy = (patched.redeploy ?? {}) as {
        triggered?: boolean
        ok?: boolean
        detail?: string
      }
      if (!redeploy.triggered) {
        setResult({ message: 'Saved. No redeploy was needed.', error: false })
      } else if (redeploy.ok) {
        setResult({ message: 'Saved — redeploy triggered.', error: false })
      } else {
        setResult({
          message:
            'Saved, but the redeploy failed' + (redeploy.detail ? ': ' + redeploy.detail : '.'),
          error: true,
        })
      }
      void queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
    },
    onError: (error: unknown) => {
      const confirmation = asBroadShareConfirmation(error)
      if (confirmation) {
        setConfirmHint(confirmation.hint)
        return
      }
      if (error instanceof ApiError && error.status === 501) {
        setResult({ message: 'Requires the Postgres app-state backend.', error: true })
        return
      }
      setResult({ message: 'Failed: ' + errMessage(error), error: true })
    },
  })

  return (
    <>
      <form
        className="dda-identity-form"
        onSubmit={(e) => {
          e.preventDefault()
          setResult(null)
          patch.mutate(false)
        }}
      >
        <label htmlFor="dda-identity">Data identity</label>
        <Select
          id="dda-identity"
          items={IDENTITY_OPTIONS}
          value={value}
          onValueChange={(next) => setValue(next as 'owner' | 'viewer')}
        />
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          Save
        </Button>
      </form>
      {result && (
        <p className={'dda-identity-result' + (result.error ? ' is-error' : '')}>
          {result.message}
        </p>
      )}
      <ConfirmAction
        open={confirmHint !== null}
        title="This change needs confirmation"
        body={confirmHint ?? undefined}
        confirmLabel="Proceed anyway"
        busy={patch.isPending}
        tone="danger"
        onCancel={() => setConfirmHint(null)}
        onConfirm={() => patch.mutate(true)}
      />
    </>
  )
}

function ActionsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const invalidate = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) }),
      queryClient.invalidateQueries({ queryKey: LOGS_QUERY_KEY(app.slug) }),
    ])

  const deploy = useMutation({
    mutationFn: () => client.deploy(app.slug, app.is_draft === true),
    onSuccess: () => {
      toast('Deployed', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })
  const stop = useMutation({
    mutationFn: () => client.stop(app.slug),
    onSuccess: () => {
      toast('Stopped', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  return (
    <div>
      <div className="dda-actions">
        <Button
          type="button"
          variant="primary"
          disabled={deploy.isPending}
          onClick={() => deploy.mutate()}
        >
          {deploy.isPending ? 'Working…' : 'Deploy'}
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabled={stop.isPending}
          onClick={() => stop.mutate()}
        >
          {stop.isPending ? 'Working…' : 'Stop'}
        </Button>
      </div>
      <ToastStack toasts={toasts} />
    </div>
  )
}

function LogsSection({ api, slug }: { api: ApiClient; slug: string }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const logs = useQuery({
    queryKey: LOGS_QUERY_KEY(slug),
    queryFn: () => client.logs(slug, 200),
  })
  let text: string
  if (logs.isPending) text = 'Loading…'
  else if (logs.isError) text = 'Failed to load logs: ' + errMessage(logs.error)
  else text = logs.data.logs || '(no logs yet)'
  return <pre className="dda-logs">{text}</pre>
}

function DescriptionOverrideSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [value, setValue] = useState(app.description_override ?? '')

  const patch = useMutation({
    mutationFn: () => client.patch(app.slug, { description: value, confirm_broad_share: false }),
    onSuccess: () => {
      toast('Saved', 'success')
      return queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  return (
    <div>
      <p className="dda-grant-note">
        The ingest sync refreshes this app&apos;s description; a value here pins your own and
        won&apos;t be clobbered.
      </p>
      <form
        className="dda-desc-form"
        onSubmit={(e) => {
          e.preventDefault()
          patch.mutate()
        }}
      >
        <input
          type="text"
          value={value}
          placeholder="Custom description…"
          onChange={(e) => setValue(e.target.value)}
        />
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          Save
        </Button>
      </form>
      <ToastStack toasts={toasts} />
    </div>
  )
}

export function mainSections(app: DataAppDetail, ctx: SectionsContext): DetailSection[] {
  const sections: DetailSection[] = [
    { id: 'handoff', title: 'Open in your local AI', body: <HandoffSection app={app} /> },
  ]
  if (app.kind === 'hosted') {
    sections.push({
      id: 'identity',
      title: 'Data identity',
      body: <IdentitySection api={ctx.api} app={app} canEdit={ctx.canManage && !app.is_draft} />,
    })
  }
  if (ctx.canManage && app.kind === 'hosted') {
    sections.push({
      id: 'actions',
      title: 'Actions',
      body: <ActionsSection api={ctx.api} app={app} />,
    })
    sections.push({
      id: 'logs',
      title: 'Logs',
      body: <LogsSection api={ctx.api} slug={app.slug} />,
    })
  }
  if (ctx.canManage && app.kind === 'linked') {
    sections.push({
      id: 'description-override',
      title: 'Description override',
      body: <DescriptionOverrideSection api={ctx.api} app={app} />,
    })
  }
  return sections
}

export function asideSections(app: DataAppDetail): DetailSection[] {
  return [factsSection(app)]
}
