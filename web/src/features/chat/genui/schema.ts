import { z } from 'zod'

export const VIEW_LANGUAGE = 'agnes-view'

export const MAX_BLOCKS = 24
const MAX_DEPTH = 2
const MAX_SOURCE = 120_000

const name = z.string().trim().min(1).max(120)
const line = z.string().trim().min(1).max(400)
const longText = z.string().trim().min(1).max(4000)
const id = z
  .string()
  .trim()
  .min(1)
  .max(64)
  .regex(/^[A-Za-z0-9_-]+$/)
const cell = z.union([z.string().max(400), z.number().finite(), z.boolean(), z.null()])
const row = z.record(z.string().max(64), cell)

const safeHref = z
  .string()
  .trim()
  .max(2000)
  .refine(
    (href) => /^\/(?![/\\])[^\s\\]*$/.test(href) || /^https:\/\/[^\s\\]+$/i.test(href),
    'Only in-app paths or https links',
  )

export const basisSchema = z.enum(['actual', 'calculated', 'estimate', 'unavailable'])
export type Basis = z.infer<typeof basisSchema>

const toneSchema = z.enum(['good', 'warning', 'bad', 'neutral', 'info'])
export type ViewTone = z.infer<typeof toneSchema>

const actionSchema = z.discriminatedUnion('kind', [
  z.object({
    kind: z.literal('ask'),
    label: name,
    prompt: z.string().trim().min(1).max(800),
    primary: z.boolean().optional(),
  }),
  z.object({
    kind: z.literal('open'),
    label: name,
    href: safeHref,
    primary: z.boolean().optional(),
  }),
  z.object({
    kind: z.literal('copy'),
    label: name,
    text: z.string().min(1).max(8000),
    primary: z.boolean().optional(),
  }),
])
export type ViewAction = z.infer<typeof actionSchema>

const filters = z.array(id).max(4).optional()

const textBlock = z.object({ type: z.literal('text'), text: longText })

const metricsBlock = z.object({
  type: z.literal('metrics'),
  title: name.optional(),
  items: z
    .array(
      z.object({
        label: name,
        value: z.union([z.string().trim().min(1).max(40), z.number().finite()]),
        unit: z.string().trim().max(16).optional(),
        change: z.string().trim().max(60).optional(),
        trend: z.enum(['up', 'down', 'flat']).optional(),
        good: z.enum(['up', 'down', 'neutral']).optional(),
        note: z.string().trim().max(160).optional(),
        basis: basisSchema.optional(),
      }),
    )
    .min(1)
    .max(8),
})

const chartBlock = z.object({
  type: z.literal('chart'),
  title: name.optional(),
  kind: z.enum(['bar', 'stacked', 'line', 'area', 'pie']),
  x: z.string().min(1).max(64),
  series: z.array(z.string().min(1).max(64)).min(1).max(8),
  split: z.string().min(1).max(64).optional(),
  data: z.array(row).min(1).max(200),
  unit: z.enum(['amount', 'percent', 'count']).optional(),
  basis: basisSchema.optional(),
  filters,
})

const columnSchema = z.object({
  key: z.string().min(1).max(64),
  label: name.optional(),
  kind: z.enum(['text', 'number', 'date', 'status']).optional(),
  tones: z.record(z.string().max(40), toneSchema).optional(),
})

const tableBlock = z.object({
  type: z.literal('table'),
  title: name.optional(),
  columns: z.array(columnSchema).min(1).max(12),
  rows: z.array(row).max(500),
  search: z.boolean().optional(),
  pageSize: z.number().int().min(5).max(50).optional(),
  sort: z.object({ key: z.string().min(1).max(64), dir: z.enum(['asc', 'desc']) }).optional(),
  basis: basisSchema.optional(),
  filters,
})

const statusSchema = z.object({ label: z.string().trim().min(1).max(40), tone: toneSchema })

const listBlock = z.object({
  type: z.literal('list'),
  title: name.optional(),
  items: z
    .array(
      z.object({
        title: name,
        subtitle: z.string().trim().max(240).optional(),
        meta: z.string().trim().max(80).optional(),
        status: statusSchema.optional(),
        href: safeHref.optional(),
        fields: row.optional(),
      }),
    )
    .max(200),
  search: z.boolean().optional(),
  filters,
})

