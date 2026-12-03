import {
  AppWindowIcon,
  DatabaseIcon,
  FileTextIcon,
  GlobeIcon,
  LayersIcon,
  ListTodoIcon,
  MailIcon,
  MessageSquareIcon,
  PhoneIcon,
  PlugIcon,
  RepeatIcon,
  RotateCcwIcon,
  SparklesIcon,
  SplitIcon,
  TicketIcon,
  UserIcon,
  ZapIcon,
} from '@keboola/design/icons'
import { createElement, type ComponentType, type ReactNode } from 'react'
import type { OverflowMenuItem } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import type { Slot } from '../diagram'
import { isObj, items, list, type Obj } from '../present'
import type {
  ContractView,
  Definition,
  EditOp,
  EditSlot,
  EditorCatalogue,
  EditorIcon,
  EditorActionGroup,
  EditorUnavailableAction,
} from '../types'
import {
  allChoices,
  problemOf,
  toolGroup,
  toolLine,
  toolUnavailable,
  type ConnectionTool,
  type ConnectionToolChoice,
  type ConnectionToolChoices,
} from './connectionTools'
import type { Control } from './fields'
import { stepsOf, titleOf, type Titles } from './ops'
import { currentBrand } from '../../../brand'

export const INSTANCE_ACTIONS: ReadonlySet<string> = new Set(['app.run_job'])
export const CHECKING = 'Checking your changes…'

export type InsertKind = Extract<EditOp, { op: 'insert' }>['kind']
export type EditList = EditSlot['list']

export interface StructurePanel {
  key: string
  node: ReactNode
}

export interface KindMenuOptions {
  catalogue: EditorCatalogue | undefined
  loading: boolean
  contracts: readonly ContractView[]
  instance: boolean
  root: boolean
  connectionTools?: ConnectionToolChoices
  onPick: (kind: InsertKind, contract?: ContractView, tool?: PickedTool) => void
}

export interface PickedTool {
  binding: string
  tool: ConnectionTool
}

const MENU_ICONS: Record<EditorIcon, ComponentType<{ 'aria-hidden'?: boolean }>> = {
  agent: SparklesIcon,
  person: UserIcon,
  action: ZapIcon,
  decision: SplitIcon,
  fork: LayersIcon,
  repeat: RepeatIcon,
  rework: RotateCcwIcon,
  linear: ListTodoIcon,
  slack: MessageSquareIcon,
  jira: TicketIcon,
  artifact: FileTextIcon,
  data: DatabaseIcon,
  connection: PlugIcon,
  web: GlobeIcon,
  email: MailIcon,
  phone: PhoneIcon,
  app: AppWindowIcon,
}

const OTHER_SERVICE = 'Other actions'

export function menuIcon(name: EditorIcon | undefined): ReactNode {
  const icon = name ? MENU_ICONS[name] : undefined
  return icon ? createElement(icon, { 'aria-hidden': true }) : undefined
}

function unavailable(reason: string): OverflowMenuItem[] {
  return [{ label: 'Add a step', disabled: true, disabledReason: reason }]
}

export function actionLine(contract: ContractView, instance: boolean): string {
  const about = contract.description ?? ''
  if (instance) return about
  const approval =
    contract.requires_person_approval === true
      ? 'A person approves it before it runs.'
      : contract.effect === 'write'
        ? 'Needs an approval before it runs.'
        : ''
  return [about, approval].filter(Boolean).join(' ')
}

interface ActionEntry {
  name: string
  label: string
  icon: EditorIcon | undefined
  item: Pick<OverflowMenuItem, 'description' | 'onSelect' | 'disabled' | 'disabledReason'>
}

const FIND_ACTION = 'Find an action'

