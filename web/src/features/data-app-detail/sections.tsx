import {
  Badge,
  Button,
  ClipboardButton,
  Label,
  Select,
  TextInput,
  type SelectItem,
} from '@keboola/design'
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { ConfirmAction, FactList, Note, type DetailSection, type Fact } from '../../patterns'
import { useAppToast } from '../../components/Toaster'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import { handoffPrompt } from './handoff'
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
  const facts: Fact[] = [
    { label: 'Slug', value: <code>{app.slug}</code> },
    {
      label: 'State',
      value:
        app.kind === 'linked' ? (
          <Badge variant="pill" color="gray-inverse">
            linked
          </Badge>
        ) : (
          <Badge variant="pill" color={app.state === 'running' ? 'green-inverse' : 'gray-inverse'}>
            {app.state}
          </Badge>
        ),
    },
  ]
  if (app.state_detail) facts.push({ label: 'Error', value: app.state_detail, tone: 'warn' })
  facts.push({
    label: app.kind === 'linked' ? 'Source' : 'Owner',
    value: app.kind === 'linked' ? 'Keboola' : app.owner_email,
  })
  facts.push({ label: 'Description', value: app.effective_description || '—' })
  if (app.kind !== 'linked') {
    facts.push({
      label: 'Deployed SHA',
      value: <code>{(app.deployed_sha || '—').slice(0, 12)}</code>,
    })
  }
  facts.push({
    label: 'URL',
    value: app.reachable ? (
      <a href={app.url} target="_blank" rel="noopener noreferrer">
        {app.url} ↗
      </a>
    ) : (
      <code>{app.url}</code>
    ),
  })
  facts.push({
    label: 'Sharing',
    value: (
      <Badge variant="pill" color={app.visibility === 'private' ? 'gray-inverse' : 'blue-inverse'}>
        {VISIBILITY_LABEL[app.visibility]}
      </Badge>
    ),
  })
  if (app.data_package_ids.length > 0) {
    facts.push({
      label: 'Data packages',
      value: app.data_package_ids.map((id, i) => (
        <span key={id}>
          <code>{id}</code>
          {i < app.data_package_ids.length - 1 ? ' ' : ''}
        </span>
      )),
    })
  }
  return { id: 'facts', title: 'Details', body: <FactList facts={facts} layout="grid" /> }
}

function HandoffSection({ app }: { app: DataAppDetail }) {
  const prompt = handoffPrompt(app.slug, app.data_package_ids)
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
      <ClipboardButton text={prompt} tooltip="Copied — paste into Claude Code" variant="secondary">
        Open in your local AI
      </ClipboardButton>
      <span className="tw:text-sm tw:text-muted-foreground">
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
    <div className="tw:flex tw:flex-col tw:gap-3">
      <Note tone="neutral">
        {app.data_identity === 'viewer' ? IDENTITY_NOTE_VIEWER : identityNoteOwner(app.owner_email)}
      </Note>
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
  const [confirmation, setConfirmation] = useState<{
    hint: string
    identity: 'owner' | 'viewer'
  } | null>(null)
  const [result, setResult] = useState<{ message: string; error: boolean } | null>(null)

  const patch = useMutation({
    mutationFn: (vars: { identity: 'owner' | 'viewer'; confirmBroadShare: boolean }) =>
      client.patch(app.slug, {
        data_identity: vars.identity,
        confirm_broad_share: vars.confirmBroadShare,
      }),
    onSuccess: (patched: DataAppPatchResult) => {
      setConfirmation(null)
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
    onError: (error: unknown, vars) => {
      const needed = asBroadShareConfirmation(error)
      if (needed) {
        setConfirmation({ hint: needed.hint, identity: vars.identity })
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
        className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          setResult(null)
          setConfirmation(null)
          patch.mutate({ identity: value, confirmBroadShare: false })
        }}
      >
        <div className="tw:flex tw:min-w-64 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-identity">Data identity</Label>
          <Select
            id="dda-identity"
            items={IDENTITY_OPTIONS}
            value={value}
            onValueChange={(next) => setValue(next as 'owner' | 'viewer')}
          />
        </div>
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          Save
        </Button>
      </form>
      {result && <Note tone={result.error ? 'warn' : 'neutral'}>{result.message}</Note>}
      <ConfirmAction
        open={confirmation !== null}
        title="This change needs confirmation"
        body={confirmation?.hint}
        confirmLabel="Proceed anyway"
        busy={patch.isPending}
        tone="danger"
        onCancel={() => setConfirmation(null)}
        onConfirm={() =>
          confirmation && patch.mutate({ identity: confirmation.identity, confirmBroadShare: true })
        }
      />
    </>
  )
}

function ActionsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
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
      <div className="tw:flex tw:flex-wrap tw:gap-2">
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
  return (
    <pre className="tw:m-0 tw:max-h-96 tw:overflow-auto tw:whitespace-pre-wrap tw:break-all tw:rounded-md tw:bg-muted tw:p-3 tw:font-mono tw:text-xs">
      {text}
    </pre>
  )
}

function DescriptionOverrideSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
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
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        The ingest sync refreshes this app&apos;s description; a value here pins your own and
        won&apos;t be clobbered.
      </p>
      <form
        className="tw:flex tw:flex-wrap tw:items-center tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          patch.mutate()
        }}
      >
        <TextInput
          aria-label="Description override"
          value={value}
          placeholder="Custom description…"
          onValueChange={setValue}
          className="tw:min-w-64 tw:flex-1"
        />
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          Save
        </Button>
      </form>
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