const checklistBlock = z.object({
  type: z.literal('checklist'),
  id: id.optional(),
  title: name.optional(),
  items: z
    .array(
      z.object({
        id: id.optional(),
        label: line,
        detail: z.string().trim().max(240).optional(),
        meta: z.string().trim().max(60).optional(),
        done: z.boolean().optional(),
      }),
    )
    .min(1)
    .max(50),
})

const timelineBlock = z.object({
  type: z.literal('timeline'),
  title: name.optional(),
  items: z
    .array(
      z.object({
        when: z.string().trim().min(1).max(60),
        title: line,
        detail: z.string().trim().max(1200).optional(),
        status: z.enum(['done', 'current', 'upcoming', 'failed', 'skipped']).optional(),
      }),
    )
    .min(1)
    .max(50),
})

const stepsBlock = z.object({
  type: z.literal('steps'),
  title: name.optional(),
  current: z.number().int().min(0).max(19).optional(),
  items: z
    .array(z.object({ title: line, detail: z.string().trim().max(600).optional() }))
    .min(2)
    .max(20),
})

const progressBlock = z.object({
  type: z.literal('progress'),
  title: name.optional(),
  items: z
    .array(
      z.object({
        label: name,
        value: z.number().finite().min(0),
        total: z.number().finite().positive().optional(),
        status: z.enum(['on_track', 'at_risk', 'off_track', 'done']).optional(),
        note: z.string().trim().max(160).optional(),
      }),
    )
    .min(1)
    .max(20),
})

const compareBlock = z.object({
  type: z.literal('compare'),
  id: id.optional(),
  title: name.optional(),
  criteria: z
    .array(z.object({ key: z.string().min(1).max(64), label: name }))
    .max(12)
    .optional(),
  options: z
    .array(
      z.object({
        id: id.optional(),
        name,
        summary: z.string().trim().max(400).optional(),
        recommended: z.boolean().optional(),
        values: row.optional(),
        pros: z.array(line).max(6).optional(),
        cons: z.array(line).max(6).optional(),
      }),
    )
    .min(2)
    .max(5),
  choose: z.object({ label: name, prompt: z.string().trim().min(1).max(800) }).optional(),
})

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)

const scheduleBlock = z.object({
  type: z.literal('schedule'),
  id: id.optional(),
  title: name.optional(),
  start: isoDate.optional(),
  days: z
    .array(
      z.object({
        date: isoDate,
        label: z.string().trim().max(40).optional(),
        items: z
          .array(
            z.object({
              time: z.string().trim().max(24).optional(),
              title: line,
              detail: z.string().trim().max(400).optional(),
              tag: z.string().trim().max(24).optional(),
            }),
          )
          .max(30),
      }),
    )
    .min(1)
    .max(31),
})

const controlBlock = z
  .object({
    type: z.literal('control'),
    id,
    label: name,
    kind: z.enum(['segmented', 'select', 'search']),
    field: z.string().min(1).max(64).optional(),
    options: z
      .array(z.object({ label: z.string().trim().min(1).max(40), value: cell }))
      .max(12)
      .optional(),
    default: cell.optional(),
  })
  .refine(
    (control) =>
      control.kind === 'search' ||
      (control.field !== undefined && (control.options?.length ?? 0) >= 2),
    'A segmented or select control needs a field and two options',
  )

const noteBlock = z.object({
  type: z.literal('note'),
  tone: z.enum(['info', 'warning', 'estimate']).optional(),
  text: z.string().trim().min(1).max(600),
})

const actionsBlock = z.object({
  type: z.literal('actions'),
  items: z.array(actionSchema).min(1).max(3),
})

const LEAVES = {
  text: textBlock,
  metrics: metricsBlock,
  chart: chartBlock,
  table: tableBlock,
  list: listBlock,
  checklist: checklistBlock,
  timeline: timelineBlock,
  steps: stepsBlock,
  progress: progressBlock,
  compare: compareBlock,
  schedule: scheduleBlock,
  control: controlBlock,
  note: noteBlock,
  actions: actionsBlock,
} as const

