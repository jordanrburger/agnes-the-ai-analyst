import { isDocumentSource } from './documentSources'
import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, DialogShell, StateView, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import { GroupPicker } from '../data-package-builder/GroupPicker'
import type { AdminDataSourcesClient } from './api'
import { ENFORCEMENT_MODES, refusalText, type EnforcementMode } from './bigquery'
import { testSharePoint } from './sharepoint'
import { connectionRefusal, type Confirmations, type SfRefusal } from './snowflake'
import { driveEditHref } from './googleDrive'
import { confluenceEditHref } from './confluenceService'
import { kindLabel } from './model'
import type { DataSource, SourceConnection } from './types'
import { humanError } from '../../api/errorMessages'

export type SecretKind = 'storage' | 'master'

type Dialog =
  | { kind: 'rename' }
  | { kind: 'token'; secret: SecretKind }
  | { kind: 'remove-master' }
  | { kind: 'unbind' }
  | { kind: 'chat-off' }
  | { kind: 'grant' }
  | { kind: 'delete' }
  | {
      kind: 'refusal'
      refusal: SfRefusal
      back: Dialog | null
      retry: (more: Partial<Confirmations>) => void
    }

type Confirmable = (confirm: Partial<Confirmations>) => Promise<void>

export interface SourceActions {
  connection: SourceConnection | undefined
  connectionState: { isError: boolean; error: Error | null; retry: () => void }
  mismatch: string | null
  busy: boolean
  menu: OverflowMenuItem[]
  dialogs: ReactNode
  rename: () => void
  setToken: (secret: SecretKind) => void
  removeMaster: () => void
  unbind: () => void
  makeDefault: () => void
  setEnforcement: (mode: EnforcementMode) => void
  chatToolsOn: (resync: boolean) => void
  chatToolsOff: () => void
  grantChatTools: () => void
  importKeboola: () => void
}

function message(error: unknown, fallback: string): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const detail = error.detail as { message?: unknown; error?: unknown; tables?: unknown }
    const text =
      typeof detail.message === 'string'
        ? detail.message
        : typeof detail.error === 'string'
          ? detail.error
          : null
    if (text) {
      const tables = Array.isArray(detail.tables) ? detail.tables.map(String) : []
      return tables.length > 0 ? `${text} (${tables.join(', ')})` : text
    }
  }
  return error instanceof Error && error.message ? error.message : fallback
}

export function configOf(connection: SourceConnection | undefined): Record<string, unknown> {
  const config = connection?.config
  return config && typeof config === 'object' ? (config as Record<string, unknown>) : {}
}

export const VAULT_MISSING = 'Server vault key missing — set AGNES_VAULT_KEY first.'

const DEFAULT_ONLY_WIZARDS = new Set(['bigquery', 'snowflake', 'databricks'])

export function addTablesHref(source: DataSource): string | null {
  const base = `/admin/data-sources?source=${encodeURIComponent(source.id)}&add=`
  if (
    source.source_type === 'sharepoint' ||
    source.source_type === 'google_drive' ||
    source.source_type === 'confluence_service' ||
    isDocumentSource(source.source_type)
  )
    return null
  if (source.source_type === 'keboola' && !source.derived)
    return base + encodeURIComponent(`project:${source.id}`)
  if (!source.derived && !source.is_default && DEFAULT_ONLY_WIZARDS.has(source.source_type))
    return null
  return base + encodeURIComponent(source.source_type === 'local' ? 'csv' : source.source_type)
}

function chatToolsOnText(registered: number, adminOnly: number): string {
  const base = `Chat tools on — ${registered} tools registered. Grant them under Admin → MCP sources to make them reachable.`
  if (adminOnly > 0 && adminOnly === registered)
    return `${base} All are recorded as mutating, so they stay locked for a group until an admin allows each one on its grant.`
  return base
}

