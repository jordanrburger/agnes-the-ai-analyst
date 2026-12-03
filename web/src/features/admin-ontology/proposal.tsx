import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction, ListSearch, Note, StateView } from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { pluralize } from '../../patterns/pluralize'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { documentSample, edgeTypes, nodeTypes, PROPOSAL_DOCUMENTS } from './api'
import type { StepDeps } from './deps'
import { exampleOf, synonymsOf, typeDescription } from './model'
import type { TypeSearch } from './review'
import { SourceRef } from './SourceRef'
import { StepButton } from './StepButton'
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
        words: [name, typeDescription(spec ?? {}), ...synonymsOf(spec ?? {})],
        body: (
          <>
            {typeDescription(spec ?? {}) || 'No description.'}
            <br />
            {example ? `“${example.quote}”` : 'No example quote.'}
            {example && <SourceRef draft={deps.draft} example={example} />}
          </>
        ),
      }
    })
  return [
    ...rows('entity type', nodeTypes(deps.draft)),
    ...rows('relationship type', edgeTypes(deps.draft)),
  ]
}

function ProposedTypes({ deps, search }: { deps: StepDeps; search: TypeSearch }) {
  const rows = proposedRows(deps)
  if (rows.length === 0)
    return (
      <StateView
        state="empty"
        message="No types yet. Run the proposal, or add types by hand in step 4."
      />
    )
  const shown = rows.filter((row) => matchesAllTerms(row.words, search.term))
  return (
    <>
      {(rows.length > QUICK_FILTER_THRESHOLD || search.term.trim()) && (
        <ListSearch
          count={rows.length}
          noun={{ one: 'type', other: 'types' }}
          value={search.term}
          onChange={search.setTerm}
        />
      )}
      {shown.length ? (
        <TextRows label="Proposed types" rows={shown} />
      ) : (
        <StateView
          state="nothing_found"
          message="No type matches. Clear the search to see every type."
          action={
            <StepButton kind="secondary" label="Clear search" onClick={() => search.setTerm('')} />
          }
        />
      )}
    </>
  )
}

export function proposalSections(deps: StepDeps, search: TypeSearch): FormPageSection[] {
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
      body: () => <ProposedTypes deps={deps} search={search} />,
    },
  ]
}