type LeafType = keyof typeof LEAVES
type LeafOf<T extends LeafType> = z.infer<(typeof LEAVES)[T]>

export type TextBlock = LeafOf<'text'>
export type MetricsBlock = LeafOf<'metrics'>
export type ChartBlock = LeafOf<'chart'>
export type TableBlock = LeafOf<'table'>
export type ListBlock = LeafOf<'list'>
type ChecklistRaw = LeafOf<'checklist'>
export type ChecklistBlock = Omit<ChecklistRaw, 'id' | 'items'> & {
  id: string
  items: (ChecklistRaw['items'][number] & { id: string })[]
}
export type TimelineBlock = LeafOf<'timeline'>
export type StepsBlock = LeafOf<'steps'>
export type ProgressBlock = LeafOf<'progress'>
type CompareRaw = LeafOf<'compare'>
export type CompareBlock = Omit<CompareRaw, 'id' | 'options'> & {
  id: string
  options: (CompareRaw['options'][number] & { id: string })[]
}
export type ScheduleBlock = LeafOf<'schedule'> & { id: string }
export type ControlBlock = LeafOf<'control'>
export type NoteBlock = LeafOf<'note'>
export type ActionsBlock = LeafOf<'actions'>
export type ViewCell = z.infer<typeof cell>
export type ViewRow = z.infer<typeof row>

export interface TabsBlock {
  type: 'tabs'
  id: string
  tabs: { label: string; blocks: ViewBlock[] }[]
}

export interface SectionBlock {
  type: 'section'
  title: string
  summary?: string
  open?: boolean
  blocks: ViewBlock[]
}

export type ViewBlock =
  | TextBlock
  | MetricsBlock
  | ChartBlock
  | TableBlock
  | ListBlock
  | ChecklistBlock
  | TimelineBlock
  | StepsBlock
  | ProgressBlock
  | CompareBlock
  | ScheduleBlock
  | ControlBlock
  | NoteBlock
  | ActionsBlock
  | TabsBlock
  | SectionBlock

export interface View {
  title?: string
  summary?: string
  blocks: ViewBlock[]
}

export interface ParsedView {
  view: View
  dropped: number
}

const tabsShell = z.object({
  type: z.literal('tabs'),
  id: id.optional(),
  tabs: z
    .array(
      z.object({
        label: z.string().trim().min(1).max(40),
        blocks: z.array(z.unknown()).max(MAX_BLOCKS),
      }),
    )
    .min(2)
    .max(6),
})

const sectionShell = z.object({
  type: z.literal('section'),
  title: name,
  summary: z.string().trim().max(240).optional(),
  open: z.boolean().optional(),
  blocks: z.array(z.unknown()).min(1).max(MAX_BLOCKS),
})

const viewShell = z.object({
  version: z.literal(1).optional(),
  title: name.optional(),
  summary: z.string().trim().max(600).optional(),
  blocks: z.array(z.unknown()).min(1).max(MAX_BLOCKS),
})

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const isLeaf = (type: unknown): type is LeafType =>
  typeof type === 'string' && Object.prototype.hasOwnProperty.call(LEAVES, type)

interface Walk {
  dropped: number
  empty: number
  count: number
  ids: Set<string>
}

const uniqueId = (walk: Walk, wanted: string) => {
  let next = wanted
  for (let n = 2; walk.ids.has(next); n += 1) next = `${wanted}-${n}`
  walk.ids.add(next)
  return next
}

const withIds = <T extends { id?: string }>(items: T[], prefix: string): (T & { id: string })[] => {
  const seen = new Set<string>()
  return items.map((item, index) => {
    let next = item.id ?? `${prefix}${index + 1}`
    if (seen.has(next)) next = `${next}-${index + 1}`
    seen.add(next)
    return { ...item, id: next }
  })
}

