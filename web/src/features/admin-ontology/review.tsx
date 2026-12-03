import { Button, Checkbox, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useId, useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  ChoiceList,
  CollapsibleList,
  ConfirmAction,
  DialogShell,
  ListSearch,
  Note,
  StateView,
  StatusMark,
} from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { pluralize } from '../../patterns/pluralize'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { toast } from '../../patterns/toast'
import { edgeTypes, nodeTypes, type Draft, type DraftUpdate, type Suggestion } from './api'
import type { StepDeps } from './deps'
import {
  ACCEPTED_KEY,
  allowedValues,
  attributeConflicts,
  attributeSummary,
  exampleOf,
  formOf,
  isAccepted,
  mergeTypes,
  saveType,
  specOf,
  synonymsOf,
  typeDescription,
  type TypeForm,
  type TypeKind,
  type Types,
} from './model'
import { StepButton } from './StepButton'
import { TextRows } from './TextRows'
import { reported } from './useDraftWriter'

const KIND_WORD: Record<TypeKind, string> = {
  entity: 'entity type',
  relationship: 'relationship type',
}

function typesOf(draft: Draft): Types {
  return { nodes: nodeTypes(draft), edges: edgeTypes(draft) }
}

function changed(types: Types): DraftUpdate {
  return { node_types: types.nodes, edge_types: types.edges, dry_run_results: {} }
}

function applyChange(deps: StepDeps, change: (types: Types) => Types) {
  return reported(deps.write((draft) => changed(change(typesOf(draft)))))
}

function TypeDialog({
  deps,
  kind,
  name,
  onClose,
  onSaved,
}: {
  deps: StepDeps
  kind: TypeKind
  name: string | null
  onClose: () => void
  onSaved?: () => void
}) {
  const id = useId()
  const defs = kind === 'entity' ? nodeTypes(deps.draft) : edgeTypes(deps.draft)
  const previous = name === null ? {} : (defs[name] ?? {})
  const [initial] = useState(() => formOf(name ?? '', previous))
  const [form, setForm] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const [nameError, setNameError] = useState<string>()
  const set = (patch: Partial<TypeForm>) => {
    if (patch.name !== undefined) setNameError(undefined)
    setForm((current) => ({ ...current, ...patch }))
  }

  const submit = async () => {
    const next = form.name.trim()
    if (!next) {
      setNameError('Enter a name.')
      return
    }
    if (next !== name && Object.hasOwn(defs, next)) {
      setNameError(`Another ${KIND_WORD[kind]} is already called "${next}". Use Merge instead.`)
      return
    }
    setBusy(true)
    setError(undefined)
    try {
      await deps.write((draft) => {
        const types = typesOf(draft)
        const current = (kind === 'entity' ? types.nodes : types.edges)[name ?? ''] ?? previous
        const opened = name === null ? null : initial
        const spec = specOf(kind, form, opened, current)
        const update = changed(saveType(types, kind, name, next, spec))
        if (name === null || name === next) return update
        const renames = { [next]: name }
        return kind === 'entity'
          ? { ...update, node_type_renames: renames }
          : { ...update, edge_type_renames: renames }
      })
      onSaved?.()
      onClose()
    } catch (failure) {
      setError(humanError(failure))
      setBusy(false)
    }
  }

  const text = (
    key: 'name' | 'attributes' | 'synonyms' | 'src' | 'dst',
    label: string,
    problem?: string,
  ) => (
    <FormGroup state={problem ? 'error' : 'default'}>
      <Label htmlFor={`${id}-${key}`}>{label}</Label>
      <TextInput
        id={`${id}-${key}`}
        value={form[key]}
        onValueChange={(value: string) => set({ [key]: value })}
      />
      {problem && <FormGroup.Error role="alert">{problem}</FormGroup.Error>}
    </FormGroup>
  )

  return (
    <DialogShell
      open
      size="large"
      title={name === null ? `Add ${KIND_WORD[kind]}` : `Edit ${name}`}
      onDismiss={onClose}
      dirty={JSON.stringify(form) !== JSON.stringify(initial)}
      error={error}
      initialFocusId={`${id}-name`}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" variant="primary" disabled={busy} onClick={() => void submit()}>
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      {text('name', 'Name', nameError)}
      <FormGroup>
        <Label htmlFor={`${id}-description`}>
          {kind === 'entity'
            ? 'Description in plain words'
            : 'What it means, so it differs from similar relationship types'}
        </Label>
        <Textarea
          id={`${id}-description`}
          value={form.description}
          onChange={(event) => set({ description: event.target.value })}
        />
      </FormGroup>
      {text('attributes', 'What we store about it (name:type, separated by commas)')}
      {kind === 'entity' ? (
        text('synonyms', 'Also called (separated by commas)')
      ) : (
        <>
          {text('src', 'From entity type')}
          {text('dst', 'To entity type')}
          <Checkbox
            checked={form.evidence}
            onCheckedChange={(on) => set({ evidence: on === true })}
          >
            A quote from the document is required as evidence
          </Checkbox>
        </>
      )}
    </DialogShell>
  )
}

