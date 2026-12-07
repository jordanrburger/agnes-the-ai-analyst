import {
  Badge,
  Button,
  Card,
  Checkbox,
  FormGroup,
  Label,
  Textarea,
  TextInput,
} from '@keboola/design'
import { useId, useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  ChoiceList,
  CollapsibleList,
  ConfirmAction,
  DialogShell,
  ListSearch,
  LoadMore,
  Note,
  OverflowMenu,
  StateView,
  ViewTabs,
} from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { GroupHeading } from '../../patterns/GroupHeading'
import { ReadMore } from '../../patterns/ReadMore'
import { formatNumber } from '../../patterns/numberFormat'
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
import { SourceRef } from './SourceRef'
import { StepButton } from './StepButton'
import { TextRows } from './TextRows'
import { reported } from './useDraftWriter'

const PAGE = 3

const KIND_WORD: Record<TypeKind, string> = {
  entity: 'entity type',
  relationship: 'relationship type',
}

const KIND_BADGE = {
  entity: { color: 'blue-inverse', word: 'Entity type' },
  relationship: { color: 'purple-inverse', word: 'Relationship type' },
} as const

const EXAMPLE_LABEL = 'Example from your documents'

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
      label: EXAMPLE_LABEL,
      value: example ? `“${example.quote}”` : 'No example quote.',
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