function actionItems(
  contracts: readonly ContractView[],
  held: readonly EditorUnavailableAction[],
  groups: readonly EditorActionGroup[],
  instance: boolean,
  onPick: KindMenuOptions['onPick'],
  connections: readonly ConnectionToolChoice[] = [],
): OverflowMenuItem[] {
  const entries: ActionEntry[] = [
    ...contracts.map((contract) => ({
      name: contract.name,
      label: contract.title,
      icon: contract.service_icon,
      item: {
        description: actionLine(contract, instance) || undefined,
        onSelect: () => onPick('call', contract),
      },
    })),
    ...held.map((action) => ({
      name: action.name,
      label: action.label,
      icon: action.service_icon,
      item: { disabled: true, disabledReason: action.reason },
    })),
  ]
  const byName = new Map(entries.map((entry) => [entry.name, entry]))
  const placed = new Set(groups.flatMap((group) => group.actions))
  const stray = entries.filter((entry) => !placed.has(entry.name))
  const rows = [
    ...groups.map((group) => ({
      label: group.label,
      icon: group.icon as EditorIcon | undefined,
      description: group.description,
      entries: group.actions.flatMap((name) => byName.get(name) ?? []),
    })),
    ...(stray.length > 0
      ? [{ label: OTHER_SERVICE, icon: undefined, description: undefined, entries: stray }]
      : []),
    ...connections.map((choice) => {
      const problem = problemOf(choice)
      const entries: ActionEntry[] = problem
        ? [
            {
              name: `${choice.binding}:`,
              label: 'Tools',
              icon: undefined,
              item: { disabled: true, disabledReason: problem },
            },
          ]
        : choice.tools.map((tool): ActionEntry => ({
            name: `${choice.binding}:${tool.name}`,
            label: tool.name,
            icon: undefined,
            item: {
              description: toolLine(tool) || undefined,
              ...(toolUnavailable(tool)
                ? { disabled: true, disabledReason: toolUnavailable(tool) }
                : { onSelect: () => onPick('call', undefined, { binding: choice.binding, tool }) }),
            },
          }))
      return {
        label: toolGroup(choice.binding),
        icon: 'connection' as EditorIcon | undefined,
        description: undefined,
        entries,
      }
    }),
  ].filter((row) => row.entries.length > 0)
  const usable = (row: (typeof rows)[number]) => row.entries.some((entry) => !entry.item.disabled)
  const ordered = [...rows.filter(usable), ...rows.filter((row) => !usable(row))]
  const leaves = (row: (typeof rows)[number]) =>
    row.entries.map((entry): OverflowMenuItem => ({
      label: entry.label,
      icon: menuIcon(entry.icon),
      ...entry.item,
    }))
  if (ordered.length === 1) return leaves(ordered[0]!)
  return ordered.map((row): OverflowMenuItem => {
    const blocked = usable(row) ? undefined : row.entries[0]?.item.disabledReason
    return {
      label: row.label,
      icon: menuIcon(row.icon),
      description: row.description,
      items: leaves(row),
      ...(blocked ? { disabled: true, disabledReason: blocked } : {}),
    }
  })
}

export function kindMenu(options: KindMenuOptions): OverflowMenuItem[] {
  const { catalogue, contracts, instance, root, onPick } = options
  if (!catalogue)
    return unavailable(
      options.loading
        ? 'Loading the kinds of step…'
        : 'The kinds of step could not be loaded. Reload the page to try again.',
    )
  const held = (catalogue.unavailable_actions ?? []).filter(
    (action) => !instance || INSTANCE_ACTIONS.has(action.name),
  )
  const heldNames = new Set(held.map((action) => action.name))
  const offered = contracts.filter(
    (contract) =>
      contract.via === 'call' &&
      INSTANCE_ACTIONS.has(contract.name) === instance &&
      !heldNames.has(contract.name),
  )
  const actions = actionItems(
    offered,
    held,
    catalogue.action_groups ?? [],
    instance,
    onPick,
    instance ? [] : allChoices(options.connectionTools),
  )
  if (instance) {
    if (!root) return unavailable('A service workflow keeps all its steps in one list.')
    if (actions.length === 0)
      return unavailable(
        `A service workflow only starts its granted job, and this ${currentBrand().full} offers no job to start.`,
      )
    return actions
  }
  return catalogue.insertable.map((entry, index): OverflowMenuItem => {
    const kind = entry.kind as InsertKind
    const first = catalogue.insertable[index - 1]?.category !== entry.category
    const base: OverflowMenuItem = {
      label: entry.label,
      icon: menuIcon(entry.icon),
      description: entry.description,
      ...(first ? { heading: entry.category, separator: index > 0 } : {}),
    }
    if (kind !== 'call') return { ...base, onSelect: () => onPick(kind) }
    if (actions.length === 0)
      return {
        ...base,
        disabled: true,
        disabledReason: `This ${currentBrand().full} offers no actions yet.`,
      }
    return { ...base, items: actions, find: FIND_ACTION }
  })
}

export type Place =
  | { kind: 'list'; list: EditList; names: readonly string[]; index: number }
  | { kind: 'branch'; fork: string; branches: readonly string[] }

