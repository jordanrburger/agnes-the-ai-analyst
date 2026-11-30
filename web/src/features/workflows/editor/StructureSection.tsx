import { Button } from '@keboola/design'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  EditableRows,
  OverflowMenu,
  SidePanelSection,
  type EditableRowEntry,
  type OverflowMenuItem,
} from '../../../patterns'
import type { FormField, FormSections, FormValues } from '../../../patterns/FormPage'
import { pluralize } from '../../../patterns/pluralize'
import { describeCondition } from '../conditions'
import type { DiagramModel } from '../diagram'
import { humanize, isObj, items, list, stepKind, str, type Obj } from '../present'
import type {
  ContractView,
  Definition,
  EditOp,
  EditOpResult,
  EditSlot,
  EditorCatalogue,
  EditorKind,
} from '../types'
import { callOf, type ConnectionToolChoices } from './connectionTools'
import { catalogueKind } from './fields'
import { MoveToDialog } from './MoveToDialog'
import { stepsOf, titleOf, type Titles } from './ops'
import type { PanelTarget } from './StepPanel'
import {
  applyWithUndo,
  CHECKING,
  freshBranchName,
  kindMenu,
  loopMode,
  dropSlots,
  moveTargets,
  placesOf,
  shapeKey,
  stepMenu,
  structurePending,
  within,
  type StructurePanel,
  type PickedTool,
} from './structure'
import type { WorkflowEditor } from './useWorkflowEditor'

export interface StructureEditor {
  ops: readonly EditOp[]
  preview: { ops: readonly EditOpResult[] } | null
  checking: boolean
  revision: number
  titles: Titles
  apply: (op: EditOp, group?: object) => void
  undo: () => void
}

type Limits = EditorKind['structure'][number]['limits']
type InsertMenu = (slot: EditSlot) => OverflowMenuItem[]

function useLatest<T>(value: T): () => T {
  const ref = useRef(value)
  ref.current = value
  return useCallback(() => ref.current, [])
}

function useStable<T>(key: string, build: () => T): T {
  const [state, setState] = useState(() => ({ key, value: build() }))
  if (state.key === key) return state.value
  const next = { key, value: build() }
  setState(next)
  return next.value
}

function conditionText(when: unknown): string {
  if (typeof when === 'boolean') return when ? 'Always' : 'Never'
  if (typeof when === 'string' && when.trim() !== '') return describeCondition(when).text
  return 'No condition yet'
}

interface CaseRow {
  index: number
  text: string
  steps: number
}