function MergeDialog({
  deps,
  kind,
  name,
  others,
  onClose,
}: {
  deps: StepDeps
  kind: TypeKind
  name: string
  others: string[]
  onClose: () => void
}) {
  const [into, setInto] = useState('')
  const [busy, setBusy] = useState(false)
  const conflicts = into ? attributeConflicts(typesOf(deps.draft), kind, name, into) : []
  const merge = async () => {
    setBusy(true)
    const done = await applyChange(deps, (types) => mergeTypes(types, kind, name, into))
    if (done) onClose()
    else setBusy(false)
  }
  return (
    <ConfirmAction
      open
      title={`Merge ${name} into another ${KIND_WORD[kind]}`}
      body={
        kind === 'entity'
          ? `${name} disappears. Its attributes and other names move to the type you pick, ${name} becomes one of that type’s other names, and relationship types point there instead.`
          : `${name} disappears and its attributes move to the type you pick, which keeps its own endpoints and description.`
      }
      confirmLabel="Merge"
      busy={busy}
      confirmDisabled={!into}
      confirmDisabledReason="Pick the type to merge into"
      onCancel={onClose}
      onConfirm={() => void merge()}
    >
      <ChoiceList
        label="Merge into"
        items={others.map((other) => ({ value: other, title: other, searchText: other }))}
        value={into}
        onChange={setInto}
      />
      {conflicts.length > 0 && (
        <Note tone="warn">
          Both types define {pluralize(conflicts.length, 'attribute')} differently. Merging keeps
          the definition of {into} and loses the one of {name}.
        </Note>
      )}
      {conflicts.length > 0 && (
        <TextRows
          label="Attributes defined differently"
          rows={conflicts.map((conflict) => ({
            key: conflict.name,
            title: conflict.name,
            body: `Kept from ${into}: ${conflict.kept}. Lost from ${name}: ${conflict.lost}.`,
          }))}
        />
      )}
    </ConfirmAction>
  )
}

function typeRows(kind: TypeKind, spec: Record<string, unknown>) {
  const example = exampleOf(spec)
  const values = allowedValues(spec)
  return [
    { label: 'In plain words', value: typeDescription(spec) || 'No description yet.' },
    {
      label: 'Example from your documents',
      value: example ? `“${example.quote}” (${example.document})` : 'None recorded.',
    },
    ...(kind === 'relationship'
      ? [
          { label: 'Connects', value: `${String(spec.src || '?')} → ${String(spec.dst || '?')}` },
          {
            label: 'Quote required as evidence',
            value: spec.evidence_required === false ? 'No' : 'Yes',
          },
        ]
      : [{ label: 'Also called', value: synonymsOf(spec).join(', ') || 'No other names.' }]),
    {
      label: 'What we store about it',
      value: attributeSummary(spec) || 'Nothing beyond its name.',
    },
    ...(values.length ? [{ label: 'Allowed values', value: values.join('; ') }] : []),
  ]
}

