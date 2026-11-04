import { Button } from '@keboola/design'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { CodeBlock, FactList, FactStrip, Note, StateView, type Fact } from '../../patterns'
import { EditableRows, type EditableChoice, type RowValues } from '../../patterns/EditableRows'
import type { FormField, FormPageSection } from '../../patterns/FormPage'
import type { PageHeaderStatus } from '../../patterns/PageHeader'
import {
  documentSample,
  edgeTypes,
  nodeTypes,
  type Collection,
  type CollectionFiles,
  type Draft,
  type DryRun,
  type OntologyClient,
  type SampleEntry,
  type TypeDefs,
} from './api'
import { formatNumber } from '../../patterns/numberFormat'

export type PendingState = 'imported' | 'edited' | null

export interface SectionDeps {
  client: OntologyClient
  draft: Draft
  collections: Collection[] | null
  files: ReadonlyMap<string, CollectionFiles>
  report: string | null
  dryRun: DryRun | null
  imported: (report: string) => Promise<void>
  edited: () => Promise<void>
  ranDryRun: (result: DryRun) => void
  rows: SectionRows
}

export interface SectionRows {
  entities: TypeRow[]
  relationships: TypeRow[]
  sample: SampleRow[]
}

const COST_PER_DOCUMENT = 0.05

export const YAML_FILE_ACCEPT = {
  'application/yaml': ['.yaml', '.yml'],
  'text/yaml': ['.yaml', '.yml'],
}

export interface TypeRow {
  key: string
  def: Record<string, unknown>
}

export interface SampleRow extends SampleEntry {
  key: string
}

export function attrsToText(attrs: unknown): string {
  if (!attrs || typeof attrs !== 'object') return ''
  return Object.entries(attrs as Record<string, unknown>)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, spec]) => {
      const type =
        spec && typeof spec === 'object' && typeof (spec as { type?: unknown }).type === 'string'
          ? (spec as { type: string }).type
          : 'string'
      return `${name}:${type}`
    })
    .join(', ')
}

export function textToAttrs(
  text: string,
  previous: unknown,
): Record<string, Record<string, unknown>> {
  const before = previous && typeof previous === 'object' ? (previous as TypeDefs) : {}
  const attrs: Record<string, Record<string, unknown>> = {}
  for (const part of text.split(',')) {
    const [rawName, rawType] = part.split(':')
    const name = rawName?.trim()
    if (!name) continue
    attrs[name] = { ...before[name], type: rawType?.trim() || 'string' }
  }
  return attrs
}

function cell(values: RowValues, key: string): string {
  return values[key] ?? ''
}

function uniqueKey(prefix: string, taken: Set<string>): string {
  let index = taken.size + 1
  while (taken.has(`${prefix}_${index}`)) index += 1
  return `${prefix}_${index}`
}

export function typeRows(defs: TypeDefs): TypeRow[] {
  return Object.entries(defs).map(([key, def]) => ({ key, def: def ?? {} }))
}

export function sampleRows(sample: readonly SampleEntry[]): SampleRow[] {
  return sample.map((entry) => ({ ...entry, key: `${entry.collection_id}/${entry.file_id}` }))
}

function requiredUniqueName(value: string, _values: RowValues, all: readonly RowValues[]) {
  const name = value.trim()
  if (!name) return 'Enter a name'
  if (all.filter((row) => cell(row, 'name').trim() === name).length > 1)
    return `"${name}" is used twice`
  return undefined
}

function errorDetail(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    const detail = error.detail as { message?: unknown; error?: unknown } | null | undefined
    if (detail && typeof detail === 'object') {
      if (typeof detail.message === 'string') return detail.message
      if (typeof detail.error === 'string') return detail.error
    }
    return error.message || fallback
  }
  return error instanceof Error ? error.message : fallback
}

function ontologySection(deps: SectionDeps): FormPageSection {
  const { client, draft } = deps
  return {
    id: 'ontology',
    title: 'Ontology',
    description:
      'Or upload a .yaml file — either way, "Import" fills the draft below; it is not applied until you press Save.',
    fields: [
      {
        kind: 'text',
        name: 'name',
        label: 'Ontology name',
        required: true,
        placeholder: 'e.g. acme_knowledge',
      },
      { kind: 'code', name: 'yaml', label: 'Paste a finished ontology (YAML)' },
      { kind: 'file', name: 'file', label: 'Ontology file', accept: YAML_FILE_ACCEPT },
    ],
    values: { name: draft.name, yaml: '', file: null },
    revision: draft.updated_at ?? undefined,
    submitLabel: 'Import into draft',
    onSubmit: async (values) => {
      const name = String(values.name ?? '').trim()
      const pasted = String(values.yaml ?? '').trim()
      const file = values.file instanceof File ? values.file : null
      const renamed = name !== '' && name !== draft.name
      if (!pasted && !file && !renamed) {
        throw new Error('Paste an ontology YAML or upload a file before importing.')
      }
      if (renamed) await client.update(draft.id, { name })
      if (pasted || file) {
        const text = pasted || (await (file as File).text())
        const result = await client.importText(draft.id, text)
        await deps.imported(result.report)
      } else {
        await deps.edited()
      }
    },
  }
}