function DecisionStructure({
  name,
  body,
  limits,
  editor,
  insertMenu,
}: {
  name: string
  body: Obj
  limits: Limits
  editor: StructureEditor
  insertMenu: InsertMenu
}) {
  const current = useLatest(editor)
  const entries = list(body.switch)
  const found: CaseRow[] = entries.flatMap((entry, index) =>
    isObj(entry) && !('default' in entry)
      ? [{ index, text: conditionText(entry.when), steps: items(entry.do).length }]
      : [],
  )
  const rows = useStable(JSON.stringify(found), () => found)
  const fallback = entries.find((entry): entry is Obj => isObj(entry) && 'default' in entry)
  const otherwise =
    fallback && Array.isArray(fallback.default) ? items(fallback.default).map(([step]) => step) : []
  const locked = structurePending(editor)
  const min = limits?.min_items ?? 1
  const room = (limits?.max_items ?? 16) - (fallback ? 1 : 0)
  const title = titleOf(editor.titles, name)
  const removeCase = (row: CaseRow): OverflowMenuItem => {
    if (locked) return { label: 'Remove', danger: true, disabled: true, disabledReason: CHECKING }
    if (rows.length <= min)
      return {
        label: 'Remove',
        danger: true,
        disabled: true,
        disabledReason: `A decision needs at least ${pluralize(min, 'case')}.`,
      }
    const inner = row.steps > 0 ? ` and the ${pluralize(row.steps, 'step')} in it` : ''
    return {
      label: 'Remove',
      danger: true,
      onSelect: () =>
        applyWithUndo(
          current,
          [{ op: 'remove_case', step: name, index: row.index }],
          `Removed case ${row.index + 1} of “${title}”${inner}`,
        ),
    }
  }
  const named = otherwise.map((step) => `“${titleOf(editor.titles, step)}”`).join(', ')
  return (
    <>
      <SidePanelSection
        title="Cases"
        description="Checked in order; the first case that holds runs its steps."
        end={
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabledReason={
              locked
                ? CHECKING
                : rows.length >= room
                  ? `A decision holds at most ${pluralize(room, 'case')}.`
                  : undefined
            }
            onClick={() => current().apply({ op: 'add_case', step: name })}
          >
            Add a case
          </Button>
        }
      >
        <EditableRows<CaseRow>
          label="Cases"
          rows={rows}
          rowKey={(row) => String(row.index)}
          rowLabel={(row) => `case ${row.index + 1}`}
          describe={{ header: 'Case', cell: (row) => `Case ${row.index + 1}: ${row.text}` }}
          columns={[]}
          initial={() => ({})}
          empty="No cases yet. Add one to say when its steps run."
          rowActions={{
            label: (row) => `Actions for case ${row.index + 1}`,
            menu: (row) => [removeCase(row)],
          }}
        />
      </SidePanelSection>
      <SidePanelSection
        title="When no case holds"
        description={
          otherwise.length === 0
            ? 'The workflow ends.'
            : `Runs ${pluralize(otherwise.length, 'step')}: ${named}.`
        }
        end={
          otherwise.length > 0 ? (
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabledReason={locked ? CHECKING : undefined}
              onClick={() =>
                applyWithUndo(
                  current,
                  otherwise.map((step): EditOp => ({ op: 'delete', step })),
                  `Removed ${pluralize(otherwise.length, 'step')}: when no case holds, “${title}” now ends the workflow`,
                )
              }
            >
              End the workflow instead
            </Button>
          ) : locked ? (
            <Button type="button" variant="secondary" size="small" disabledReason={CHECKING}>
              Add a step
            </Button>
          ) : (
            <OverflowMenu
              label="Add a step"
              align="end"
              items={insertMenu({ list: { owner: name, part: 'default' }, after: null })}
              trigger={
                <Button type="button" variant="secondary" size="small">
                  Add a step
                </Button>
              }
            />
          )
        }
      />
    </>
  )
}

interface BranchRow {
  name: string
  title: string
}

function branchLabel(row: BranchRow): string {
  return row.title.trim() || humanize(row.name)
}

function titleLimit(catalogue: EditorCatalogue): number | null {
  for (const kind of Object.values(catalogue.kinds)) {
    const found = kind.fields.find((field) => field.key === 'title')?.limits?.max_length
    if (typeof found === 'number') return found
  }
  return null
}

