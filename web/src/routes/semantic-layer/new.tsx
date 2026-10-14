import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState } from 'react'
import {
  BuilderShell,
  CodeBlock,
  Note,
  StateView,
  UrlTabs,
  useBuilderConversation,
  type BuilderTurnRequest,
} from '../../patterns'
import { semanticLayerApi } from '../../features/semantic-layer/api'
import { semanticModelBuilderApi } from '../../features/semantic-model-builder/api'
import {
  EMPTY_DRAFT,
  applyPatch,
  documentText,
  isDirty,
  isSubmittable,
  type ModelDraft,
  type ModelPatch,
} from '../../features/semantic-model-builder/draft'
import { ModelForm } from '../../features/semantic-model-builder/ModelForm'
import { SaveButton } from '../../features/semantic-model-builder/SaveButton'
import {
  outcomeMessage,
  saveErrorMessage,
  type SaveMessage,
} from '../../features/semantic-model-builder/outcome'

export const Route = createFileRoute('/semantic-layer/new')({
  component: SemanticModelBuilderRoute,
})

const STARTERS = [
  'A model over our orders table',
  'Track revenue and active customers',
  'Just describe the orders and customers tables for now',
]

const INTRO = `Hi! I will help you draft a semantic model. Tell me which tables it should describe — for example, "a model over our orders table" — and I will ground it in what is actually registered here.

A **semantic model** is the agreed description of what your tables mean — which ones matter, what each column is, and how a metric like revenue is actually calculated. Agents read it before they answer, so everyone gets the same number.`

const VIEW_PARAM = 'view'

function SemanticModelBuilderRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const layer = useMemo(() => semanticLayerApi(api), [api])
  const client = useMemo(() => semanticModelBuilderApi(api), [api])
  const isAdmin = bootstrap.user.is_admin
  const overview = useQuery({ queryKey: ['semantic-layer', ''], queryFn: () => layer.list('') })
  const canAuthor = overview.data?.can_author_model ?? false

  const [draft, setDraft] = useState<ModelDraft>(EMPTY_DRAFT)
  const [saving, setSaving] = useState(false)
  const [savedSnapshot, setSavedSnapshot] = useState<string | null>(null)
  const [message, setMessage] = useState<SaveMessage | null>(null)
  const sent = useRef<ModelDraft>(EMPTY_DRAFT)

  const send = useCallback(
    (request: BuilderTurnRequest<ModelDraft>, signal: AbortSignal) => {
      sent.current = request.draft
      return client.turn(request, signal)
    },
    [client],
  )
  const onPatch = useCallback(
    (patch: ModelPatch) => setDraft((current) => applyPatch(current, patch, sent.current)),
    [],
  )
  const conversation = useBuilderConversation<ModelDraft, ModelPatch>({
    draft,
    send,
    onPatch,
    suggestions: STARTERS,
  })

  const save = () => {
    const submitted = draft
    setSaving(true)
    setMessage(null)
    client
      .apply(documentText(submitted), submitted.description || '')
      .then((result) => {
        setSavedSnapshot(JSON.stringify(submitted))
        setMessage(outcomeMessage(result, submitted.name))
      })
      .catch((error: unknown) => setMessage(saveErrorMessage(error)))
      .finally(() => setSaving(false))
  }

  const verb = isAdmin ? 'Publish' : 'Submit for review'
  const blocked = overview.isSuccess && !canAuthor
  const ready = overview.isSuccess && canAuthor

  const config = overview.isPending ? (
    <StateView state="loading" message="Checking whether you can author models here" />
  ) : overview.isError ? (
    <Note
      tone="warn"
      heading="Could not check whether you can author models here"
      action={{ label: 'Try again', onClick: () => void overview.refetch() }}
    >
      Nothing can be saved until this check loads.
    </Note>
  ) : blocked ? (
    <Note
      tone="warn"
      heading="Authoring is turned off here"
      action={{ label: 'Back to the semantic layer', href: '/semantic-layer' }}
    >
      Only admins can author semantic models while Studio is off on this instance. Ask an admin to
      turn Studio on, or to author the model for you.
    </Note>
  ) : (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {message && (
        <Note tone={message.tone} action={message.link}>
          {message.text}
          {message.errors && message.errors.length > 0 && (
            <ul>
              {message.errors.map((text) => (
                <li key={text}>{text}</li>
              ))}
            </ul>
          )}
        </Note>
      )}
      <UrlTabs
        label="Model view"
        source={{ param: VIEW_PARAM }}
        tabs={[
          {
            id: 'draft',
            title: 'Draft',
            content: <ModelForm draft={draft} onChange={setDraft} disabled={saving} />,
          },
          {
            id: 'document',
            title: 'Document',
            content: <CodeBlock code={documentText(draft)} label="Semantic model document" />,
          },
        ]}
      />
    </div>
  )

  return (
    <BuilderShell
      header={{
        title: 'New semantic model',
        back: { href: '/semantic-layer', label: 'Semantic layer' },
        primaryAction: !ready ? undefined : (
          <SaveButton verb={verb} saving={saving} disabled={!isSubmittable(draft)} onSave={save} />
        ),
      }}
      conversation={conversation}
      intro={INTRO}
      placeholder="Tell me what this model should describe…"
      config={config}
      configLabel="Configuration"
      configHint="what this model describes, editable by hand"
      dirty={JSON.stringify(draft) !== savedSnapshot && isDirty(draft)}
      tabParam={VIEW_PARAM}
    />
  )
}
