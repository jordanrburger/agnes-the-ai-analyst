import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction, Note, StateView } from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { pluralize } from '../../patterns/pluralize'
import { documentSample, edgeTypes, nodeTypes, PROPOSAL_DOCUMENTS } from './api'
import type { StepDeps } from './deps'
import { exampleOf, typeDescription } from './model'
import { TextRows } from './TextRows'

function ProposeAction({ deps }: { deps: StepDeps }) {
  const { client, draft } = deps
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const documents = Math.min(documentSample(draft).length, PROPOSAL_DOCUMENTS)
  const entities = Object.keys(nodeTypes(draft)).length
  const relationships = Object.keys(edgeTypes(draft)).length
  const replacing = entities + relationships > 0

  const propose = async () => {
    setAsking(false)
    setBusy(true)
    setError(null)
    try {
      await deps.adopt(await client.propose(draft.id, replacing))
    } catch (failure) {
      setError(humanError(failure))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {error && <Note tone="danger">{error}</Note>}
      <div>
        <Button
          type="button"
          variant={replacing ? 'secondary' : 'primary'}
          isLoading={busy}
          disabled={busy || documents === 0}
          disabledReason={
            !busy && documents === 0 ? 'Pick a document sample in step 2 first' : undefined
          }
          onClick={() => (replacing ? setAsking(true) : void propose())}
        >
          {busy ? 'Proposing…' : replacing ? 'Propose again' : 'Propose types'}
        </Button>
      </div>
      <ConfirmAction
        open={asking}
        title="Replace the types in this draft?"
        body={`A new proposal replaces ${pluralize(entities, 'entity type')} and ${pluralize(relationships, 'relationship type')}, including your edits. The published ontology does not change until you publish.`}
        confirmLabel="Replace with a new proposal"
        busy={busy}
        onCancel={() => setAsking(false)}
        onConfirm={() => void propose()}
      />
    </>
  )
}

function proposedRows(deps: StepDeps) {
  const rows = (kind: string, defs: Record<string, Record<string, unknown>>) =>
    Object.entries(defs).map(([name, spec]) => {
      const example = exampleOf(spec ?? {})
      return {
        key: `${kind}-${name}`,
        title: `${name} (${kind})`,
        body: (
          <>
            {typeDescription(spec ?? {}) || 'No description.'}
            <br />
            {example
              ? `Example from ${example.document}: “${example.quote}”`
              : 'No example quote from the sample.'}
          </>
        ),
      }
    })
  return [
    ...rows('entity type', nodeTypes(deps.draft)),
    ...rows('relationship type', edgeTypes(deps.draft)),
  ]
}

export function proposalSections(deps: StepDeps): FormPageSection[] {
  const rows = proposedRows(deps)
  return [
    {
      id: 'proposal-run',
      title: '3. Proposal: let the model draft the types',
      description: `A starting point instead of an empty page. It is one paid model call that reads the first 5,000 characters of up to ${PROPOSAL_DOCUMENTS} sample documents. Nothing is published.`,
      body: () => <ProposeAction deps={deps} />,
    },
    {
      id: 'proposal-types',
      title: 'What the draft holds',
      description:
        'An entity type is a kind of thing; a relationship type connects two of them. An example quote is shown only when it was found word for word in a sampled document.',
      body: () =>
        rows.length ? (
          <TextRows label="Proposed types" rows={rows} />
        ) : (
          <StateView
            state="empty"
            message="No types yet. Run the proposal, or add types by hand in step 4."
          />
        ),
    },
  ]
}
