import { Button } from '@keboola/design'
import { useState } from 'react'
import { FactList, FactStrip, Note, StateView, type Fact } from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { AppLink } from '../../patterns/AppLink'
import { documentSample, edgeTypes, nodeTypes, type Draft, type Impact } from './api'
import { costText } from './check'
import type { StepDeps } from './deps'
import { StepButton } from './StepButton'
import { unreviewedCount } from './review'
import { errorDetail } from './status'

export function PublishButton({
  draft,
  onPublish,
}: {
  draft: Draft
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
      toast(errorDetail(error, 'Publishing failed. Try again.'), 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <Button
      type="button"
      disabled={busy || empty}
      disabledReason={!busy && empty ? 'Add at least one type before publishing' : undefined}
      onClick={() => void publish()}
    >
      {busy ? 'Publishing…' : 'Publish'}
    </Button>
  )
}

function impactFacts(impact: Impact): Fact[] {
  const read = impact.already_read
  return [
    {
      label: 'New and changed documents',
      value: impact.extraction_enabled
        ? 'Use the published ontology at once, the next time they are read.'
        : 'Claim extraction is off on this instance (extraction.facts.enabled), so publishing makes no document be read. Once it is on, new and changed documents use the published ontology.',
    },
    {
      label: 'Documents already read',
      value: (
        <>
          Change only when an admin starts a re-read on the source.{' '}
          {!read
            ? 'How many were read could not be counted.'
            : read.documents === 0
              ? 'None has been read from a SharePoint source yet.'
              : `${pluralize(read.documents, 'document')} read from SharePoint sources. Re-reading them: ${costText(read)}`}{' '}
          Documents in uploaded Collections are not counted.{' '}
          <AppLink href="/admin/data-sources">Open Sources</AppLink>
        </>
      ),
    },
    {
      label: 'Search',
      value: impact.query_map_enabled
        ? 'The ontology search map is on: the published names reach Collections search at once, without a re-read and at no cost.'
        : 'The ontology search map is off (features.ontology_query_map), so publishing does not change Collections search.',
    },
  ]
}

export function publishSections(deps: StepDeps, published: string | null): FormPageSection[] {
  const { draft, impact } = deps
  const entities = Object.keys(nodeTypes(draft)).length
  const relationships = Object.keys(edgeTypes(draft)).length
  const unreviewed = unreviewedCount(draft)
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
      onSubmit: async (values) => {
        const name = String(values.name ?? '').trim()
        if (!name) throw new Error('Enter a name.')
        await deps.write(() => ({ name }))
      },
    },
    {
      id: 'publish-impact',
      title: 'What publishing changes',
      description:
        'Publishing is the only step that changes the live ontology. Publishing itself calls no model and re-reads nothing.',
      body: () => (
        <>
          {published && <Note tone="neutral">{published}</Note>}
          {unreviewed > 0 && (
            <Note tone="warn" action={{ label: 'Review them', onClick: () => deps.goTo('review') }}>
              {pluralize(unreviewed, 'type')} still to review. Publishing includes every type in the
              draft.
            </Note>
          )}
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
            <FactList
              facts={impactFacts(impact.data)}
              layout="properties"
              wrapLabels
              label="Impact of publishing"
            />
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