export function useSourceActions(
  source: DataSource | undefined,
  client: AdminDataSourcesClient,
): SourceActions {
  const queryClient = useQueryClient()
  const stored = source !== undefined && !source.derived
  const connectionQuery = useQuery({
    queryKey: ['admin-source-connection', source?.id],
    queryFn: () => client.connection(source?.id ?? ''),
    enabled: stored,
  })
  const connection = stored ? connectionQuery.data : undefined
  const isKeboola = source?.source_type === 'keboola'
  const coverage = useQuery({
    queryKey: ['admin-data-sources', 'coverage-warnings'],
    queryFn: client.coverageWarnings,
    enabled: stored && isKeboola,
    retry: false,
  })
  const [dialog, setDialog] = useState<Dialog | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [secret, setSecret] = useState('')
  const [chosenGroups, setChosenGroups] = useState<Record<string, 'available' | 'required'>>({})
  const groups = useQuery({
    queryKey: ['admin-data-sources', 'groups'],
    queryFn: client.groups,
    enabled: dialog?.kind === 'grant',
  })

  const sourceId = source?.id
  useEffect(() => {
    setDialog(null)
    setError(null)
    setSecret('')
    setChosenGroups({})
  }, [sourceId])

  const mismatch =
    coverage.data?.sources
      .find((s) => s.connection_id === source?.id)
      ?.warnings.find(
        (w) => w.code === 'token_project_mismatch' || w.code === 'master_token_project_mismatch',
      )?.message ?? null

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] }),
      queryClient.invalidateQueries({ queryKey: ['admin-source-connection', source?.id] }),
    ])
  }

  const close = () => {
    setDialog(null)
    setError(null)
    setSecret('')
  }

  const run = async (work: () => Promise<void>, onError: (e: unknown) => void) => {
    setBusy(true)
    try {
      await work()
    } catch (e) {
      onError(e)
    } finally {
      setBusy(false)
    }
  }

  const confirmable = (
    label: string,
    work: Confirmable,
    done: () => void,
    failed: (e: unknown) => void,
    back: Dialog | null,
    confirm: Partial<Confirmations> = {},
  ): Promise<void> =>
    run(async () => {
      try {
        await work(confirm)
      } catch (e) {
        const refusal = connectionRefusal(e, label)
        if (!refusal) throw e
        setError(null)
        setDialog({
          kind: 'refusal',
          refusal,
          back,
          retry: (more) =>
            void confirmable(label, work, done, failed, back, { ...confirm, ...more }),
        })
        return
      }
      done()
    }, failed)

  const id = source?.id ?? ''
  const label = source ? kindLabel(source.source_type) : ''

  const test = () =>
    void run(
      async () => {
        if (source?.source_type === 'sharepoint') {
          const manual = configOf(connection).manual_sites
          const result = await testSharePoint(client, id, Array.isArray(manual) ? manual : [])
          if (result.tone === 'ok') toast.success(result.text)
          else if (result.tone === 'warn') toast.warning(result.text)
          else toast.error(`Connection failed: ${result.text}`)
          return
        }
        const result = await client.testConnection(id)
        if (
          result.ok &&
          (source?.source_type === 'google_drive' || source?.source_type === 'confluence_service')
        ) {
          toast.success(result.detail || 'Connected')
        } else if (result.ok) {
          const head = result.project_name ? `Connected — ${result.project_name}` : 'Connected'
          toast.success(head, result.wait && result.detail ? { description: result.detail } : {})
        } else {
          toast.error(`Connection failed: ${result.error || result.detail || 'no reason given'}`)
        }
      },
      (e) => toast.error(`Connection test failed: ${message(e, 'request failed')}`),
    )

  const makeDefault = () =>
    void confirmable(
      label,
      async (confirm) => {
        await client.updateConnection(id, { is_default: true }, confirm)
      },
      () => {
        toast.success('Default project updated.')
        void refresh()
      },
      (e) =>
        toast.error(
          refusalText(e, `Could not make it the default: ${message(e, 'unknown error')}`),
        ),
      null,
    )

  const setEnforcement = (mode: EnforcementMode) =>
    void confirmable(
      'BigQuery',
      async (confirm) => {
        await client.updateConnection(id, { enforcement_mode: mode }, confirm)
      },
      () => {
        const word = ENFORCEMENT_MODES.find((m) => m.value === mode)?.label ?? mode
        toast.success(`BigQuery now reads as: ${word}.`)
        void refresh()
      },
      (e) => toast.error(refusalText(e, 'Could not change the enforcement mode.')),
      null,
    )

  const remove = () =>
    void confirmable(
      label,
      (confirm) => client.deleteConnection(id, confirm),
      () => {
        toast.success(`“${source?.name ?? id}” deleted.`)
        close()
        void refresh()
      },
      (e) => setError(`Delete failed: ${refusalText(e, message(e, 'unknown error'))}`),
      { kind: 'delete' },
    )

  const saveName = () => {
    const trimmed = name.trim()
    if (!trimmed) {
      setError('Name cannot be empty.')
      return
    }
    void run(
      async () => {
        await client.updateConnection(id, { name: trimmed })
        toast.success('Source renamed.')
        close()
        await refresh()
      },
      (e) => setError(`Could not rename the source: ${message(e, 'unknown error')}`),
    )
  }

  const saveSecret = (kind: SecretKind) => {
    const value = secret
    if (!value.trim()) {
      setError('Paste a token first.')
      return
    }
    void run(
      async () => {
        await client.storeSecret(id, value, kind)
        toast.success(kind === 'master' ? 'Semantic-layer token saved.' : 'Token rotated.')
        close()
        await refresh()
        if (kind === 'master') void coverage.refetch()
      },
      (e) =>
        setError(
          e instanceof ApiError && e.status === 409
            ? VAULT_MISSING
            : `Could not save the token: ${message(e, 'unknown error')}`,
        ),
    )
  }

  const removeMasterNow = () =>
    void run(
      async () => {
        await client.removeSecret(id, 'master')
        toast.success('Semantic-layer token removed.')
        close()
        await refresh()
      },
      (e) => setError(`Could not remove the token: ${message(e, 'unknown error')}`),
    )

  const unbindNow = () =>
    void run(
      async () => {
        await client.updateConnection(id, {
          config: { ...configOf(connection), project_id: null, project_name: null },
        })
        toast.success('Project binding cleared.')
        close()
        await refresh()
      },
      (e) => setError(`Could not clear the binding: ${message(e, 'unknown error')}`),
    )

  const chatToolsOn = (resync: boolean) =>
    void run(
      async () => {
        const result = await client.enableChatTools(id)
        toast.success(
          resync ? 'Token re-synced.' : chatToolsOnText(result.registered, result.adminOnly),
        )
        await refresh()
      },
      (e) => toast.error(`Could not turn on chat tools: ${message(e, 'unknown error')}`),
    )

  const chatToolsOffNow = () =>
    void run(
      async () => {
        await client.disableChatTools(id)
        toast.success('Chat tools turned off.')
        close()
        await refresh()
      },
      (e) => setError(`Could not turn off chat tools: ${message(e, 'unknown error')}`),
    )

  const grantNow = () => {
    const sourceId = connection?.chat_tools_source_id
    const picked = Object.keys(chosenGroups)
    if (!sourceId) return
    if (picked.length === 0) {
      setError('Pick a group first.')
      return
    }
    void run(
      async () => {
        const lines: string[] = []
        for (const groupId of picked) {
          const group = groups.data?.find((g) => g.id === groupId)
          const groupName = group ? group.display_name || group.name : groupId
          const r = await client.grantChatTools(sourceId, groupId)
          const parts = [`${groupName}: granted ${r.granted} of ${r.total} tools`]
          if (r.already_granted) parts.push(`${r.already_granted} already granted`)
          if (r.admin_only)
            parts.push(`${r.admin_only} mutating stay locked until allowed per tool`)
          if (r.skipped_disabled) parts.push(`${r.skipped_disabled} disabled skipped`)
          lines.push(parts.join(', ') + '.')
        }
        toast.success('Chat tools granted.', { description: lines.join(' ') })
        setChosenGroups({})
        close()
      },
      (e) => setError(`Could not grant the tools: ${message(e, 'unknown error')}`),
    )
  }

  const importKeboola = () => {
    const target = source?.keboola_import
    if (!target) return
    void run(
      async () => {
        const created = await client.importKeboola(target.stack_url, target.token_env ?? null)
        if (created.token_seeded === false)
          toast.error(
            'Connection created, but the stored credential couldn’t be verified — use Set token to add a working token.',
          )
        else toast.success('Keboola imported as a managed connection.')
        await refresh()
      },
      (e) => toast.error(`Import failed: ${message(e, 'unknown error')}`),
    )
  }

  const addHref = source ? addTablesHref(source) : null
  const addItem: OverflowMenuItem[] = addHref ? [{ label: 'Add tables…', href: addHref }] : []
  const menu: OverflowMenuItem[] = !source
    ? []
    : source.derived
      ? [
          ...addItem,
          { label: 'Open its tables', href: '/admin/tables' },
          { label: '', separator: true },
          { label: source.settings_label || 'Settings', href: source.settings_href || '/admin' },
        ]
      : [
          ...addItem,
          {
            label: 'Rename…',
            onSelect: () => {
              setName(source.name)
              setDialog({ kind: 'rename' })
            },
          },
          ...(isDocumentSource(source.source_type)
            ? []
            : [{ label: 'Test connection', onSelect: test, disabled: busy }]),
          ...(source.source_type === 'sharepoint'
            ? [{ label: 'Open fleet view', href: '/admin/extraction' }]
            : []),
          ...(source.source_type === 'google_drive'
            ? [{ label: 'Edit folder and key…', href: driveEditHref(source.id) }]
            : source.source_type === 'confluence_service'
              ? [{ label: 'Edit schedule and token…', href: confluenceEditHref(source.id) }]
              : []),
          ...(isKeboola && !source.is_default
            ? [{ label: 'Make default project', onSelect: makeDefault, disabled: busy }]
            : []),
          { label: '', separator: true },
          { label: 'Delete source', danger: true, onSelect: () => setDialog({ kind: 'delete' }) },
        ]

  const secretDialog = dialog?.kind === 'token' && (
    <DialogShell
      open
      title={dialog.secret === 'master' ? 'Semantic-layer token' : 'Storage token'}
      onDismiss={close}
      error={error ?? undefined}
      initialFocusId="ds-secret-value"
      actions={
        <>
          <Button type="button" variant="invisible" onClick={close}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={busy}
            onClick={() => saveSecret(dialog.secret)}
          >
            {busy ? 'Saving…' : 'Save token'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="ds-secret-value">
          {dialog.secret === 'master' ? 'Semantic-layer token' : 'Storage token'}
        </Label>
        <TextInput
          id="ds-secret-value"
          type="password"
          value={secret}
          onValueChange={setSecret}
          autoComplete="off"
        />
        <FormGroup.Help>
          {dialog.secret === 'master'
            ? 'Keboola calls this the project’s master (owner) token — required only for the semantic layer’s metrics and glossary.'
            : 'Stored encrypted in the server vault. The old token stops being used once this one is saved.'}
        </FormGroup.Help>
      </FormGroup>
    </DialogShell>
  )

  const dialogs = source && (
    <>
      {dialog?.kind === 'rename' && (
        <DialogShell
          open
          title="Rename source"
          onDismiss={close}
          error={error ?? undefined}
          initialFocusId="ds-rename"
          actions={
            <>
              <Button type="button" variant="invisible" onClick={close}>
                Cancel
              </Button>
              <Button type="button" variant="primary" disabled={busy} onClick={saveName}>
                {busy ? 'Saving…' : 'Save'}
              </Button>
            </>
          }
        >
          <FormGroup>
            <Label htmlFor="ds-rename">Name</Label>
            <TextInput id="ds-rename" value={name} onValueChange={setName} autoComplete="off" />
          </FormGroup>
        </DialogShell>
      )}
      {secretDialog}
      <ConfirmAction
        open={dialog?.kind === 'remove-master'}
        title="Remove the semantic-layer token?"
        body={<>Semantic-layer sync for this project stops working until a new token is set.</>}
        confirmLabel="Remove token"
        busyLabel="Removing…"
        busy={busy}
        error={error ?? undefined}
        onCancel={close}
        onConfirm={removeMasterNow}
      />
      <ConfirmAction
        open={dialog?.kind === 'unbind'}
        title="Forget the bound project?"
        body={
          <>The next token you store binds this connection to whichever project that token opens.</>
        }
        confirmLabel="Forget project"
        busyLabel="Clearing…"
        busy={busy}
        error={error ?? undefined}
        onCancel={close}
        onConfirm={unbindNow}
      />
      <ConfirmAction
        open={dialog?.kind === 'chat-off'}
        title="Turn off chat tools?"
        body={
          <>
            The agent loses this project’s Keboola tools and the stored copy of the token is
            deleted.
          </>
        }
        confirmLabel="Turn off"
        busyLabel="Turning off…"
        busy={busy}
        error={error ?? undefined}
        onCancel={close}
        onConfirm={chatToolsOffNow}
      />
      <ConfirmAction
        open={dialog?.kind === 'delete'}
        title="Delete source?"
        body={<>“{source.name}” will be removed. This cannot be undone.</>}
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy={busy}
        error={error ?? undefined}
        onCancel={close}
        onConfirm={remove}
      />
      {dialog?.kind === 'refusal' && (
        <ConfirmAction
          open
          title={
            dialog.refusal.kind === 'widen' ? 'Widen access?' : 'Registered tables are affected'
          }
          body={dialog.refusal.text}
          confirmLabel={dialog.refusal.kind === 'widen' ? 'Yes, widen access' : 'Apply anyway'}
          tone="primary"
          busy={busy}
          onCancel={close}
          onConfirm={() => {
            const retry = dialog.retry
            const kind = dialog.refusal.kind
            setDialog(dialog.back)
            retry(kind === 'widen' ? { widen: true } : { repoint: true })
          }}
        />
      )}
      {dialog?.kind === 'grant' && (
        <DialogShell
          open
          title="Grant chat tools"
          onDismiss={close}
          error={error ?? undefined}
          actions={
            <>
              <Button type="button" variant="invisible" onClick={close}>
                Cancel
              </Button>
              <Button type="button" variant="primary" disabled={busy} onClick={grantNow}>
                {busy ? 'Granting…' : 'Grant'}
              </Button>
            </>
          }
        >
          {groups.data ? (
            <GroupPicker
              groups={groups.data}
              chosen={chosenGroups}
              disabled={busy}
              onChange={setChosenGroups}
              tiered={false}
              subject="these tools"
            />
          ) : (
            <StateView
              state={groups.isError ? 'failed' : 'loading'}
              message={
                groups.isError
                  ? `Failed to load groups: ${humanError(groups.error)}`
                  : 'Loading groups…'
              }
            />
          )}
        </DialogShell>
      )}
    </>
  )

  return {
    connection,
    connectionState: {
      isError: connectionQuery.isError,
      error: connectionQuery.error,
      retry: () => void connectionQuery.refetch(),
    },
    mismatch,
    busy,
    menu,
    dialogs,
    rename: () => {
      setName(source?.name ?? '')
      setDialog({ kind: 'rename' })
    },
    setToken: (kind) => setDialog({ kind: 'token', secret: kind }),
    removeMaster: () => setDialog({ kind: 'remove-master' }),
    unbind: () => setDialog({ kind: 'unbind' }),
    makeDefault,
    setEnforcement,
    chatToolsOn,
    chatToolsOff: () => setDialog({ kind: 'chat-off' }),
    grantChatTools: () => setDialog({ kind: 'grant' }),
    importKeboola,
  }
}
