import { Note } from '../../patterns'
import { EditableRows, type EditableChoice, type RowValues } from '../../patterns/EditableRows'
import type { FormPageSection } from '../../patterns/FormPage'
import { pluralize } from '../../patterns/pluralize'
import { documentSample, PROPOSAL_DOCUMENTS, type SampleEntry } from './api'
import type { StepDeps } from './deps'

const SUGGESTED_DOCUMENTS = 8

export interface SampleRow extends SampleEntry {
  key: string
}

export function sampleRows(sample: readonly SampleEntry[]): SampleRow[] {
  return sample.map((entry) => ({ ...entry, key: `${entry.collection_id}/${entry.file_id}` }))
}

function cell(values: RowValues, key: string): string {
  return values[key] ?? ''
}

function fileChoices(
  deps: StepDeps,
  sample: readonly SampleEntry[],
  collectionId: string,
): EditableChoice[] {
  const listed = deps.files.get(collectionId)?.files ?? []
  const choices = listed.map((file) => ({ value: file.id, label: file.name }))
  const known = new Set(choices.map((choice) => choice.value))
  for (const entry of sample) {
    if (entry.collection_id === collectionId && !known.has(entry.file_id)) {
      choices.push({ value: entry.file_id, label: entry.name })
      known.add(entry.file_id)
    }
  }
  return choices
}

function filePlaceholder(deps: StepDeps, collectionId: string): string {
  if (!collectionId) return 'Pick a collection first'
  const files = deps.files.get(collectionId)
  if (!files) return 'Loading files…'
  return files.files.length === 0 ? 'No files in this collection' : 'Pick a document'
}

export interface SampleEdits {
  dirty: boolean
  version: number
  onDirtyChange: (dirty: boolean) => void
  onReplaced: () => void
  search: { term: string; setTerm: (term: string) => void }
}

function replaceConfirm(deps: StepDeps, collectionId: string, unsaved: boolean) {
  const replaced = documentSample(deps.draft).filter(
    (entry) => entry.collection_id === collectionId,
  ).length
  if (!collectionId || (replaced === 0 && !unsaved)) return null
  const lost = [
    replaced
      ? `Suggesting replaces ${pluralize(replaced, 'document')} from this collection in your sample.`
      : '',
    unsaved ? 'Changes to your sample that you have not saved are lost.' : '',
  ]
  return {
    title: 'Replace part of your sample?',
    body: lost.filter(Boolean).join(' '),
    label: 'Replace with suggestions',
    tone: 'danger' as const,
  }
}

export function sampleSections(
  deps: StepDeps,
  rows: SampleRow[],
  edits: SampleEdits,
): FormPageSection[] {
  const { draft, collections } = deps
  const sample = documentSample(draft)
  const collectionName = (id: string) =>
    collections?.find((collection) => collection.id === id)?.name ?? id
  const fileName = (collectionId: string, fileId: string) =>
    fileChoices(deps, sample, collectionId).find((choice) => choice.value === fileId)?.label ??
    fileId
  return [
    {
      id: 'sample-pick',
      title: '2. Sample: which documents should the proposal read?',
      description:
        'The ontology is proposed from real documents, never from memory of what they probably contain. Pick a collection and get a spread of its documents; this costs nothing.',
      intro: collections === null ? <Note tone="warn">Could not load collections</Note> : undefined,
      fields: [
        {
          kind: 'select',
          name: 'collection',
          label: 'Collection',
          options: [
            { value: '', label: 'Pick a collection' },
            ...(collections ?? []).map((collection) => ({
              value: collection.id,
              label: collection.name,
            })),
          ],
        },
      ],
      values: { collection: '' },
      submitLabel: 'Suggest documents',
      submitConfirm: (values) => replaceConfirm(deps, String(values.collection ?? ''), edits.dirty),
      onSubmit: async (values) => {
        const collection = String(values.collection ?? '')
        if (!collection) throw new Error('Pick a collection first.')
        await deps.write(() => ({
          suggest_sample: { collection_id: collection, size: SUGGESTED_DOCUMENTS },
        }))
        edits.onReplaced()
      },
    },
    {
      id: 'sample-documents',
      title: 'Your sample',
      description: `Five to ten documents that differ from each other work best. Remove or add rows, then save. The proposal reads the first ${PROPOSAL_DOCUMENTS}.`,
      body: (onDirtyChange) => (
        <EditableRows<SampleRow>
          key={edits.version}
          label="Document sample"
          rows={rows}
          rowKey={(row) => row.key}
          rowLabel={(row) => row.name}
          columns={[
            {
              id: 'collection',
              header: 'Collection',
              kind: 'select',
              placeholder: 'Pick a collection…',
              options: (collections ?? []).map((collection) => ({
                value: collection.id,
                label: collection.name,
              })),
              validate: (value) => (value ? undefined : 'Pick a collection and a document first'),
            },
            {
              id: 'file',
              header: 'Document',
              kind: 'select',
              placeholder: 'Pick a document',
              enabledWhen: (values) => Boolean(cell(values, 'collection')),
              options: (values) => fileChoices(deps, sample, cell(values, 'collection')),
              validate: (value, values, all) => {
                if (!value) return filePlaceholder(deps, cell(values, 'collection'))
                const twins = all.filter(
                  (row) =>
                    cell(row, 'collection') === cell(values, 'collection') &&
                    cell(row, 'file') === value,
                )
                return twins.length > 1
                  ? `"${fileName(cell(values, 'collection'), value)}" is already in the sample`
                  : undefined
              },
            },
          ]}
          initial={(row) => ({ collection: row.collection_id, file: row.file_id })}
          add={{
            label: '+ Add document',
            create: (entries) => {
              edits.search.setTerm('')
              return {
                key: `new_document_${entries.length + 1}_${Date.now()}`,
                collection_id: '',
                file_id: '',
                name: 'New document',
              }
            },
          }}
          search={{
            value: edits.search.term,
            onChange: edits.search.setTerm,
            searchText: (row, values) => [
              collectionName(cell(values, 'collection')),
              fileName(cell(values, 'collection'), cell(values, 'file')),
              row.name,
            ],
          }}
          removable
          empty="No documents picked yet."
          submitLabel="Save sample"
          busyLabel="Saving…"
          onDirtyChange={(dirty) => {
            onDirtyChange(dirty)
            edits.onDirtyChange(dirty)
          }}
          onSubmit={async (entries) => {
            const next = entries.map(({ row, values }) => {
              const collection = cell(values, 'collection')
              const file = cell(values, 'file')
              const unchanged = row.collection_id === collection && row.file_id === file
              return {
                collection_id: collection,
                file_id: file,
                name: unchanged
                  ? row.name
                  : `${collectionName(collection)} / ${fileName(collection, file)}`,
              }
            })
            await deps.write(() => ({ document_sample: next }))
          }}
        />
      ),
    },
  ]
}
