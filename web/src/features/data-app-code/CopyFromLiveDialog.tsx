import { Button, Checkbox, Label } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { DialogShell, Note, Timestamp } from '../../patterns'
import { dataAppDetailApi } from '../data-app-detail/api'
import { DETAIL_QUERY_KEY, SECRETS_QUERY_KEY } from '../data-app-detail/keys'
import type { DataAppDetail } from '../data-app-detail/types'
import { dataAppCodeApi, type CopyFromLiveResult } from './api'

export const SECRETS_WARNING =
  'A draft job or page that uses these writes to the real systems they open.'

interface MissingSecret {
  name: string
  updated_at: string | null | undefined
}

export interface MissingFromDraft {
  variables: string[]
  secrets: MissingSecret[]
}

function envNames(raw: string | null | undefined): string[] {
  if (!raw) return []
  try {
    const parsed: unknown = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? Object.keys(parsed) : []
  } catch {
    return []
  }
}

export function useMissingFromDraft(api: ApiClient, app: DataAppDetail): MissingFromDraft | null {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const liveSlug = app.parent_slug ?? ''
  const enabled = Boolean(app.is_draft) && liveSlug !== '' && Boolean(app.can_edit)
  const live = useQuery({
    queryKey: DETAIL_QUERY_KEY(liveSlug),
    queryFn: () => client.get(liveSlug),
    enabled,
  })
  const liveSecrets = useQuery({
    queryKey: SECRETS_QUERY_KEY(liveSlug),
    queryFn: () => client.secrets(liveSlug),
    enabled,
  })
  const mySecrets = useQuery({
    queryKey: SECRETS_QUERY_KEY(app.slug),
    queryFn: () => client.secrets(app.slug),
    enabled,
  })
  if (!enabled || !live.data || !liveSecrets.data || !mySecrets.data) return null
  const haveVariables = new Set(envNames(app.env))
  const haveSecrets = new Set(mySecrets.data.secrets.map((s) => s.name))
  return {
    variables: envNames(live.data.env).filter((name) => !haveVariables.has(name)),
    secrets: liveSecrets.data.secrets
      .filter((s) => !haveSecrets.has(s.name))
      .map((s) => ({ name: s.name, updated_at: s.updated_at })),
  }
}

function Group({
  title,
  rows,
  off,
  toggle,
}: {
  title: string
  rows: MissingSecret[]
  off: Set<string>
  toggle: (key: string) => void
}) {
  if (rows.length === 0) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:text-sm tw:font-medium">{title}</p>
      <ul
        className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:overflow-auto tw:p-0 tw:text-sm"
        style={{ maxHeight: '12rem' }}
      >
        {rows.map((row) => {
          const id = `copy-${title}-${row.name}`
          return (
            <li key={row.name} className="tw:flex tw:items-center tw:gap-2">
              <Checkbox
                id={id}
                checked={!off.has(`${title}:${row.name}`)}
                onCheckedChange={() => toggle(`${title}:${row.name}`)}
              />
              <Label htmlFor={id}>
                <code>{row.name}</code>
              </Label>
              {row.updated_at ? (
                <span className="tw:ml-auto tw:text-muted-foreground">
                  Changed <Timestamp value={row.updated_at} mode="relative" />
                </span>
              ) : null}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export function CopyFromLiveDialog({
  api,
  draftSlug,
  missing,
  onClose,
  onCopied,
}: {
  api: ApiClient
  draftSlug: string
  missing: MissingFromDraft
  onClose: () => void
  onCopied: (result: CopyFromLiveResult) => void
}) {
  const queryClient = useQueryClient()
  const client = useMemo(() => dataAppCodeApi(api), [api])
  const [off, setOff] = useState<Set<string>>(new Set())
  const toggle = (key: string) =>
    setOff((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  const variables = missing.variables.map((name) => ({ name, updated_at: null }))
  const pickedVariables = variables
    .filter((r) => !off.has(`Variables:${r.name}`))
    .map((r) => r.name)
  const pickedSecrets = missing.secrets
    .filter((r) => !off.has(`Secrets:${r.name}`))
    .map((r) => r.name)
  const count = pickedVariables.length + pickedSecrets.length
  const copy = useMutation({
    mutationFn: () =>
      client.copyFromLive(draftSlug, { variables: pickedVariables, secrets: pickedSecrets }),
    meta: { success: 'Copied from live', errorShownInline: true },
    onSuccess: async (result) => {
      onCopied(result)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: SECRETS_QUERY_KEY(draftSlug) }),
        queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(draftSlug) }),
      ])
      onClose()
    },
  })
  return (
    <DialogShell
      open
      size="large"
      title="Copy from live"
      onDismiss={onClose}
      error={copy.error ? humanError(copy.error) : undefined}
      actions={
        <>
          <Button variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            isLoading={copy.isPending}
            disabled={count === 0 || copy.isPending}
            disabledReason={count === 0 ? 'Tick at least one.' : undefined}
            onClick={() => copy.mutate()}
          >
            Copy from live
          </Button>
        </>
      }
    >
      <Group title="Variables" rows={variables} off={off} toggle={toggle} />
      <Group title="Secrets" rows={missing.secrets} off={off} toggle={toggle} />
      {missing.secrets.length > 0 ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{SECRETS_WARNING}</p>
      ) : null}
    </DialogShell>
  )
}

export function CopyFromLiveNote({
  api,
  app,
  onRestart,
}: {
  api: ApiClient
  app: DataAppDetail
  onRestart?: () => void
}) {
  const missing = useMissingFromDraft(api, app)
  const detailClient = useMemo(() => dataAppDetailApi(api), [api])
  const [open, setOpen] = useState(false)
  const [needsRestart, setNeedsRestart] = useState(false)
  const restart = useMutation({
    mutationFn: () => detailClient.deploy(app.slug, true),
    meta: { success: 'Restarting the draft' },
    onSuccess: () => {
      setNeedsRestart(false)
      onRestart?.()
    },
  })
  if (needsRestart)
    return (
      <Note
        tone="neutral"
        actions={[{ label: 'Restart the draft', onClick: () => restart.mutate() }]}
      >
        Copied. The draft uses them after it restarts.
      </Note>
    )
  const lacking = missing ? missing.variables.length + missing.secrets.length : 0
  return (
    <>
      {missing && lacking > 0 ? (
        <Note tone="neutral" actions={[{ label: 'Copy from live', onClick: () => setOpen(true) }]}>
          {`The live app has ${missing.variables.length} variables and ${missing.secrets.length} secrets this draft doesn't.`}
        </Note>
      ) : null}
      {open && missing ? (
        <CopyFromLiveDialog
          api={api}
          draftSlug={app.slug}
          missing={missing}
          onClose={() => setOpen(false)}
          onCopied={(result) => setNeedsRestart(result.redeploy_required)}
        />
      ) : null}
    </>
  )
}