function sourceSection(deps: SectionDeps): FormPageSection {
  const report = deps.report ?? deps.draft.leftover_report ?? null
  return {
    id: 'source',
    title: 'Source',
    description:
      'Import leftovers — anything the translator could not place structurally lands here, from the "Create" panel\'s Import.',
    body: () =>
      report ? (
        <CodeBlock code={report} label="Import leftovers" />
      ) : (
        <StateView state="empty" message="No import run yet." />
      ),
  }
}

function entitySection(deps: SectionDeps): FormPageSection {
  const { client, draft } = deps
  const rows = deps.rows.entities
  return {
    id: 'entity-types',
    title: 'Entity types',
    description: 'What the corpus talks about. Ask: is it asked about on its own?',
    intro: (
      <Note tone="neutral">
        Attrs: comma-separated name:type pairs, e.g. name:string, revenue_usd:number.
      </Note>
    ),
    body: (onDirtyChange) => (
      <EditableRows<TypeRow>
        label="Entity types"
        rows={rows}
        rowKey={(row) => row.key}
        rowLabel={(row) => row.key}
        columns={[
          {
            id: 'name',
            header: 'Type name',
            kind: 'text',
            placeholder: 'type name',
            validate: requiredUniqueName,
          },
          { id: 'description', header: 'Description', kind: 'text', placeholder: 'description' },
          { id: 'attrs', header: 'Attrs', kind: 'text', placeholder: 'name:string, ...' },
        ]}
        initial={(row) => ({
          name: row.key,
          description: String(row.def.description ?? ''),
          attrs: attrsToText(row.def.attrs),
        })}
        add={{
          label: '+ Add entity type',
          create: (entries) => ({
            key: uniqueKey('new_type', new Set(entries.map((entry) => cell(entry.values, 'name')))),
            def: {},
          }),
        }}
        removable
        empty="No entity types yet."
        submitLabel="Save entity types"
        busyLabel="Saving…"
        onDirtyChange={onDirtyChange}
        onSubmit={async (entries) => {
          const next: TypeDefs = {}
          for (const { row, values } of entries) {
            next[cell(values, 'name').trim()] = {
              ...row.def,
              description: cell(values, 'description').trim(),
              attrs: textToAttrs(cell(values, 'attrs'), row.def.attrs),
            }
          }
          await client.update(draft.id, { node_types: next })
          await deps.edited()
        }}
      />
    ),
  }
}

function relationshipSection(deps: SectionDeps): FormPageSection {
  const { client, draft } = deps
  const rows = deps.rows.relationships
  return {
    id: 'relationship-types',
    title: 'Relationship types',
    description:
      'Keep them few and directional — a specific type is queryable, "related_to" is not.',
    intro: (
      <Note tone="neutral">
        Description: what the relationship MEANS — the lever for telling two similarly-shaped edge
        types apart when their names and endpoints alone are not enough.
      </Note>
    ),
    body: (onDirtyChange) => (
      <EditableRows<TypeRow>
        label="Relationship types"
        rows={rows}
        rowKey={(row) => row.key}
        rowLabel={(row) => row.key}
        columns={[
          {
            id: 'name',
            header: 'Relationship',
            kind: 'text',
            placeholder: 'relationship name',
            validate: requiredUniqueName,
          },
          {
            id: 'description',
            header: 'Description',
            kind: 'text',
            placeholder: 'what this relationship means',
          },
          { id: 'src', header: 'Source type', kind: 'text', placeholder: 'src type' },
          { id: 'dst', header: 'Target type', kind: 'text', placeholder: 'dst type' },
          { id: 'evidence', header: 'Evidence required', kind: 'toggle' },
        ]}
        initial={(row) => ({
          name: row.key,
          description: String(row.def.description ?? ''),
          src: String(row.def.src ?? ''),
          dst: String(row.def.dst ?? ''),
          evidence: row.def.evidence_required === false ? 'false' : 'true',
        })}
        add={{
          label: '+ Add relationship type',
          create: (entries) => ({
            key: uniqueKey(
              'new_relationship',
              new Set(entries.map((entry) => cell(entry.values, 'name'))),
            ),
            def: { src: '', dst: '', evidence_required: true },
          }),
        }}
        removable
        empty="No relationship types yet."
        submitLabel="Save relationship types"
        busyLabel="Saving…"
        onDirtyChange={onDirtyChange}
        onSubmit={async (entries) => {
          const next: TypeDefs = {}
          for (const { row, values } of entries) {
            next[cell(values, 'name').trim()] = {
              ...row.def,
              description: cell(values, 'description').trim(),
              src: cell(values, 'src').trim(),
              dst: cell(values, 'dst').trim(),
              evidence_required: cell(values, 'evidence') !== 'false',
            }
          }
          await client.update(draft.id, { edge_types: next })
          await deps.edited()
        }}
      />
    ),
  }
}