const leafBlock = (type: LeafType, raw: unknown, path: string, walk: Walk): ViewBlock | null => {
  const parsed = LEAVES[type].safeParse(raw)
  if (!parsed.success) return null
  const block = parsed.data
  switch (block.type) {
    case 'checklist':
      return { ...block, id: uniqueId(walk, block.id ?? path), items: withIds(block.items, 'item') }
    case 'compare':
      return {
        ...block,
        id: uniqueId(walk, block.id ?? path),
        options: withIds(block.options, 'option'),
      }
    case 'schedule':
      return { ...block, id: uniqueId(walk, block.id ?? path) }
    case 'table': {
      const keys = new Set(block.columns.map((column) => column.key))
      return keys.size === block.columns.length ? block : null
    }
    case 'control':
      return { ...block, id: uniqueId(walk, block.id) }
    case 'chart':
      return block.data.some((entry) => entry[block.x] !== undefined) ? block : null
    default:
      return block
  }
}

const EMPTY_WHEN: Record<string, string> = {
  chart: 'data',
  checklist: 'items',
  timeline: 'items',
  steps: 'items',
  progress: 'items',
  metrics: 'items',
}

const isEmptyResult = (raw: unknown): boolean => {
  if (!isRecord(raw) || typeof raw.type !== 'string') return false
  const field = EMPTY_WHEN[raw.type]
  if (!field) return false
  const value = raw[field]
  return Array.isArray(value) && value.length === 0
}

const blocksOf = (raws: unknown[], depth: number, walk: Walk, prefix: string): ViewBlock[] => {
  const out: ViewBlock[] = []
  raws.forEach((raw, index) => {
    const path = `${prefix}${index + 1}`
    if (walk.count >= MAX_BLOCKS * 2) {
      walk.dropped += 1
      return
    }
    if (isEmptyResult(raw)) {
      walk.empty += 1
      return
    }
    const type = isRecord(raw) ? raw.type : undefined
    let block: ViewBlock | null = null
    if (type === 'tabs' && depth < MAX_DEPTH) {
      const shell = tabsShell.safeParse(raw)
      if (shell.success) {
        const tabs = shell.data.tabs.map((tab, at) => ({
          label: tab.label,
          blocks: blocksOf(tab.blocks, depth + 1, walk, `${path}t${at + 1}-`),
        }))
        block = { type: 'tabs', id: uniqueId(walk, shell.data.id ?? `tabs${path}`), tabs }
      }
    } else if (type === 'section' && depth < MAX_DEPTH) {
      const shell = sectionShell.safeParse(raw)
      if (shell.success) {
        const { blocks, ...rest } = shell.data
        const before = { dropped: walk.dropped, empty: walk.empty }
        const inner = blocksOf(blocks, depth + 1, walk, `${path}s-`)
        if (inner.length === 0 && walk.dropped === before.dropped && walk.empty > before.empty)
          return
        block = inner.length > 0 ? { ...rest, blocks: inner } : null
      }
    } else if (isLeaf(type)) {
      block = leafBlock(type, raw, `b${path}`, walk)
    }
    if (block) {
      walk.count += 1
      out.push(block)
    } else walk.dropped += 1
  })
  return out
}

export const parseView = (source: string): ParsedView | null => {
  if (source.length > MAX_SOURCE) return null
  let json: unknown
  try {
    json = JSON.parse(source)
  } catch {
    return null
  }
  const shell = viewShell.safeParse(json)
  if (!shell.success) return null
  const walk: Walk = { dropped: 0, empty: 0, count: 0, ids: new Set() }
  const found = blocksOf(shell.data.blocks, 0, walk, '')
  const blocks: ViewBlock[] =
    found.length === 0 && walk.empty > 0 && walk.dropped === 0
      ? [{ type: 'note', tone: 'info', text: 'Nothing to show for this.' }]
      : found
  if (blocks.length === 0) return null
  return {
    view: {
      ...(shell.data.title ? { title: shell.data.title } : {}),
      ...(shell.data.summary ? { summary: shell.data.summary } : {}),
      blocks,
    },
    dropped: walk.dropped,
  }
}

export const controlsOf = (blocks: readonly ViewBlock[]): ControlBlock[] =>
  blocks.flatMap((block) =>
    block.type === 'control'
      ? [block]
      : block.type === 'tabs'
        ? block.tabs.flatMap((tab) => controlsOf(tab.blocks))
        : block.type === 'section'
          ? controlsOf(block.blocks)
          : [],
  )