export function placesOf(definition: Definition | null | undefined): Map<string, Place> {
  const out = new Map<string, Place>()
  const inList = (steps: unknown, at: EditList) => {
    const entries = items(steps)
    const names = entries.map(([name]) => name)
    entries.forEach(([name, body], index) => {
      if (!out.has(name)) out.set(name, { kind: 'list', list: at, names, index })
      inBody(name, body)
    })
  }
  const inBody = (name: string, body: Obj) => {
    if (Array.isArray(body.do)) inList(body.do, { owner: name, part: 'do' })
    for (const [index, entry] of list(body.switch).entries()) {
      if (!isObj(entry)) continue
      if (Array.isArray(entry.do)) inList(entry.do, { owner: name, part: `case:${index}` })
      if (Array.isArray(entry.default)) inList(entry.default, { owner: name, part: 'default' })
    }
    for (const block of [body.for, body.rework])
      if (isObj(block) && Array.isArray(block.do)) inList(block.do, { owner: name, part: 'do' })
    if (!isObj(body.fork)) return
    const branches = Object.entries(body.fork).filter((entry): entry is [string, Obj] =>
      isObj(entry[1]),
    )
    const names = branches.map(([branch]) => branch)
    for (const [branch, inner] of branches) {
      if (!out.has(branch)) out.set(branch, { kind: 'branch', fork: name, branches: names })
      inBody(branch, inner)
    }
  }
  inList(definition?.do, { owner: null, part: 'do' })
  return out
}

export const MIN_BRANCHES = 2

export interface StepMenuActions {
  move: (slot: EditSlot) => void
  moveTo: () => void
  remove: () => void
}

export function stepMenu(
  name: string,
  place: Place | undefined,
  titles: Titles,
  actions: StepMenuActions,
): OverflowMenuItem[] {
  if (!place) return []
  const remove: OverflowMenuItem = { label: 'Delete', danger: true, onSelect: actions.remove }
  if (place.kind === 'branch') {
    const order = 'Branches run at the same time, so they have no order.'
    const few =
      place.branches.length <= MIN_BRANCHES
        ? `“${titleOf(titles, place.fork)}” needs at least ${MIN_BRANCHES} branches; add another one first.`
        : null
    return [
      { label: 'Move earlier', disabled: true, disabledReason: order },
      { label: 'Move later', disabled: true, disabledReason: order },
      few
        ? { label: 'Move to…', disabled: true, disabledReason: few }
        : { label: 'Move to…', onSelect: actions.moveTo },
      few ? { ...remove, disabled: true, disabledReason: few } : remove,
    ]
  }
  const { list: at, names, index } = place
  const title = titleOf(titles, name)
  return [
    index === 0
      ? {
          label: 'Move earlier',
          disabled: true,
          disabledReason: `“${title}” is already the first step here.`,
        }
      : {
          label: 'Move earlier',
          onSelect: () => actions.move({ list: at, after: names[index - 2] ?? null }),
        },
    index === names.length - 1
      ? {
          label: 'Move later',
          disabled: true,
          disabledReason: `“${title}” is already the last step here.`,
        }
      : {
          label: 'Move later',
          onSelect: () => actions.move({ list: at, after: names[index + 1] ?? null }),
        },
    { label: 'Move to…', onSelect: actions.moveTo },
    remove,
  ]
}

export interface MoveTarget {
  id: string
  label: string
  group: string
  slot: EditSlot
}

function listGroup(at: EditList, titles: Titles): string {
  if (!at.owner) return 'In the workflow'
  const owner = `“${titleOf(titles, at.owner)}”`
  if (at.part === 'default') return `In ${owner}, when no case holds`
  const match = /^case:(\d+)$/.exec(at.part)
  return match ? `In ${owner}, case ${Number(match[1]) + 1}` : `In ${owner}`
}

function sameList(a: EditList, b: EditList): boolean {
  return (a.owner ?? null) === (b.owner ?? null) && a.part === b.part
}

export function within(definition: Definition | null | undefined, name: string): Set<string> {
  const body = stepsOf(definition).get(name)
  return new Set(body ? stepsOf({ do: [{ [name]: body }] }).keys() : [name])
}