function ForkStructure({
  name,
  body,
  definition,
  limits,
  catalogue,
  editor,
}: {
  name: string
  body: Obj
  definition: Definition
  limits: Limits
  catalogue: EditorCatalogue
  editor: StructureEditor
}) {
  const current = useLatest(editor)
  const fork = isObj(body.fork) ? body.fork : {}
  const found = Object.entries(fork).flatMap(([branch, inner]) =>
    isObj(inner) ? [{ name: branch, title: str(inner.title) }] : [],
  )
  const key = `${editor.revision}\n${found.map((row) => row.name).join('\n')}`
  const rows = useStable(key, () => found)
  const sent = useRef<{ key: string; titles: Map<string, string> } | null>(null)
  const locked = structurePending(editor)
  const min = limits?.min_items ?? 2
  const max = limits?.max_items ?? 8
  const limit = titleLimit(catalogue)
  const title = titleOf(editor.titles, name)
  const onChange = (entries: EditableRowEntry<BranchRow>[]) => {
    if (sent.current?.key !== key)
      sent.current = { key, titles: new Map(rows.map((row) => [row.name, row.title])) }
    const titles = sent.current.titles
    for (const { row, values } of entries) {
      const typed = values.title ?? ''
      if (typed === (titles.get(row.name) ?? '')) continue
      titles.set(row.name, typed)
      current().apply({
        op: 'set',
        step: row.name,
        field: 'title',
        value: typed.trim() === '' ? null : typed,
      })
    }
  }
  const removeBranch = (row: BranchRow): OverflowMenuItem => {
    if (locked) return { label: 'Remove', danger: true, disabled: true, disabledReason: CHECKING }
    if (rows.length <= min)
      return {
        label: 'Remove',
        danger: true,
        disabled: true,
        disabledReason: `“${title}” needs at least ${pluralize(min, 'branch', 'branches')}.`,
      }
    return {
      label: 'Remove',
      danger: true,
      onSelect: () =>
        applyWithUndo(
          current,
          [{ op: 'remove_branch', step: name, branch: row.name }],
          `Removed the branch “${branchLabel(row)}” from “${title}”`,
        ),
    }
  }
  return (
    <SidePanelSection
      title="Branches"
      description={`${min} to ${max} branches run at the same time, and the next step waits for all of them. A branch keeps its name, which other steps use; its title is what people see.`}
      end={
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabledReason={
            locked
              ? CHECKING
              : rows.length >= max
                ? `“${title}” holds at most ${pluralize(max, 'branch', 'branches')}.`
                : undefined
          }
          onClick={() =>
            current().apply({
              op: 'add_branch',
              step: name,
              branch: freshBranchName(definition, rows.length + 1),
            })
          }
        >
          Add a branch
        </Button>
      }
    >
      <EditableRows<BranchRow>
        label="Branches"
        rows={rows}
        rowKey={(row) => row.name}
        rowLabel={branchLabel}
        describe={{ header: 'Name', cell: (row) => row.name }}
        empty={`No branches yet. Add at least ${pluralize(min, 'branch', 'branches')} to run at the same time.`}
        columns={[
          {
            id: 'title',
            kind: 'text',
            header: 'Title',
            validate: (value) =>
              limit !== null && Array.from(value).length > limit
                ? `At most ${pluralize(limit, 'character')}.`
                : undefined,
          },
        ]}
        initial={(row) => ({ title: row.title })}
        onChange={onChange}
        disabled={locked}
        rowActions={{
          label: (row) => `Actions for ${branchLabel(row)}`,
          menu: (row) => [removeBranch(row)],
        }}
      />
    </SidePanelSection>
  )
}

const MODE = 'repeat-mode'

function LoopStructure({
  name,
  body,
  editor,
  forms,
}: {
  name: string
  body: Obj
  editor: StructureEditor
  forms: Pick<FormSections, 'body'>
}) {
  const current = useLatest(editor)
  const mode = loopMode(body)
  const shown = mode === 'while' ? 'while' : 'in'
  const latest = useLatest(shown)
  const sent = useRef<string>(shown)
  const onValuesChange = useCallback(
    (values: FormValues) => {
      const next = values[MODE]
      if ((next !== 'in' && next !== 'while') || next === sent.current) return
      sent.current = next
      if (next === latest()) return
      const other = next === 'in' ? 'while' : 'in'
      current().apply({ op: 'set', step: name, field: `for.${next}`, value: '' })
      current().apply({ op: 'set', step: name, field: `for.${other}`, value: null })
    },
    [current, latest, name],
  )
  const field: FormField = {
    kind: 'select',
    name: MODE,
    label: 'Repeats',
    help: 'Go through a list one item at a time, or repeat while a condition holds.',
    options: [
      { value: 'in', label: 'For each item of a list' },
      { value: 'while', label: 'While a condition holds' },
    ],
  }
  const sectionId = `workflow-edit-repeat-${name}`
  return forms.body(
    {
      id: sectionId,
      title: 'How it repeats',
      fields: [field],
      values: { [MODE]: shown },
      hideSubmit: true,
      onValuesChange,
      onSubmit: async () => {},
    },
    `${sectionId}:${editor.revision}:${mode}`,
  )
}

export function StructureSection({
  name,
  body,
  definition,
  catalogue,
  editor,
  forms,
  insertMenu,
}: {
  name: string
  body: Obj
  definition: Definition
  catalogue: EditorCatalogue
  editor: StructureEditor
  forms: Pick<FormSections, 'body'>
  insertMenu: InsertMenu
}) {
  const kind = catalogueKind(stepKind(body))
  const limits = (key: string): Limits =>
    catalogue.kinds[kind]?.structure.find((entry) => entry.key === key)?.limits
  if (kind === 'switch')
    return (
      <DecisionStructure
        name={name}
        body={body}
        limits={limits('switch')}
        editor={editor}
        insertMenu={insertMenu}
      />
    )
  if (kind === 'fork')
    return (
      <ForkStructure
        name={name}
        body={body}
        definition={definition}
        limits={limits('fork')}
        catalogue={catalogue}
        editor={editor}
      />
    )
  if (kind === 'for') return <LoopStructure name={name} body={body} editor={editor} forms={forms} />
  return null
}

