import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { byUrgency, FactStrip, Note, StateView, type NoteItem } from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { AppLink } from '../../patterns/AppLink'
import {
  documentSample,
  edgeTypes,
  estimatedCost,
  nodeTypes,
  type CostEstimate,
  type Draft,
  type Impact,
} from './api'
import type { StepDeps } from './deps'
import { StepButton } from './StepButton'
import { unreviewedCount } from './review'
import { TextRows, type TextRow } from './TextRows'

const NAME_ERRORS: Readonly<Record<string, string>> = {
  slug_reserved: 'That ontology name is reserved. Choose a different “Ontology name” on step 6.',
  source_owned:
    'A connected source keeps the semantic model with that name up to date. Choose a different “Ontology name” on step 6.',
}

function publishError(error: unknown): string {
  const detail = error instanceof ApiError ? (error.detail as { code?: unknown } | null) : null
  return NAME_ERRORS[String(detail?.code)] ?? humanError(error)
}

function blockedReason(empty: boolean, renaming: boolean): string | undefined {
  if (empty) return 'Add at least one type before publishing'
  return renaming ? 'Save the new name first' : undefined
}

export function PublishButton({
  draft,
  renaming,
  onPublish,
}: {
  draft: Draft
  renaming: boolean
  onPublish: () => Promise<{ model: Record<string, unknown> }>
}) {
  const [busy, setBusy] = useState(false)
  const empty = Object.keys(nodeTypes(draft)).length + Object.keys(edgeTypes(draft)).length === 0
  const publish = async () => {
    setBusy(true)
    try {
      const { model } = await onPublish()
      toast(
        typeof model.slug === 'string' ? `Published as "${model.slug}"` : 'Published',
        'success',
      )
    } catch (error) {
      toast(publishError(error), 'error')
    } finally {
      setBusy(false)
    }
  }
  const reason = blockedReason(empty, renaming)
  return (
    <Button
      type="button"
      disabled={busy || reason !== undefined}
      disabledReason={busy ? undefined : reason}
      onClick={() => void publish()}
    >
      {busy ? 'Publishing…' : 'Publish'}
    </Button>
  )
}

function costText(cost: CostEstimate): string {
  const estimate = estimatedCost(cost)
  return estimate === null
    ? 'No estimate: there is no cost history from the last 30 days to base it on.'
    : `${estimate}, based on the average cost per document on this instance over the last 30 days.`
}

function impactRows(impact: Impact): TextRow[] {
  const read = impact.already_read
  return [
    {
      key: 'new',
      title: 'New and changed documents',
      body: impact.extraction_enabled
        ? 'Use the published ontology at once, the next time they are read.'
        : 'Claim extraction is off on this instance (extraction.facts.enabled), so publishing makes no document be read. Once it is on, new and changed documents use the published ontology.',
    },
    {
      key: 'read',
      title: 'Documents already read',
      body: (
        <>
          A document the model found nothing in is read again by the next normal extraction pass
          after the ontology changes, while claim extraction is on. Every other one stays as it is;
          on a SharePoint source it changes when an admin starts a re-read.{' '}
          {!read
            ? 'How many were read could not be counted.'
            : read.documents === 0
              ? 'None has been read from a SharePoint source yet.'
              : `${pluralize(read.documents, 'document')} read from SharePoint sources, including any it found nothing in. The price of reading all of them again, if all are due, follows. ${costText(read)}`}{' '}
          Uploaded Collections cannot be re-read yet: any other document there gets the new ontology
          only after its content changes and an extraction runs. Uploads are not counted here.{' '}
          <AppLink href="/admin/data-sources">Open Sources</AppLink>
        </>
      ),
    },
    {
      key: 'search',
      title: 'Search',
      body: impact.query_map_enabled
        ? 'The ontology search map is on: the published names reach Collections search at once, without a re-read and at no cost.'
        : 'The ontology search map is off (features.ontology_query_map), so publishing does not change Collections search.',
    },
  ]
}

function publishNotes(deps: StepDeps, published: string | null): NoteItem[] {
  const unreviewed = unreviewedCount(deps.draft)
  const items: NoteItem[] = []
  if (published) items.push({ id: 'reread', tone: 'neutral', title: published })
  if (unreviewed > 0) {
    items.push({
      id: 'unreviewed',
      tone: 'warn',
      title: `${pluralize(unreviewed, 'type')} still to review`,
      detail: 'Publishing includes every type in the draft.',
      action: { label: 'Review them', onClick: () => deps.goTo('review') },
    })
  }
  const suggested = deps.draft.suggestions?.length ?? 0
  if (suggested > 0) {
    items.push({
      id: 'suggested',
      tone: 'neutral',
      title: `${pluralize(suggested, 'suggested type')} waiting`,
      detail: 'Suggested types are not published until you add them.',
      action: { label: 'Review suggestions', onClick: () => deps.goTo('review') },
    })
  }
  return byUrgency(items)
}

export function publishSections(
  deps: StepDeps,
  published: string | null,
  onNameEdit: (name: string | null) => void,
): FormPageSection[] {
  const { draft, impact } = deps
  const entities = Object.keys(nodeTypes(draft)).length
  const relationships = Object.keys(edgeTypes(draft)).length
  const notes = publishNotes(deps, published)
  return [
    {
      id: 'publish-name',
      title: '6. Publish: name it',
      description:
        'The name identifies the published semantic model; publishing again under the same name replaces it.',
      fields: [
        {
          kind: 'text',
          name: 'name',
          label: 'Ontology name',
          required: true,
          placeholder: 'e.g. acme_knowledge',
        },
      ],
      values: { name: draft.name },
      revision: draft.updated_at ?? undefined,
      submitLabel: 'Save name',
      disableSubmitUntilDirty: true,
      onValuesChange: (values) => {
        const name = String(values.name ?? '').trim()
        onNameEdit(name === draft.name ? null : name)
      },
      onSubmit: async (values) => {
        const name = String(values.name ?? '').trim()
        if (!name) throw new Error('Enter a name.')
        await deps.write(() => ({ name }))
        onNameEdit(null)
      },
    },
    {
      id: 'publish-impact',
      title: 'What publishing changes',
      description:
        'Publishing is the only step that changes the live ontology. Publishing itself calls no model and re-reads nothing.',
      body: () => (
        <>
          {notes.length > 0 && <Note items={notes} />}
          <FactStrip
            label="Freeze summary"
            facts={[
              { label: 'Entity types', value: formatNumber(entities) },
              { label: 'Relationship types', value: formatNumber(relationships) },
              { label: 'Sample documents', value: formatNumber(documentSample(draft).length) },
              {
                label: 'Documents in scope',
                value: impact.data ? formatNumber(impact.data.in_scope.documents) : '—',
              },
            ]}
          />
          {impact.failed ? (
            <StateView
              state="failed"
              message="Could not work out the impact on documents already read."
              action={<StepButton kind="secondary" label="Try again" onClick={impact.retry} />}
            />
          ) : impact.data ? (
            <TextRows label="Impact of publishing" rows={impactRows(impact.data)} />
          ) : (
            <StateView state="loading" message="Working out the impact…" />
          )}
          <p>
            Adding a type later costs more than adding an attribute: documents already read never
            looked for it, so finding it means a re-read.
          </p>
        </>
      ),
    },
  ]
}