function allowedSlots(
  slots: readonly Slot[],
  definition: Definition,
  name: string,
  place: Place | undefined,
): Slot[] {
  const inside = within(definition, name)
  const here = (slot: Slot) =>
    place?.kind === 'list' &&
    sameList(slot.list, place.list) &&
    (slot.after === name || slot.after === (place.names[place.index - 1] ?? null))
  return slots.filter((slot) => !(slot.list.owner && inside.has(slot.list.owner)) && !here(slot))
}

export function moveTargets(
  slots: readonly Slot[],
  definition: Definition,
  name: string,
  titles: Titles,
): MoveTarget[] {
  const place = placesOf(definition).get(name)
  return allowedSlots(slots, definition, name, place).map((slot) => ({
    id: slot.id,
    label: slot.after === null ? 'At the start' : `After “${titleOf(titles, slot.after)}”`,
    group: listGroup(slot.list, titles),
    slot: { list: slot.list, after: slot.after },
  }))
}

export function dropSlots(
  slots: readonly Slot[],
  definition: Definition,
  name: string,
  place: Place | undefined,
): string[] {
  if (!place || (place.kind === 'branch' && place.branches.length <= MIN_BRANCHES)) return []
  return allowedSlots(slots, definition, name, place).map((slot) => slot.id)
}

export type LoopMode = 'in' | 'while' | 'both'

export function loopMode(body: Obj): LoopMode {
  const loop = isObj(body.for) ? body.for : {}
  if ('in' in loop && 'while' in loop) return 'both'
  return 'while' in loop ? 'while' : 'in'
}

export function shownControls(body: Obj | undefined, controls: Control[]): Control[] {
  if (!body || !isObj(body.for)) return controls
  const mode = loopMode(body)
  if (mode === 'both') return controls
  const hidden = mode === 'in' ? 'for.while' : 'for.in'
  return controls.filter((control) => control.key !== hidden)
}

export function shapeKey(body: Obj | undefined): string {
  if (!body) return ''
  if (Array.isArray(body.switch))
    return body.switch
      .map((entry) =>
        !isObj(entry)
          ? '?'
          : !('default' in entry)
            ? 'c'
            : Array.isArray(entry.default)
              ? 's'
              : 'e',
      )
      .join('')
  if (isObj(body.for)) return loopMode(body)
  if (isObj(body.fork)) return Object.keys(body.fork).join(',')
  return ''
}

export function namesInUse(definition: Definition | null | undefined): Set<string> {
  const steps = stepsOf(definition)
  const taken = new Set<string>(['bindings', 'run', 'rework', ...steps.keys()])
  if (isObj(definition?.bindings))
    for (const key of Object.keys(definition.bindings)) taken.add(key)
  for (const body of steps.values())
    if (isObj(body.for)) taken.add(typeof body.for.as === 'string' ? body.for.as : 'item')
  return taken
}

export function freshBranchName(definition: Definition | null | undefined, from: number): string {
  const taken = namesInUse(definition)
  for (let number = Math.max(1, from); ; number++) {
    const name = `branch_${number}`
    if (!taken.has(name)) return name
  }
}

const LOOP_FIELDS: ReadonlySet<string> = new Set(['for.in', 'for.while'])

export interface PendingView {
  ops: readonly EditOp[]
  preview: { ops: readonly unknown[] } | null
  checking: boolean
}

export function structurePending(editor: PendingView): boolean {
  if (!editor.checking) return false
  return editor.ops
    .slice(editor.preview?.ops.length ?? 0)
    .some((op) => (op.op === 'set' ? LOOP_FIELDS.has(op.field) : op.op !== 'set_binding'))
}

export interface UndoView {
  ops: readonly EditOp[]
  undo: () => void
}

export function undoLast(editor: UndoView, applied: readonly EditOp[]): boolean {
  const tail = editor.ops.slice(editor.ops.length - applied.length)
  if (applied.length === 0 || tail.length !== applied.length) return false
  if (tail.some((op, index) => op !== applied[index])) return false
  for (let count = 0; count < applied.length; count++) editor.undo()
  return true
}

export interface ApplyView extends UndoView {
  apply: (op: EditOp) => void
}

export function applyWithUndo(current: () => ApplyView, ops: readonly EditOp[], text: string) {
  for (const op of ops) current().apply(op)
  toast.success(text, {
    action: {
      label: 'Undo',
      onClick: () => {
        if (!undoLast(current(), ops))
          toast.warning(
            'Nothing was undone: you changed something since. Use Undo above the diagram to step back.',
          )
      },
    },
  })
}