interface Pending {
  index: number
  group: object
  follow: (name: string) => EditOp[]
  name?: string
}

function followUps(
  name: string,
  contract: ContractView | undefined,
  instance: boolean,
  picked?: PickedTool,
): EditOp[] {
  if (picked)
    return [
      { op: 'set', step: name, field: 'call', value: callOf(picked.tool) },
      { op: 'set', step: name, field: 'input.connection', value: `$bindings.${picked.binding}` },
      { op: 'set', step: name, field: 'input.tool', value: picked.tool.name },
    ]
  if (!contract) return []
  const call: EditOp = { op: 'set', step: name, field: 'call', value: contract.name }
  return instance ? [call, { op: 'set', step: name, field: 'approval', value: 'none' }] : [call]
}

export interface StructureOptions {
  editor: WorkflowEditor
  model: DiagramModel | null
  definition: Definition | undefined
  catalogue: EditorCatalogue | undefined
  loading: boolean
  contracts: ReadonlyMap<string, ContractView>
  instance: boolean
  forms: Pick<FormSections, 'body'>
  select: (target: PanelTarget) => void
  connectionTools?: ConnectionToolChoices
}

export interface Structure {
  insertMenu: (slotId: string) => readonly OverflowMenuItem[]
  cardMenu: (nodeId: string) => readonly OverflowMenuItem[]
  moveTargets: (nodeId: string) => readonly string[]
  onMove: (nodeId: string, slotId: string) => void
  stepActions: (name: string) => OverflowMenuItem[]
  panel: (target: PanelTarget | null) => StructurePanel | undefined
  dialog: ReactNode
}