async function undo(deps: StepDeps, operationId: string) {
  try {
    const draft = await deps.write(() => ({ undo_drop: operationId }))
    const reasons = Object.entries(draft.skipped_relationships ?? {}).map(([name, missing]) =>
      missing.length
        ? `${name}, because ${missing.join(' and ')} no longer exists`
        : `${name}, because its name is in use`,
    )
    if (reasons.length) toast(`Not restored: ${reasons.join('; ')}.`, 'warning')
  } catch (failure) {
    toast(humanError(failure), 'error')
  }
}

function TypeCard({ deps, kind, name }: { deps: StepDeps; kind: TypeKind; name: string }) {
  const [dialog, setDialog] = useState<'edit' | 'merge' | null>(null)
  const defs = kind === 'entity' ? nodeTypes(deps.draft) : edgeTypes(deps.draft)
  const spec = defs[name] ?? {}
  const others = Object.keys(defs).filter((other) => other !== name)
  const accepted = isAccepted(spec)

  const setAccepted = () =>
    reported(
      deps.write((draft) => {
        const types = typesOf(draft)
        const current = (kind === 'entity' ? types.nodes : types.edges)[name] ?? {}
        const next = saveType(types, kind, name, name, { ...current, [ACCEPTED_KEY]: !accepted })
        return kind === 'entity' ? { node_types: next.nodes } : { edge_types: next.edges }
      }),
    )

  const drop = async () => {
    const operationId = crypto.randomUUID()
    let dependants = 0
    try {
      const draft = await deps.write(() => ({
        drop_type: { operation_id: operationId, kind, name },
      }))
      if (kind === 'entity') dependants = draft.dropped_relationships ?? 0
    } catch (failure) {
      toast(humanError(failure), 'error')
      return
    }
    toast(
      dependants
        ? `Dropped ${name} and ${pluralize(dependants, 'relationship type')} that used it`
        : `Dropped ${name}`,
      'success',
      {
        action: {
          label: 'Undo',
          onClick: () => void undo(deps, operationId),
        },
      },
    )
  }

  return (
    <>
      <TextRows
        label={`About ${name}`}
        rows={typeRows(kind, spec).map((row) => ({
          key: row.label,
          title: row.label,
          body: row.value,
        }))}
      />
      <div className="tw:flex tw:flex-wrap tw:justify-end tw:gap-2">
        <Button
          type="button"
          variant="danger"
          aria-label={`Drop ${name}`}
          onClick={() => void drop()}
        >
          Drop
        </Button>
        <Button
          type="button"
          variant="secondary"
          aria-label={`Merge ${name}`}
          disabled={others.length === 0}
          disabledReason={
            others.length === 0 ? `There is no other ${KIND_WORD[kind]} to merge into` : undefined
          }
          onClick={() => setDialog('merge')}
        >
          Merge
        </Button>
        <Button
          type="button"
          variant="secondary"
          aria-label={`Rename or edit ${name}`}
          onClick={() => setDialog('edit')}
        >
          Rename or edit
        </Button>
        <Button
          type="button"
          variant="secondary"
          aria-label={accepted ? `Mark to review: ${name}` : `Accept ${name}`}
          onClick={() => void setAccepted()}
        >
          {accepted ? 'Mark to review' : 'Accept'}
        </Button>
      </div>
      {dialog === 'edit' && (
        <TypeDialog deps={deps} kind={kind} name={name} onClose={() => setDialog(null)} />
      )}
      {dialog === 'merge' && (
        <MergeDialog
          deps={deps}
          kind={kind}
          name={name}
          others={others}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  )
}

function AddTypes({ deps, onAdded }: { deps: StepDeps; onAdded: () => void }) {
  const [adding, setAdding] = useState<TypeKind | null>(null)
  return (
    <>
      <div className="tw:flex tw:flex-wrap tw:justify-end tw:gap-2">
        <Button type="button" variant="secondary" onClick={() => setAdding('entity')}>
          + Add entity type
        </Button>
        <Button type="button" variant="secondary" onClick={() => setAdding('relationship')}>
          + Add relationship type
        </Button>
      </div>
      {adding && (
        <TypeDialog
          deps={deps}
          kind={adding}
          name={null}
          onSaved={onAdded}
          onClose={() => setAdding(null)}
        />
      )}
    </>
  )
}

function suggestionText(suggestion: Suggestion): string {
  const spec = suggestion.spec as Record<string, unknown>
  const example = exampleOf(spec)
  return [
    typeDescription(spec),
    suggestion.kind === 'relationship'
      ? `Connects ${String(spec.src || '?')} → ${String(spec.dst || '?')}.`
      : synonymsOf(spec).length
        ? `Also called ${synonymsOf(spec).join(', ')}.`
        : '',
    example ? `“${example.quote}” (${example.document})` : '',
  ]
    .filter(Boolean)
    .join(' ')
}

function rowSummary(name: string, text: string, status?: ReactNode) {
  return (
    <span title={text ? `${name} · ${text}` : name}>
      {name} {status} <small className="tw:text-muted-foreground">{text}</small>
    </span>
  )
}

function SuggestionList({ deps, search }: { deps: StepDeps; search: TypeSearch }) {
  const [busy, setBusy] = useState<string | null>(null)
  const [dismissing, setDismissing] = useState<Suggestion | null>(null)
  const decide = async (suggestion: Suggestion, accept: boolean) => {
    setBusy(suggestion.id)
    const send = accept ? deps.client.acceptSuggestion : deps.client.dismissSuggestion
    try {
      await deps.adopt(await send(deps.draft.id, suggestion.id))
      toast(accept ? `Added ${suggestion.name}` : `Dismissed ${suggestion.name}`, 'success')
    } catch (failure) {
      toast(humanError(failure), 'error')
      if (failure instanceof ApiError && failure.status === 409) {
        await reported(deps.client.getDraft(deps.draft.id).then(deps.adopt))
      }
    } finally {
      setBusy(null)
      setDismissing(null)
    }
  }
  const all = deps.draft.suggestions ?? []
  const shown = all.filter((suggestion) =>
    matchesAllTerms(
      [suggestion.name, KIND_WORD[suggestion.kind], suggestionText(suggestion)],
      search.term,
    ),
  )
  const list = (
    <CollapsibleList
      label="Suggested types"
      initialCount={shown.length}
      items={shown.map((suggestion) => ({
        id: suggestion.id,
        summary: rowSummary(
          suggestion.name,
          [KIND_WORD[suggestion.kind], typeDescription(suggestion.spec)]
            .filter(Boolean)
            .join(' · '),
        ),
        detail: <p>{suggestionText(suggestion)}</p>,
        action: (
          <>
            <Button
              type="button"
              variant="secondary"
              size="small"
              aria-label={`Dismiss ${suggestion.name}`}
              disabled={busy !== null}
              disabledReason={busy !== null ? 'Saving your last choice' : undefined}
              onClick={() => setDismissing(suggestion)}
            >
              Dismiss
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="small"
              aria-label={`Add ${suggestion.name}`}
              disabled={busy !== null}
              disabledReason={busy !== null ? 'Saving your last choice' : undefined}
              onClick={() => void decide(suggestion, true)}
            >
              Add
            </Button>
          </>
        ),
      }))}
    />
  )
  return (
    <>
      {(all.length > QUICK_FILTER_THRESHOLD || search.term.trim()) && (
        <ListSearch
          count={all.length}
          noun={{ one: 'suggestion', other: 'suggestions' }}
          value={search.term}
          onChange={search.setTerm}
        />
      )}
      {shown.length === 0 ? (
        <StateView
          state="nothing_found"
          message="No suggested type matches. Clear the search to see every one."
          action={
            <StepButton kind="secondary" label="Clear search" onClick={() => search.setTerm('')} />
          }
        />
      ) : (
        list
      )}
      {dismissing && (
        <ConfirmAction
          open
          title={`Dismiss ${dismissing.name}`}
          body={`${dismissing.name} is removed from this list and its name is not suggested again. You can still add a type with this name by hand.`}
          confirmLabel="Dismiss"
          busy={busy !== null}
          onCancel={() => setDismissing(null)}
          onConfirm={() => void decide(dismissing, false)}
        />
      )}
    </>
  )
}

function suggestionSections(deps: StepDeps, search: TypeSearch): FormPageSection[] {
  if (!deps.draft.suggestions?.length) return []
  return [
    {
      id: 'review-suggestions',
      title: 'Suggested types',
      description:
        'Types the ontology does not have yet, found in your documents. Add the ones you want and edit them below. A dismissed type is not suggested again.',
      body: () => <SuggestionList deps={deps} search={search} />,
    },
  ]
}

export function unreviewedCount(draft: Draft): number {
  return [...Object.values(nodeTypes(draft)), ...Object.values(edgeTypes(draft))].filter(
    (spec) => !isAccepted(spec ?? {}),
  ).length
}

export interface TypeSearch {
  term: string
  setTerm: (term: string) => void
}

export function reviewSections(
  deps: StepDeps,
  search: TypeSearch,
  suggestionSearch: TypeSearch,
): FormPageSection[] {
  const entities = Object.entries(nodeTypes(deps.draft))
  const relationships = Object.entries(edgeTypes(deps.draft))
  const total = entities.length + relationships.length
  const matches = ([name, spec]: [string, Record<string, unknown>]) =>
    matchesAllTerms([name, typeDescription(spec ?? {}), ...synonymsOf(spec ?? {})], search.term)
  const shownEntities = entities.filter(matches)
  const shownRelationships = relationships.filter(matches)
  const nothingFound = total > 0 && shownEntities.length + shownRelationships.length === 0
  const row =
    (kind: TypeKind, group: string) =>
    ([name, spec]: [string, Record<string, unknown>]) => ({
      id: `type-${kind}-${name}`,
      group,
      summary: rowSummary(
        name,
        typeDescription(spec ?? {}),
        isAccepted(spec ?? {}) ? undefined : <StatusMark tone="needs-you" label="To review" />,
      ),
      detail: <TypeCard deps={deps} kind={kind} name={name} />,
    })
  const rows = [
    ...shownEntities.map(row('entity', 'Entity types')),
    ...shownRelationships.map(row('relationship', 'Relationship types')),
  ]
  return [
    ...suggestionSections(deps, suggestionSearch),
    {
      id: 'review-types',
      title: '4. Review: keep only what your questions need',
      description:
        'Accept, rename, merge or drop each type. Every change is saved to the draft at once and costs nothing. An attribute is a value stored about a thing; allowed values are the only answers it takes. Keep relationship types few and specific.',
      body: () => (
        <>
          <p>
            {pluralize(entities.length, 'entity type')},{' '}
            {pluralize(relationships.length, 'relationship type')}, {unreviewedCount(deps.draft)}{' '}
            still to review.
          </p>
          <AddTypes deps={deps} onAdded={() => search.setTerm('')} />
          {(total > QUICK_FILTER_THRESHOLD || search.term.trim()) && (
            <ListSearch
              count={total}
              noun={{ one: 'type', other: 'types' }}
              value={search.term}
              onChange={search.setTerm}
            />
          )}
          {nothingFound && (
            <StateView
              state="nothing_found"
              message="No type matches. Clear the search to see every type."
              action={
                <StepButton
                  kind="secondary"
                  label="Clear search"
                  onClick={() => search.setTerm('')}
                />
              }
            />
          )}
          {rows.length > 0 && (
            <CollapsibleList label="Types" initialCount={rows.length} items={rows} />
          )}
        </>
      ),
    },
  ]
}