function useTypeActions(deps: StepDeps, kind: TypeKind, name: string) {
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

  const dialogs = (
    <>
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
  const noMerge =
    others.length === 0 ? `There is no other ${KIND_WORD[kind]} to merge into` : undefined
  return { spec, accepted, setAccepted, drop, setDialog, noMerge, dialogs }
}

function TypeDetail({ deps, kind, name }: { deps: StepDeps; kind: TypeKind; name: string }) {
  const { spec, accepted, setAccepted, drop, setDialog, noMerge, dialogs } = useTypeActions(
    deps,
    kind,
    name,
  )
  const example = exampleOf(spec)
  return (
    <>
      <TextRows
        label={`About ${name}`}
        rows={typeRows(kind, spec).map((row) => ({
          key: row.label,
          title: row.label,
          body:
            row.label === EXAMPLE_LABEL && example ? (
              <>
                {row.value}
                <SourceRef draft={deps.draft} example={example} />
              </>
            ) : (
              row.value
            ),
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
          disabled={noMerge !== undefined}
          disabledReason={noMerge}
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
      {dialogs}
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

function rowSummary(name: string, text: string) {
  return (
    <span title={text ? `${name} · ${text}` : name}>
      {name} <small className="tw:text-muted-foreground">{text}</small>
    </span>
  )
}

function specLines(kind: TypeKind, spec: Record<string, unknown>) {
  const shown = new Set([
    ...(spec.evidence_required === false ? ['Quote required as evidence'] : []),
    ...(synonymsOf(spec).length ? ['Also called'] : []),
    ...(attributeSummary(spec) ? ['What we store about it'] : []),
    ...(allowedValues(spec).length ? ['Allowed values'] : []),
  ])
  return typeRows(kind, spec).filter((row) => shown.has(row.label))
}

function QueueCard({
  draft,
  name,
  kind,
  spec,
  actions,
}: {
  draft: Draft
  name: string
  kind: TypeKind
  spec: Record<string, unknown>
  actions: ReactNode
}) {
  const example = exampleOf(spec)
  return (
    <Card bordered padding="small">
      <div className="tw:flex tw:h-full tw:min-w-0 tw:flex-col tw:gap-2">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
          <p className="tw:m-0 tw:min-w-0 tw:break-words tw:text-sm tw:font-semibold">{name}</p>
          <Badge variant="pill" color={KIND_BADGE[kind].color}>
            {KIND_BADGE[kind].word}
          </Badge>
        </div>
        {kind === 'relationship' && (
          <p className="tw:m-0 tw:break-words tw:text-sm tw:font-medium">
            {String(spec.src || 'not set')} → {String(spec.dst || 'not set')}
          </p>
        )}
        <ReadMore lines={2}>
          <p className="tw:m-0 tw:break-words tw:text-sm">
            {typeDescription(spec) || 'No description yet.'}
          </p>
          {specLines(kind, spec).map((row) => (
            <p key={row.label} className="tw:m-0 tw:break-words tw:text-sm">
              <span className="tw:text-muted-foreground">{row.label}:</span> {row.value}
            </p>
          ))}
        </ReadMore>
        {example ? (
          <figure className="tw:m-0 tw:flex tw:min-w-0 tw:flex-col tw:gap-1 tw:rounded-md tw:bg-muted tw:p-2">
            <ReadMore lines={3}>
              <blockquote className="tw:m-0 tw:break-words tw:text-sm tw:italic">
                “{example.quote}”
              </blockquote>
            </ReadMore>
            <figcaption>
              <SourceRef draft={draft} example={example} />
            </figcaption>
          </figure>
        ) : (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No example quote.</p>
        )}
        <div className="tw:mt-auto tw:flex tw:flex-wrap tw:items-center tw:justify-end tw:gap-2">
          {actions}
        </div>
      </div>
    </Card>
  )
}

function ReviewCard({ deps, kind, name }: { deps: StepDeps; kind: TypeKind; name: string }) {
  const { spec, setAccepted, drop, setDialog, noMerge, dialogs } = useTypeActions(deps, kind, name)
  return (
    <>
      <QueueCard
        draft={deps.draft}
        name={name}
        kind={kind}
        spec={spec}
        actions={
          <>
            <OverflowMenu
              label={`More actions for ${name}`}
              items={[
                { label: 'Rename or edit', onSelect: () => setDialog('edit') },
                {
                  label: 'Merge',
                  disabled: noMerge !== undefined,
                  disabledReason: noMerge,
                  onSelect: () => setDialog('merge'),
                },
                { label: 'Drop', danger: true, onSelect: () => void drop() },
              ]}
            />
            <Button
              type="button"
              variant="secondary"
              size="small"
              aria-label={`Accept ${name}`}
              onClick={() => void setAccepted()}
            >
              Accept
            </Button>
          </>
        }
      />
      {dialogs}
    </>
  )
}

function SuggestionCards({ deps, shown }: { deps: StepDeps; shown: Suggestion[] }) {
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
  return (
    <>
      <CardGrid label="Suggested types">
        {shown.map((suggestion) => (
          <QueueCard
            key={suggestion.id}
            draft={deps.draft}
            name={suggestion.name}
            kind={suggestion.kind}
            spec={suggestion.spec}
            actions={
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
            }
          />
        ))}
      </CardGrid>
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

function CardGrid({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      role="group"
      aria-label={label}
      className="tw:grid tw:gap-3 tw:md:grid-cols-2 tw:lg:grid-cols-3"
    >
      {children}
    </div>
  )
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

type Entry = { kind: TypeKind; name: string; spec: Record<string, unknown> }

type QueueView = 'suggested' | 'review' | 'done'

const EMPTY_VIEW: Record<QueueView, string> = {
  suggested: 'No suggested types are waiting. New ones appear after documents are imported.',
  review: 'Nothing left to review. Continue to Test.',
  done: 'Nothing is done yet. Accept a type to move it here.',
}

function ReviewQueue({
  deps,
  view,
  search,
}: {
  deps: StepDeps
  view: TypeSearch
  search: TypeSearch
}) {
  const types: Entry[] = [
    ...Object.entries(nodeTypes(deps.draft)).map(([name, spec]): Entry => ({
      kind: 'entity',
      name,
      spec: spec ?? {},
    })),
    ...Object.entries(edgeTypes(deps.draft)).map(([name, spec]): Entry => ({
      kind: 'relationship',
      name,
      spec: spec ?? {},
    })),
  ]
  const suggestions = deps.draft.suggestions ?? []
  const waiting = types.filter((type) => !isAccepted(type.spec))
  const done = types.filter((type) => isAccepted(type.spec))
  const views: { id: QueueView; label: string; count: number }[] = [
    { id: 'suggested', label: 'Suggested', count: suggestions.length },
    { id: 'review', label: 'To review', count: waiting.length },
    { id: 'done', label: 'Done', count: done.length },
  ]
  const current =
    views.find((entry) => entry.id === view.term)?.id ??
    (suggestions.length ? 'suggested' : 'review')
  const key = `${current}|${search.term}`
  const [page, setPage] = useState({ key, limit: PAGE })
  const limit = page.key === key ? page.limit : PAGE

  const matches = ({ kind, name, spec }: Entry) => {
    const example = exampleOf(spec)
    return matchesAllTerms(
      [
        name,
        KIND_WORD[kind],
        typeDescription(spec),
        ...synonymsOf(spec),
        String(spec.src || ''),
        String(spec.dst || ''),
        example?.quote ?? '',
        example?.document ?? '',
      ],
      search.term,
    )
  }
  const shownSuggestions = suggestions.filter(matches)
  const shownWaiting = waiting.filter(matches)
  const shownDone = done.filter(matches)
  const total = types.length + suggestions.length
  const found = { suggested: shownSuggestions, review: shownWaiting, done: shownDone }[current]
  const left = current === 'done' ? 0 : Math.max(found.length - limit, 0)
  const nothingFound = search.term.trim() !== '' && found.length === 0

  const doneList = (initialCount: number) => (
    <CollapsibleList
      search={{ elsewhere: 'The search above the tabs filters every type in Done.' }}
      label="Done"
      initialCount={initialCount}
      items={shownDone.map((type) => ({
        id: `${type.kind}-${type.name}`,
        summary: rowSummary(type.name, KIND_WORD[type.kind]),
        detail: <TypeDetail deps={deps} kind={type.kind} name={type.name} />,
      }))}
    />
  )

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <ViewTabs
        views={views.map((entry) => ({
          ...entry,
          href: `?step=review&review_view=${entry.id}`,
        }))}
        activeId={current}
        onSelect={view.setTerm}
      />
      <AddTypes deps={deps} onAdded={() => search.setTerm('')} />
      {(total > QUICK_FILTER_THRESHOLD || search.term.trim()) && (
        <ListSearch
          count={total}
          noun={{ one: 'type', other: 'types' }}
          value={search.term}
          onChange={search.setTerm}
        />
      )}
      {nothingFound ? (
        <StateView
          state="nothing_found"
          message="No type matches in this list. Clear the search to see every type."
          action={
            <StepButton kind="secondary" label="Clear search" onClick={() => search.setTerm('')} />
          }
        />
      ) : (
        found.length === 0 && <StateView state="empty" message={EMPTY_VIEW[current]} />
      )}
      {current === 'suggested' && (
        <SuggestionCards deps={deps} shown={shownSuggestions.slice(0, limit)} />
      )}
      {current === 'review' && (
        <CardGrid label="Types to review">
          {shownWaiting.slice(0, limit).map((type) => (
            <ReviewCard
              key={`${type.kind}-${type.name}`}
              deps={deps}
              kind={type.kind}
              name={type.name}
            />
          ))}
        </CardGrid>
      )}
      <LoadMore
        hasMore={left > 0}
        label={
          left > PAGE
            ? `Show next ${PAGE} of ${formatNumber(left)}`
            : `Show ${formatNumber(left)} more`
        }
        onLoad={() => setPage({ key, limit: limit + PAGE })}
      />
      {current === 'done'
        ? shownDone.length > 0 && doneList(shownDone.length)
        : shownDone.length > 0 && (
            <>
              <GroupHeading label="Done" count={shownDone.length} level="h3" />
              {doneList(5)}
            </>
          )}
    </div>
  )
}

export function reviewSections(
  deps: StepDeps,
  search: TypeSearch,
  view: TypeSearch,
): FormPageSection[] {
  return [
    {
      id: 'review-types',
      title: '4. Review: keep only what your questions need',
      description:
        'Accept, rename, merge or drop each type, and add or dismiss the suggested ones. Every change is saved to the draft at once and costs nothing. Keep relationship types few and specific.',
      body: () => <ReviewQueue deps={deps} view={view} search={search} />,
    },
  ]
}