export function useStructure({
  editor,
  model,
  definition,
  catalogue,
  loading,
  contracts,
  instance,
  forms,
  select,
  connectionTools,
}: StructureOptions): Structure {
  const current = useLatest(editor)
  const pending = useRef<Pending[]>([])
  const [moving, setMoving] = useState<string | null>(null)
  const steps = useMemo(() => stepsOf(definition), [definition])
  const places = useMemo(() => placesOf(definition), [definition])
  const offered = useMemo(() => [...contracts.values()], [contracts])

  const insertAt = useCallback(
    (slot: EditSlot): OverflowMenuItem[] =>
      kindMenu({
        catalogue,
        loading,
        contracts: offered,
        instance,
        root: !slot.list.owner,
        connectionTools,
        onPick: (kind, contract, tool) => {
          const now = current()
          const group = {}
          pending.current.push({
            index: now.ops.length,
            group,
            follow: (name) => followUps(name, contract, instance, tool),
          })
          const title = tool ? humanize(tool.tool.name) : contract?.title
          now.apply(
            {
              op: 'insert',
              slot,
              kind,
              ...(kind === 'call' && title ? { title } : {}),
            },
            group,
          )
        },
      }),
    [catalogue, loading, offered, instance, current, connectionTools],
  )

  const { ops, preview, checking } = editor
  useEffect(() => {
    if (pending.current.length === 0) return
    const picked: string[] = []
    pending.current = pending.current.filter((entry) => {
      const op = ops[entry.index]
      if (!op || op.op !== 'insert') return false
      if (entry.name === undefined) {
        const result = checking
          ? undefined
          : preview?.ops.find((answer) => answer.index === entry.index)
        const name = op.name ?? result?.name ?? undefined
        if (!name) return true
        entry.name = name
        const follow = entry.follow(name)
        for (const next of follow) current().apply(next, entry.group)
        if (follow.length > 0) return true
      }
      if (checking || !steps.has(entry.name)) return true
      picked.push(entry.name)
      return false
    })
    const last = picked[picked.length - 1]
    if (last !== undefined) select({ kind: 'step', name: last })
  }, [ops, preview, checking, steps, select, current])

  const insertMenu = useCallback(
    (slotId: string): readonly OverflowMenuItem[] => {
      const slot = model?.slots.find((entry) => entry.id === slotId)
      return slot ? insertAt({ list: slot.list, after: slot.after }) : []
    },
    [model, insertAt],
  )

  const remove = useCallback(
    (name: string) => {
      const inner = within(definition, name).size - 1
      const title = titleOf(current().titles, name)
      applyWithUndo(
        current,
        [{ op: 'delete', step: name }],
        inner > 0
          ? `Deleted “${title}” and the ${pluralize(inner, 'step')} in it`
          : `Deleted “${title}”`,
      )
    },
    [definition, current],
  )

  const cardMenu = useCallback(
    (nodeId: string): readonly OverflowMenuItem[] => {
      const meta = model?.info.get(nodeId)
      if (!meta?.stepKey || meta.gate) return []
      const name = meta.stepKey
      return stepMenu(name, places.get(name), current().titles, {
        move: (slot) => current().apply({ op: 'move', step: name, slot }),
        moveTo: () => setMoving(name),
        remove: () => remove(name),
      })
    },
    [model, places, remove, current],
  )

  const moveTargetsOf = useCallback(
    (nodeId: string): readonly string[] => {
      const meta = model?.info.get(nodeId)
      if (!model || !definition || !meta?.stepKey || meta.gate) return []
      return dropSlots(model.slots, definition, meta.stepKey, places.get(meta.stepKey))
    },
    [model, definition, places],
  )

  const moveTo = useCallback(
    (nodeId: string, slotId: string) => {
      const name = model?.info.get(nodeId)?.stepKey
      const slot = model?.slots.find((entry) => entry.id === slotId)
      if (!name || !slot) return
      current().apply({ op: 'move', step: name, slot: { list: slot.list, after: slot.after } })
    },
    [model, current],
  )

  const stepActions = useCallback(
    (name: string): OverflowMenuItem[] => {
      const place = places.get(name)
      if (!place || !steps.has(name)) return []
      const titles = current().titles
      const menu = stepMenu(name, place, titles, {
        move: () => undefined,
        moveTo: () => undefined,
        remove: () => remove(name),
      })
      const found = menu[menu.length - 1]
      const remover: OverflowMenuItem[] = found ? [{ ...found, label: 'Delete step' }] : []
      if (place.kind !== 'list')
        return [
          {
            label: 'Replace step…',
            disabled: true,
            disabledReason: `A branch of “${titleOf(titles, place.fork)}” is replaced by deleting it and adding another branch.`,
          },
          ...remover,
        ]
      const slot: EditSlot = { list: place.list, after: place.names[place.index - 1] ?? null }
      const picker = kindMenu({
        catalogue,
        loading,
        contracts: offered,
        instance,
        root: !slot.list.owner,
        onPick: (kind, contract) => {
          const now = current()
          const base = now.ops.length
          const group = {}
          now.applyTogether(() => {
            now.apply({ op: 'delete', step: name })
            pending.current.push({
              index: base + 1,
              group,
              follow: (next) => followUps(next, contract, instance),
            })
            now.apply({
              op: 'insert',
              slot,
              kind,
              ...(kind === 'call' && contract ? { title: contract.title } : {}),
            })
          }, group)
        },
      })
      return [{ label: 'Replace step…', items: picker }, ...remover]
    },
    [places, steps, current, remove, catalogue, loading, offered, instance],
  )

  const panel = (target: PanelTarget | null): StructurePanel | undefined => {
    if (target?.kind !== 'step' || !catalogue || !definition) return undefined
    const body = steps.get(target.name)
    if (!body) return undefined
    return {
      key: shapeKey(body),
      node: (
        <StructureSection
          name={target.name}
          body={body}
          definition={definition}
          catalogue={catalogue}
          editor={editor}
          forms={forms}
          insertMenu={insertAt}
        />
      ),
    }
  }

  const dialog =
    moving !== null && model && definition && steps.has(moving) ? (
      <MoveToDialog
        title={titleOf(editor.titles, moving)}
        targets={moveTargets(model.slots, definition, moving, editor.titles)}
        onCancel={() => setMoving(null)}
        onMove={(slot) => {
          current().apply({ op: 'move', step: moving, slot })
          setMoving(null)
        }}
      />
    ) : null

  return {
    insertMenu,
    cardMenu,
    moveTargets: moveTargetsOf,
    onMove: moveTo,
    stepActions,
    panel,
    dialog,
  }
}
