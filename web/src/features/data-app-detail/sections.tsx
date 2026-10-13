import { useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  CodeBlock,
  ConfirmAction,
  FactList,
  StateView,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { useAppToast } from '../../components/Toaster'
import type { FormSections, SelectOption } from '../../patterns/FormPage'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import { DETAIL_QUERY_KEY, LOGS_QUERY_KEY } from './keys'
import type { DataAppDetail, DataAppPatchResult } from './types'

const IDENTITY_OPTIONS: SelectOption[] = [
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
  form: FormSections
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
  return {
    id: 'facts',
    title: 'Details',
    frame: true,
    body: <FactList facts={facts} layout="grid" />,
  }
}

function IdentitySection({
  api,
  app,
  canEdit,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  canEdit: boolean
  form: FormSections
}) {
  const note = (
    <p>
      {app.data_identity === 'viewer' ? IDENTITY_NOTE_VIEWER : identityNoteOwner(app.owner_email)}
    </p>
  )
  if (!canEdit) return note
  return <IdentityForm api={api} app={app} form={form} intro={note} />
}

function IdentityForm({
  api,
  app,
  form,
  intro,
}: {
  api: ApiClient
  app: DataAppDetail
  form: FormSections
  intro: ReactNode
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [confirmation, setConfirmation] = useState<{
    hint: string
    resolve: (confirmed: boolean) => void
  } | null>(null)
  const [generation, setGeneration] = useState(0)
  const toast = useAppToast()

  const patch = useMutation({
    mutationFn: (vars: { identity: 'owner' | 'viewer'; confirmBroadShare: boolean }) =>
      client.patch(app.slug, {
        data_identity: vars.identity,
        confirm_broad_share: vars.confirmBroadShare,
      }),
    onSuccess: (patched: DataAppPatchResult) => {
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
  })

  const save = async (identity: 'owner' | 'viewer') => {
    try {
      await patch.mutateAsync({ identity, confirmBroadShare: false })
    } catch (error) {
      const needed = asBroadShareConfirmation(error)
      if (!needed) {
        if (error instanceof ApiError && error.status === 501) {
          throw new Error('Requires the Postgres app-state backend.', { cause: error })
        }
        throw error
      }
      const confirmed = await new Promise<boolean>((resolve) =>
        setConfirmation({ hint: needed.hint, resolve }),
      )
      if (!confirmed) {
        setConfirmation(null)
        setGeneration((g) => g + 1)
        throw new Error('Not saved: the change was not confirmed.', { cause: error })
      }
      try {
        await patch.mutateAsync({ identity, confirmBroadShare: true })
      } finally {
        setConfirmation(null)
      }
    }
  }

  return (
    <>
      {form.body(
        {
          id: 'identity',
          title: 'Data identity',
          intro,
          fields: [
            {
              kind: 'select',
              name: 'data_identity',
              label: 'Data identity',
              required: true,
              options: IDENTITY_OPTIONS,
            },
          ],
          values: { data_identity: app.data_identity },
          submitDisabled: patch.isPending,
          onSubmit: (values) => save(values.data_identity === 'viewer' ? 'viewer' : 'owner'),
        },
        `${app.slug}:${generation}`,
      )}
      <ConfirmAction
        open={confirmation !== null}
        title="This change needs confirmation"
        body={confirmation?.hint}
        confirmLabel="Proceed anyway"
        busy={patch.isPending}
        tone="danger"
        onCancel={() => confirmation?.resolve(false)}
        onConfirm={() => confirmation?.resolve(true)}
      />
    </>
  )
}

function LogsSection({ api, slug }: { api: ApiClient; slug: string }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const logs = useQuery({
    queryKey: LOGS_QUERY_KEY(slug),
    queryFn: () => client.logs(slug, 200),
    retry: false,
  })
  if (logs.isPending) return <StateView state="loading" message="Loading logs…" />
  let text: string
  if (logs.isError) text = 'Failed to load logs: ' + errMessage(logs.error)
  else text = logs.data.logs || '(no logs yet)'
  return <CodeBlock code={text} label="Logs" />
}

function DescriptionOverrideSection({
  api,
  app,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  form: FormSections
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()

  return form.body(
    {
      id: 'description-override',
      title: 'Description override',
      intro: (
        <p>
          The ingest sync refreshes this app&apos;s description; a value here pins your own and
          won&apos;t be clobbered.
        </p>
      ),
      fields: [
        {
          kind: 'text',
          name: 'description',
          label: 'Description override',
          placeholder: 'Custom description…',
        },
      ],
      values: { description: app.description_override ?? '' },
      onSubmit: async (values) => {
        const description = typeof values.description === 'string' ? values.description : ''
        await client.patch(app.slug, { description, confirm_broad_share: false })
        toast('Saved', 'success')
        await queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
      },
    },
    app.slug,
  )
}

export function mainSections(app: DataAppDetail, ctx: SectionsContext): DetailSection[] {
  const sections: DetailSection[] = []
  if (app.kind === 'hosted') {
    sections.push({
      id: 'identity',
      title: 'Data identity',
      body: (
        <IdentitySection
          api={ctx.api}
          app={app}
          canEdit={ctx.canManage && !app.is_draft}
          form={ctx.form}
        />
      ),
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
      body: <DescriptionOverrideSection api={ctx.api} app={app} form={ctx.form} />,
    })
  }
  return sections
}

export function asideSections(app: DataAppDetail): DetailSection[] {
  return [factsSection(app)]
}
