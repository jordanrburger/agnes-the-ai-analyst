import {
  Button,
  ButtonGroup,
  FormGroup,
  Label,
  Select,
  TextInput,
  type SelectItem,
} from '@keboola/design'
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { CodeBlock, ConfirmAction, FactList, type DetailSection, type Fact } from '../../patterns'
import { useAppToast } from '../../components/Toaster'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import { DETAIL_QUERY_KEY, LOGS_QUERY_KEY } from './keys'
import type { DataAppDetail, DataAppPatchResult } from './types'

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
  const facts: Fact[] = [{ label: 'Slug', value: <code>{app.slug}</code> }]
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
  return { id: 'facts', title: 'Details', body: <FactList facts={facts} layout="grid" /> }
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
    <>
      <p>
        {app.data_identity === 'viewer' ? IDENTITY_NOTE_VIEWER : identityNoteOwner(app.owner_email)}
      </p>
      {canEdit && <IdentityForm api={api} app={app} />}
    </>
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
  const toast = useAppToast()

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
        toast('Saved. No redeploy was needed.', 'success')
      } else if (redeploy.ok) {
        toast('Saved — redeploy triggered.', 'success')
      } else {
        toast(
          'Saved, but the redeploy failed' + (redeploy.detail ? ': ' + redeploy.detail : '.'),
          'error',
        )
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
        toast('Requires the Postgres app-state backend.', 'error')
        return
      }
      toast('Failed: ' + errMessage(error), 'error')
    },
  })

  return (
    <>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          setConfirmation(null)
          patch.mutate({ identity: value, confirmBroadShare: false })
        }}
      >
        <FormGroup>
          <Label htmlFor="dda-identity">Data identity</Label>
          <Select
            id="dda-identity"
            items={IDENTITY_OPTIONS}
            value={value}
            onValueChange={(next) => setValue(next as 'owner' | 'viewer')}
          />
        </FormGroup>
        <ButtonGroup>
          <Button type="submit" variant="primary" disabled={patch.isPending}>
            Save
          </Button>
        </ButtonGroup>
      </form>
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
  return <CodeBlock code={text} label="Logs" />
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
    <>
      <p>
        The ingest sync refreshes this app&apos;s description; a value here pins your own and
        won&apos;t be clobbered.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          patch.mutate()
        }}
      >
        <FormGroup>
          <TextInput
            aria-label="Description override"
            value={value}
            placeholder="Custom description…"
            onValueChange={setValue}
          />
        </FormGroup>
        <ButtonGroup>
          <Button type="submit" variant="primary" disabled={patch.isPending}>
            Save
          </Button>
        </ButtonGroup>
      </form>
    </>
  )
}

export function mainSections(app: DataAppDetail, ctx: SectionsContext): DetailSection[] {
  const sections: DetailSection[] = []
  if (app.kind === 'hosted') {
    sections.push({
      id: 'identity',
      title: 'Data identity',
      body: <IdentitySection api={ctx.api} app={app} canEdit={ctx.canManage && !app.is_draft} />,
    })
  }
  if (ctx.canManage && app.kind === 'hosted') {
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