function fileChoices(
  deps: SectionDeps,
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

function filePlaceholder(deps: SectionDeps, collectionId: string): string {
  if (!collectionId) return 'Pick a collection first'
  const files = deps.files.get(collectionId)
  if (!files) return 'Loading files…'
  return files.files.length === 0 ? 'No files in this collection' : 'Pick a document'
}

function sampleSection(deps: SectionDeps): FormPageSection {
  const { client, draft, collections } = deps
  const sample = documentSample(draft)
  const rows = deps.rows.sample
  const collectionName = (id: string) =>
    collections?.find((collection) => collection.id === id)?.name ?? id
  const fileName = (collectionId: string, fileId: string) =>
    fileChoices(deps, sample, collectionId).find((choice) => choice.value === fileId)?.label ??
    fileId
  return {
    id: 'document-sample',
    title: 'Document sample',
    description:
      'Five to ten real documents, chosen to be different from each other — never author from memory of what they "probably" contain.',
    intro: collections === null ? <Note tone="warn">Could not load collections</Note> : undefined,
    body: (onDirtyChange) => (
      <EditableRows<SampleRow>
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
          create: (entries) => ({
            key: uniqueKey('new_document', new Set(entries.map((entry) => entry.row.key))),
            collection_id: '',
            file_id: '',
            name: 'New document',
          }),
        }}
        removable
        empty="No documents picked yet."
        submitLabel="Save document sample"
        busyLabel="Saving…"
        onDirtyChange={onDirtyChange}
        onSubmit={async (entries) => {
          const next = entries.map(({ values }) => ({
            collection_id: cell(values, 'collection'),
            file_id: cell(values, 'file'),
            name: `${collectionName(cell(values, 'collection'))} / ${fileName(cell(values, 'collection'), cell(values, 'file'))}`,
          }))
          await client.update(draft.id, { document_sample: next })
          await deps.edited()
        }}
      />
    ),
  }
}

function extractedFacts(result: DryRun): Fact[] {
  const quoted = (quote?: string | null) => (quote ? `“${quote}”` : '—')
  return [
    ...result.facts.map((fact, index) => ({
      key: `fact-${index}`,
      label: fact.type,
      value: quoted(fact.quote),
    })),
    ...result.edges.map((edge, index) => ({
      key: `edge-${index}`,
      label:
        edge.src_type || edge.dst_type
          ? `${edge.type} (${edge.src_type ?? '?'} → ${edge.dst_type ?? '?'})`
          : edge.type,
      value: quoted(edge.quote),
    })),
  ]
}

function notCaptured(result: DryRun): Fact[] {
  return result.not_captured.map((item, index) => ({
    key: `missed-${index}`,
    label: item.reason || 'Not captured',
    value: item.sentence,
    tone: 'warn' as const,
  }))
}

function dryRunSection(deps: SectionDeps): FormPageSection {
  const { client, draft, dryRun } = deps
  const sample = documentSample(draft)
  const fields: FormField[] = [
    {
      kind: 'select',
      name: 'document',
      label: 'Document',
      options: [
        { value: '', label: 'Pick a document from the sample above' },
        ...sample.map((entry, index) => ({ value: String(index), label: entry.name })),
      ],
    },
  ]
  if (dryRun) {
    const facts = extractedFacts(dryRun)
    const missed = notCaptured(dryRun)
    fields.push(
      {
        kind: 'readonly',
        name: 'facts',
        label: 'Facts & edges',
        value: facts.length ? <FactList facts={facts} /> : 'Nothing extracted.',
      },
      {
        kind: 'readonly',
        name: 'not-captured',
        label: 'Not captured',
        value: missed.length ? (
          <FactList facts={missed} />
        ) : (
          'Everything the model saw had a home in the ontology.'
        ),
      },
    )
  }
  return {
    id: 'dry-run',
    title: 'Dry-run output',
    description:
      'Run the saved types against ONE document from the sample above. The not-captured block is the valuable half.',
    fields,
    values: { document: '' },
    submitLabel: 'Run dry-run',
    onSubmit: async (values) => {
      const entry = sample[Number(values.document)]
      if (values.document === '' || !entry) {
        throw new Error('Pick a document from the sample above')
      }
      try {
        deps.ranDryRun(await client.dryRun(draft, entry))
      } catch (error) {
        throw new Error(errorDetail(error, 'Dry-run failed'), { cause: error })
      }
    },
  }
}

function freezeSection(deps: SectionDeps): FormPageSection {
  const { draft } = deps
  const sample = documentSample(draft)
  const scoped = [...new Set(sample.map((entry) => entry.collection_id))].reduce(
    (sum, id) => sum + (deps.files.get(id)?.total ?? 0),
    0,
  )
  const cost = formatNumber(scoped * COST_PER_DOCUMENT, { digits: 2, fixed: true })
  return {
    id: 'freeze-summary',
    title: 'Freeze summary',
    description:
      'Before the first full run: every type appears in a real question, every type has a stated evidence source, the cost is known.',
    body: () => (
      <>
        <FactStrip
          label="Freeze summary"
          facts={[
            { label: 'Entity types', value: Object.keys(nodeTypes(draft)).length },
            { label: 'Relationship types', value: Object.keys(edgeTypes(draft)).length },
            { label: 'Sample documents', value: sample.length },
            { label: 'Documents in scope', value: scoped },
          ]}
        />
        <Note tone="neutral">
          Attribute = free — picked up on the next document processed, nothing is re-read. New type
          = re-extraction over {scoped} document(s) in the sample's collections ≈ ${cost}{' '}
          (placeholder estimate — ${formatNumber(COST_PER_DOCUMENT, { digits: 2, fixed: true })}
          /document, not tied to actual LLM pricing).
        </Note>
      </>
    ),
  }
}

export function ontologySections(deps: SectionDeps): FormPageSection[] {
  return [
    ontologySection(deps),
    sourceSection(deps),
    entitySection(deps),
    relationshipSection(deps),
    sampleSection(deps),
    dryRunSection(deps),
    freezeSection(deps),
  ]
}

export function SaveToSemanticLayerButton({ onSave }: { onSave: () => Promise<unknown> }) {
  const [pending, setPending] = useState(false)
  return (
    <Button
      disabled={pending}
      onClick={async () => {
        setPending(true)
        try {
          await onSave()
        } finally {
          setPending(false)
        }
      }}
    >
      {pending ? 'Saving…' : 'Save to semantic layer'}
    </Button>
  )
}

export function draftStatus(draft: Draft, pending: PendingState): PageHeaderStatus {
  if (pending === 'imported') {
    return { label: 'Imported — press Save to publish', tone: 'needs-you' }
  }
  if (pending === 'edited') {
    return { label: 'Draft edited — press Save to publish', tone: 'needs-you' }
  }
  return draft.saved_model_slug
    ? { label: `Saved as "${draft.saved_model_slug}"`, tone: 'ready' }
    : { label: 'Draft — not saved yet', tone: 'draft' }
}

export const GRAPH_OFF_MESSAGE =
  'The ontology builder is part of the fact-graph feature, which is off on this instance (graph.enabled). Ask an admin to enable it in instance.yaml or via AGNES_GRAPH_ENABLED=1.'

export function failureMessage(error: unknown): {
  blocked: boolean
  database: boolean
  message: string
} {
  if (error instanceof ApiError && error.status === 404) {
    return {
      blocked: true,
      database: false,
      message: GRAPH_OFF_MESSAGE,
    }
  }
  if (error instanceof ApiError && error.status === 501) {
    return {
      blocked: true,
      database: true,
      message:
        'The ontology builder needs the Postgres app-state backend to save a working draft (this instance is still on DuckDB). See Database to migrate.',
    }
  }
  return {
    blocked: false,
    database: false,
    message: errorDetail(error, 'Failed to load the ontology builder'),
  }
}

export { errorDetail }
